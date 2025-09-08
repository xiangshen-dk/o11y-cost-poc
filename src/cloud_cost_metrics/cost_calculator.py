"""Core cost calculation logic."""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Any
import structlog
from google.cloud import monitoring_v3
from google.cloud import billing_v1
from tenacity import retry, stop_after_attempt, wait_exponential
from .config import Config
from .metrics_collector import MetricsCollector
from .pricing_service import PricingService
from .metrics_publisher import MetricsPublisher
from .cloudrun_config import CloudRunConfigService
from .gce_metrics_collector import GCEMetricsCollector
from .gce_pricing_service import GCEPricingService
from .gce_config_service import GCEConfigService

logger = structlog.get_logger()


class CostCalculator:
    """Calculates estimated costs for Cloud Run services and GCE instances."""
    
    def __init__(self, config: Config):
        self.config = config
        
        # Cloud Run components
        self.metrics_collector = MetricsCollector(config)
        self.pricing_service = PricingService(config)
        self.cloudrun_config = CloudRunConfigService(config)
        
        # GCE components
        self.gce_metrics_collector = GCEMetricsCollector(config)
        self.gce_pricing_service = GCEPricingService(config)
        self.gce_config_service = GCEConfigService(config)
        
        # Shared publisher
        self.metrics_publisher = MetricsPublisher(config)
    
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=4, max=10)
    )
    def calculate_and_publish(self) -> Dict[str, Any]:
        """
        Main workflow: collect metrics, get pricing, calculate costs, publish results.
        
        Returns:
            Summary of the calculation run.
        """
        try:
            logger.info("Starting cost calculation")
            
            # Step 1: Get the current time from Google Cloud to avoid local clock issues
            # First, try to get the latest metric timestamp from Cloud Monitoring
            end_time = self._get_cloud_time()
            start_time = end_time - timedelta(minutes=self.config.metrics_interval_minutes)
            
            # Collect metrics based on service type
            cloudrun_data = []
            gce_data = []
            
            if self.config.service_type in ["cloudrun", "all"]:
                cloudrun_data = self.metrics_collector.collect_cloudrun_metrics(
                    start_time, end_time
                )
                logger.info("Collected Cloud Run metrics", count=len(cloudrun_data))
            
            if self.config.service_type in ["gce", "all"]:
                gce_data = self.gce_metrics_collector.collect_gce_metrics(
                    start_time, end_time
                )
                # Enrich GCE metrics with instance configuration
                if gce_data:
                    gce_data = self.gce_config_service.enrich_metrics_with_config(gce_data)
                logger.info("Collected GCE metrics", count=len(gce_data))
            
            usage_data = cloudrun_data + gce_data
            logger.info("Total usage metrics collected", count=len(usage_data))
            
            # Log details about collected metrics
            if usage_data:
                logger.debug("Sample usage data", sample=usage_data[0] if usage_data else None)
            else:
                logger.info("No usage data collected - will publish zero values")
            
            # Step 2: Get pricing information
            pricing_data = {}
            
            if self.config.service_type in ["cloudrun", "all"]:
                cloudrun_pricing = self.pricing_service.get_cloudrun_pricing()
                pricing_data.update(cloudrun_pricing)
                logger.info("Retrieved Cloud Run pricing")
            
            if self.config.service_type in ["gce", "all"]:
                gce_pricing = self.gce_pricing_service.get_gce_pricing()
                pricing_data.update(gce_pricing)
                logger.info("Retrieved GCE pricing")
            
            logger.info("Total pricing data retrieved", count=len(pricing_data))
            
            # Step 3: Calculate estimated costs
            cost_metrics = []
            
            if cloudrun_data or (not cloudrun_data and not gce_data and self.config.service_type in ["cloudrun", "all"]):
                cloudrun_costs = self._calculate_cloudrun_costs(cloudrun_data, pricing_data)
                cost_metrics.extend(cloudrun_costs)
            
            if gce_data or (not cloudrun_data and not gce_data and self.config.service_type in ["gce", "all"]):
                gce_costs = self._calculate_gce_costs(gce_data, pricing_data)
                cost_metrics.extend(gce_costs)
            
            logger.info("Calculated costs", metrics_count=len(cost_metrics))
            
            # Step 4: Publish cost metrics to Cloud Monitoring
            # Use the actual timestamp from metrics if available, otherwise use cloud time
            metric_timestamp = end_time
            if usage_data and usage_data[0].get("timestamp"):
                # Use the timestamp from actual metrics
                metric_timestamp = usage_data[0]["timestamp"]
                logger.info("Using timestamp from actual metrics", 
                           timestamp=metric_timestamp.isoformat() if hasattr(metric_timestamp, 'isoformat') else str(metric_timestamp))
            
            published_count = self.metrics_publisher.publish_cost_metrics(
                cost_metrics, metric_timestamp
            )
            
            result = {
                "status": "success",
                "metrics_collected": len(usage_data),
                "cost_metrics_published": published_count,
                "calculation_time": end_time.isoformat(),
            }
            
            logger.info("Cost calculation completed successfully", **result)
            return result
            
        except Exception as e:
            logger.error("Cost calculation failed", error=str(e))
            raise
    
    def _get_cloud_time(self) -> datetime:
        """
        Get the current time, either from configuration (for testing) or current UTC time.
        
        In production on Cloud Run, uses datetime.now(timezone.utc) as the container 
        will have synchronized time with Google's servers.
        
        For local testing with time sync issues, set USE_TEST_TIMESTAMP=true
        to use a fixed timestamp.
        """
        if self.config.use_test_timestamp:
            # Parse the test timestamp from config
            from dateutil import parser
            test_time = parser.parse(self.config.test_timestamp)
            if test_time.tzinfo is None:
                # Assume UTC if no timezone specified
                test_time = test_time.replace(tzinfo=timezone.utc)
            
            logger.info("Using test timestamp from configuration", 
                       timestamp=test_time.isoformat(),
                       source="config")
            # Convert to UTC and return as naive datetime for consistency with Google Cloud APIs
            return test_time.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            # Use current UTC time in production
            # Use timezone-aware UTC time and convert to naive for Google Cloud APIs
            current_time = datetime.now(timezone.utc).replace(tzinfo=None)
            logger.debug("Using current UTC time", 
                        timestamp=current_time.isoformat(),
                        source="system")
            return current_time
    
    def _calculate_cloudrun_costs(
        self, 
        usage_data: List[Dict[str, Any]], 
        pricing_data: Dict[str, float]
    ) -> List[Dict[str, Any]]:
        """
        Calculate estimated costs based on aggregated SKU usage.
        Combines usage across all Cloud Run services and jobs by SKU type.
        
        Based on calc.md formula adapted for window-based calculation:
        - CPU_Cost = (Billable_Instance_Time_seconds / 3600) * CPU_Limit * CPU_Price_Per_Hour
        - Memory_Cost = (Billable_Instance_Time_seconds / 3600) * Memory_Limit_GB * Memory_Price_Per_Hour  
        - Requests_Cost = Number_of_Requests / 1_000_000 * Requests_Price_Per_Million
        - Egress_Cost = Network_Egress_GB * Egress_Price_Per_GB
        
        Note: Costs are calculated for the specific time window (e.g., 5 minutes),
        not extrapolated to hourly rates. This gives actual cost for the period.
        
        TODO: Retrieve actual CPU and memory limits from Cloud Run Admin API
        Currently using default values (1 vCPU, 512MB memory)
        
        Args:
            usage_data: List of usage metrics with labels
            pricing_data: Map of metric to price per unit
            
        Returns:
            List of aggregated cost metrics by SKU category
        """
        # Aggregate usage by SKU category
        sku_usage = {}
        for category, metrics in self.config.sku_categories.items():
            sku_usage[category] = {
                "total_usage": 0.0,
                "unit": None,
                "metrics": [],
                "resources": set(),  # Track unique resources
            }
        
        # If no usage data, create zero-value metrics for each SKU category
        if not usage_data:
            cost_metrics = []
            for category in self.config.sku_categories.keys():
                cost_metrics.append({
                    "sku_category": category,
                    "cost": 0.0,
                    "usage_value": 0.0,
                    "price_per_unit": 0.0,
                    "resource_count": 0,
                    "labels": {
                        "sku_type": category,
                        "service_type": "cloudrun",
                        "aggregation": "project_total",
                    },
                })
            return cost_metrics
        
        # Aggregate usage data by SKU category
        for usage in usage_data:
            metric_type = usage["metric_type"]
            value = usage.get("value", 0.0)
            
            # Find which SKU category this metric belongs to
            for category, metrics in self.config.sku_categories.items():
                if metric_type in metrics:
                    sku_usage[category]["total_usage"] += value
                    sku_usage[category]["metrics"].append(metric_type)
                    
                    # Track unique resources (services/jobs)
                    resource_id = f"{usage.get('service', 'unknown')}_{usage.get('labels', {}).get('revision_name', 'unknown')}"
                    sku_usage[category]["resources"].add(resource_id)
                    break
        
        # Calculate costs for each SKU category (always publish, even zero values)
        cost_metrics = []
        for category, usage_info in sku_usage.items():
            # Always publish metrics, even with zero usage for continuous time series
            # Get the price for the first metric in this category
            price_per_unit = 0.0
            first_metric = self.config.sku_categories[category][0]
            price_per_unit = pricing_data.get(first_metric, 0.0)
            
            # Calculate cost based on metric type
            # According to calc.md, we need different formulas for different metrics
            estimated_cost = 0.0
            
            if category == "cpu_memory":
                # Billable instance time is in seconds, convert to hours
                # Get average CPU/memory from tracked resources
                total_cpu = 0.0
                total_memory = 0.0
                resource_count = 0
                
                for resource_id in usage_info["resources"]:
                    # Parse resource_id format: servicename_revisionname
                    parts = resource_id.split("_")
                    if parts[0] != "unknown":
                        # Try to get actual config (would need location from labels)
                        # For now use defaults, but in production would call:
                        # cpu, memory = self.cloudrun_config.get_service_resources(parts[0], location)
                        cpu_vcpu = 1.0  # Default vCPU
                        memory_gb = 0.512  # Default 512MB
                        total_cpu += cpu_vcpu
                        total_memory += memory_gb
                        resource_count += 1
                
                # Calculate average resources
                if resource_count > 0:
                    avg_cpu = total_cpu / resource_count
                    avg_memory = total_memory / resource_count
                else:
                    avg_cpu = 1.0
                    avg_memory = 0.512
                
                hours = usage_info["total_usage"] / 3600.0
                # Price is typically per vCPU-hour and GB-hour combined
                # The billable_instance_time already factors in CPU and memory allocation
                estimated_cost = hours * price_per_unit
                
            elif category == "requests":
                # Requests are priced per million
                millions_of_requests = usage_info["total_usage"] / 1_000_000.0
                estimated_cost = millions_of_requests * price_per_unit
                
            elif category == "network_egress":
                # Network egress in bytes, convert to GB
                gb_transferred = usage_info["total_usage"] / (1024 ** 3)
                estimated_cost = gb_transferred * price_per_unit
                
            elif category == "job_executions":
                # Job executions are counted directly
                estimated_cost = usage_info["total_usage"] * price_per_unit
            else:
                # Default calculation
                estimated_cost = usage_info["total_usage"] * price_per_unit
            
            cost_metrics.append({
                "sku_category": category,
                "cost": estimated_cost,
                "usage_value": usage_info["total_usage"],
                "price_per_unit": price_per_unit,
                "resource_count": len(usage_info["resources"]),
                "labels": {
                    "sku_type": category,
                    "service_type": "cloudrun",
                    "aggregation": "project_total",
                },
            })
            
            logger.info(
                "Calculated SKU cost",
                category=category,
                total_usage=usage_info["total_usage"],
                resource_count=len(usage_info["resources"]),
                cost=estimated_cost,
                is_zero_value=(usage_info["total_usage"] == 0)
            )
        
        return cost_metrics
    
    def _calculate_gce_costs(
        self, 
        usage_data: List[Dict[str, Any]], 
        pricing_data: Dict[str, float]
    ) -> List[Dict[str, Any]]:
        """
        Calculate estimated costs for GCE instances.
        
        Args:
            usage_data: List of GCE usage metrics with labels
            pricing_data: Map of metric to price per unit
            
        Returns:
            List of aggregated cost metrics for GCE
        """
        # Aggregate usage by GCE SKU category
        sku_usage = {}
        for category, metrics in self.config.gce_sku_categories.items():
            sku_usage[category] = {
                "total_usage": 0.0,
                "instances": {},  # Track per-instance usage
                "machine_types": set(),
            }
        
        # If no usage data, create zero-value metrics
        if not usage_data:
            cost_metrics = []
            for category in self.config.gce_sku_categories.keys():
                cost_metrics.append({
                    "sku_category": f"gce_{category}",
                    "cost": 0.0,
                    "usage_value": 0.0,
                    "price_per_unit": 0.0,
                    "instance_count": 0,
                    "labels": {
                        "sku_type": f"gce_{category}",
                        "service_type": "gce",
                        "aggregation": "project_total",
                    },
                })
            return cost_metrics
        
        # Aggregate GCE usage data
        for usage in usage_data:
            metric_type = usage["metric_type"]
            value = usage.get("value", 0.0)
            instance_id = usage.get("instance_id", "unknown")
            machine_type = usage.get("machine_type", "unknown")
            zone = usage.get("zone", "unknown")
            is_preemptible = usage.get("is_preemptible", False)
            # GPU information will be added by gce_config_service
            gpu_type = usage.get("gpu_type", None)
            gpu_count = usage.get("gpu_count", 0)
            
            # Find which SKU category this metric belongs to
            for category, metrics in self.config.gce_sku_categories.items():
                if metric_type in metrics:
                    sku_usage[category]["total_usage"] += value
                    
                    # Track per-instance usage
                    if instance_id not in sku_usage[category]["instances"]:
                        instance_data = {
                            "usage": 0.0,  # Always initialize to 0
                            "machine_type": machine_type,
                            "zone": zone,
                            "is_preemptible": is_preemptible,
                            "gpu_type": gpu_type,
                            "gpu_count": gpu_count,
                        }
                        sku_usage[category]["instances"][instance_id] = instance_data
                        logger.debug(
                            "New instance seen for GCE SKU category",
                            instance_id=instance_id,
                            category=category,
                            initial_value=value  # Log what value we're about to add
                        )
                    else:
                        # Update GPU info if available for existing instances
                        if gpu_type:
                            sku_usage[category]["instances"][instance_id]["gpu_type"] = gpu_type
                            sku_usage[category]["instances"][instance_id]["gpu_count"] = gpu_count

                    # Always add the value, whether new or existing instance
                    sku_usage[category]["instances"][instance_id]["usage"] += value
                    
                    logger.debug(
                        "Updated usage for instance",
                        instance_id=instance_id,
                        category=category,
                        added_usage=value,
                        new_total_usage=sku_usage[category]["instances"][instance_id]["usage"]
                    )
                    
                    sku_usage[category]["machine_types"].add(machine_type)
                    break
        
        # Calculate costs for each GCE SKU category
        cost_metrics = []
        for category, usage_info in sku_usage.items():
            price_per_unit = 0.0
            estimated_cost = 0.0
            
            # TODO: Implement sustained use discounts. GCP offers automatic sustained use discounts
            # for instances that run for a significant portion of the month. This can be up to 30%
            # and should be factored in for more accurate cost estimation.
            if category == "compute_time":
                # For compute time, we need machine-type specific pricing
                for instance_id, instance_info in usage_info["instances"].items():
                    machine_type = instance_info["machine_type"]
                    zone = instance_info["zone"]
                    is_preemptible = instance_info["is_preemptible"]
                    gpu_type = instance_info.get("gpu_type")
                    gpu_count = instance_info.get("gpu_count", 0)
                    
                    # Get machine-type specific price
                    machine_price = self.gce_pricing_service.get_machine_type_price(
                        machine_type, zone, is_preemptible
                    )
                    if machine_price is None:
                        # Fall back to generic pricing
                        if is_preemptible:
                            machine_price = self.config.DEFAULT_GCE_PREEMPTIBLE_COMPUTE_PRICE_PER_HOUR
                        else:
                            machine_price = self.config.DEFAULT_GCE_COMPUTE_PRICE_PER_HOUR
                        logger.warning(
                            "GCE machine type pricing not found, using default fallback price.",
                            machine_type=machine_type,
                            zone=zone,
                            is_preemptible=is_preemptible,
                            fallback_price=machine_price
                        )
                    
                    # Uptime is in seconds, convert to hours
                    hours = instance_info["usage"] / 3600.0
                    instance_cost = hours * machine_price
                    
                    # Add GPU cost if instance has GPUs attached
                    if gpu_type and gpu_count > 0:
                        gpu_price = self.gce_pricing_service.get_gpu_price(
                            gpu_type, zone, is_preemptible, gpu_count
                        )
                        if gpu_price is not None:
                            # GPU price is already multiplied by count
                            gpu_cost = hours * gpu_price
                            instance_cost += gpu_cost
                            logger.info(
                                "Added GPU cost to instance",
                                instance_id=instance_id,
                                gpu_type=gpu_type,
                                gpu_count=gpu_count,
                                gpu_cost=gpu_cost,
                                total_instance_cost=instance_cost
                            )
                        else:
                            logger.warning(
                                "GPU pricing not found for instance",
                                instance_id=instance_id,
                                gpu_type=gpu_type,
                                zone=zone,
                                is_preemptible=is_preemptible
                            )
                    
                    estimated_cost += instance_cost
                
                # Calculate average price for display
                if usage_info["instances"]:
                    price_per_unit = estimated_cost / (usage_info["total_usage"] / 3600.0) if usage_info["total_usage"] > 0 else 0.0
            
            # TODO: Implement tiered pricing for network egress. GCP has different pricing tiers
            # based on the amount of data transferred. The current implementation uses a single
            # flat rate.
            elif category == "network_egress":
                # Network egress in bytes, convert to GB
                gb_transferred = usage_info["total_usage"] / (1024 ** 3)
                price_per_unit = pricing_data.get(self.config.gce_sku_categories[category][0], self.config.DEFAULT_GCE_EGRESS_PRICE_PER_GB)
                estimated_cost = gb_transferred * price_per_unit
            
            # NOTE: The disk I/O cost calculation has been removed because the pricing model was incorrect.
            # GCP charges for persistent disk based on provisioned storage (GB-months) and type,
            # not directly for I/O operations on most disk types. A correct implementation would need to:
            # 1. Get the provisioned disk size and type for each VM.
            # 2. Calculate the cost based on the pricing for that disk type.
            # This requires a different approach, likely involving the GCE API to get disk configurations.
            
            # NOTE: GPU costs are now integrated into the compute_time calculation above.
            # GPUs are billed based on attachment time to instances, so their costs are added
            # to the instance compute costs when GPU information is present.

            # TODO: Add other missing cost components for a more complete picture:
            #   - Persistent disk provisioned space and snapshots
            #   - Static IP address costs
            #   - Cloud Storage costs

            cost_metrics.append({
                "sku_category": f"gce_{category}",
                "cost": estimated_cost,
                "usage_value": usage_info["total_usage"],
                "price_per_unit": price_per_unit,
                "instance_count": len(usage_info["instances"]),
                "machine_types": list(usage_info["machine_types"]),
                "labels": {
                    "sku_type": f"gce_{category}",
                    "service_type": "gce",
                    "aggregation": "project_total",
                },
            })
            
            logger.info(
                "Calculated GCE SKU cost",
                category=category,
                total_usage=usage_info["total_usage"],
                instance_count=len(usage_info["instances"]),
                cost=estimated_cost,
                machine_types=list(usage_info["machine_types"])
            )
        
        return cost_metrics
