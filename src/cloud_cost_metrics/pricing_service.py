"""Retrieve pricing information from Cloud Billing API."""

from typing import Dict, Optional, List, Tuple
import structlog
from google.cloud import billing_v1
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class PricingService:
    """Retrieves pricing information for Cloud Run SKUs using dynamic discovery."""
    
    # Required metric types that must be discovered
    REQUIRED_METRICS = [
        "run.googleapis.com/container/billable_instance_time",
        "run.googleapis.com/container/network/sent_bytes_count", 
        "run.googleapis.com/request_count",
        "run.googleapis.com/job/completed_execution_count",
    ]
    
    def __init__(self, config: Config):
        self.config = config
        self.client = billing_v1.CloudCatalogClient()
        self._discovered_skus = None  # Cache for discovered SKUs
    
    def get_cloudrun_pricing(self) -> Dict[str, float]:
        """
        Get pricing for all Cloud Run metrics using dynamic SKU discovery.
        
        Raises:
            RuntimeError: If SKU discovery fails or required metrics are missing
            
        Returns:
            Map of metric type to price per unit
        """
        logger.info("Starting dynamic SKU discovery for Cloud Run pricing")
        
        try:
            # Step 1: Discover Cloud Run SKUs
            discovered_skus = self._discover_cloudrun_skus()
            
            if not discovered_skus:
                raise RuntimeError(
                    "SKU_DISCOVERY_FAILED: No Cloud Run SKUs were discovered. "
                    "This could indicate: 1) Cloud Run service not found in billing catalog, "
                    "2) API authentication issues, 3) Insufficient permissions to access billing data."
                )
            
            # Step 2: Validate that all required metrics have corresponding SKUs
            missing_metrics = []
            for required_metric in self.REQUIRED_METRICS:
                if required_metric not in discovered_skus:
                    missing_metrics.append(required_metric)
            
            if missing_metrics:
                logger.error(
                    "Missing required metric SKUs",
                    missing_metrics=missing_metrics,
                    discovered_metrics=list(discovered_skus.keys()),
                    discovered_count=len(discovered_skus)
                )
                raise RuntimeError(
                    f"SKU_DISCOVERY_INCOMPLETE: Required metrics missing from discovery: {missing_metrics}. "
                    f"Discovered {len(discovered_skus)} SKUs but expected {len(self.REQUIRED_METRICS)}. "
                    "This may indicate changes in Google Cloud's billing SKU structure."
                )
            
            logger.info(
                "SKU discovery validation passed",
                discovered_count=len(discovered_skus),
                required_count=len(self.REQUIRED_METRICS)
            )
            
            # Step 3: Get pricing for discovered SKUs
            pricing = self._get_pricing_from_discovered_skus(discovered_skus)
            
            # Step 4: Validate that pricing was retrieved for all metrics
            missing_pricing = []
            for required_metric in self.REQUIRED_METRICS:
                if required_metric not in pricing or pricing[required_metric] is None:
                    missing_pricing.append(required_metric)
            
            if missing_pricing:
                logger.error(
                    "Failed to retrieve pricing for required metrics",
                    missing_pricing=missing_pricing,
                    available_pricing=list(pricing.keys())
                )
                raise RuntimeError(
                    f"PRICING_RETRIEVAL_FAILED: Could not retrieve pricing for metrics: {missing_pricing}. "
                    "This may indicate: 1) SKUs without pricing information, "
                    "2) API rate limiting, 3) Billing API access issues."
                )
            
            logger.info(
                "Pricing retrieval completed successfully",
                metrics_with_pricing=len(pricing),
                total_cost_per_hour=sum(pricing.values())
            )
            
            return pricing
            
        except RuntimeError:
            # Re-raise our custom errors with context
            raise
        except Exception as e:
            logger.error(
                "Unexpected error during SKU discovery and pricing retrieval",
                error_type=type(e).__name__,
                error_message=str(e),
                exc_info=True
            )
            raise RuntimeError(
                f"SKU_DISCOVERY_SYSTEM_ERROR: Unexpected error during pricing retrieval: {type(e).__name__}: {str(e)}. "
                "Check logs for detailed error information and verify billing API access."
            ) from e
    
    
    def _discover_cloudrun_skus(self) -> Dict[str, Dict]:
        """
        Dynamically discover Cloud Run SKUs from the Google Cloud Billing API.
        
        Returns:
            Dictionary mapping metric types to discovered SKU information
        """
        if self._discovered_skus is not None:
            return self._discovered_skus
        
        discovered_skus = {}
        
        try:
            # First, discover the Cloud Run service ID
            cloudrun_service_id = self._discover_cloudrun_service_id()
            if not cloudrun_service_id:
                logger.error("Could not discover Cloud Run service ID")
                return {}
            
            logger.info("Discovered Cloud Run service ID", service_id=cloudrun_service_id)
            
            # Then discover all SKUs for Cloud Run
            parent = f"services/{cloudrun_service_id}"
            skus = self.client.list_skus(parent=parent)
            
            for sku in skus:
                description = sku.description.lower()
                
                # Categorize SKUs based on description patterns
                if any(keyword in description for keyword in ["vcpu", "cpu", "compute"]):
                    discovered_skus["run.googleapis.com/container/billable_instance_time"] = {
                        "service_id": cloudrun_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "cpu_memory"
                    }
                    logger.info("Discovered CPU/Memory SKU", sku_id=sku.sku_id, description=sku.description)
                
                elif any(keyword in description for keyword in ["request", "invocation"]):
                    discovered_skus["run.googleapis.com/request_count"] = {
                        "service_id": cloudrun_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "requests"
                    }
                    logger.info("Discovered Requests SKU", sku_id=sku.sku_id, description=sku.description)
                
                elif any(keyword in description for keyword in ["network", "egress", "outbound"]):
                    discovered_skus["run.googleapis.com/container/network/sent_bytes_count"] = {
                        "service_id": cloudrun_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "network_egress"
                    }
                    logger.info("Discovered Network Egress SKU", sku_id=sku.sku_id, description=sku.description)
                
                elif any(keyword in description for keyword in ["job", "execution"]):
                    discovered_skus["run.googleapis.com/job/completed_execution_count"] = {
                        "service_id": cloudrun_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "job_executions"
                    }
                    logger.info("Discovered Job Executions SKU", sku_id=sku.sku_id, description=sku.description)
            
            # Cache the results
            self._discovered_skus = discovered_skus
            logger.info("SKU discovery completed", discovered_count=len(discovered_skus))
            
        except Exception as e:
            logger.error("Failed to discover Cloud Run SKUs", error=str(e))
            return {}
        
        return discovered_skus
    
    def _discover_cloudrun_service_id(self) -> Optional[str]:
        """
        Discover the Cloud Run service ID from the Google Cloud Billing API.
        
        Returns:
            Cloud Run service ID or None if not found
        """
        try:
            services = self.client.list_services()
            
            for service in services:
                display_name = service.display_name.lower()
                # Look for Cloud Run service
                if "cloud run" in display_name or "run" in display_name:
                    service_id = service.name.split('/')[-1]
                    logger.debug("Found potential Cloud Run service", 
                               service_id=service_id, 
                               display_name=service.display_name)
                    return service_id
            
            logger.warning("Cloud Run service not found in billing services")
            return None
            
        except Exception as e:
            logger.error("Failed to discover Cloud Run service ID", error=str(e))
            return None
    
    def _get_pricing_from_discovered_skus(self, discovered_skus: Dict[str, Dict]) -> Dict[str, float]:
        """
        Get pricing for dynamically discovered SKUs.
        
        Args:
            discovered_skus: Dictionary of discovered SKU information
            
        Returns:
            Map of metric type to price per unit
        """
        pricing = {}
        
        for metric_type, sku_info in discovered_skus.items():
            try:
                price = self._get_sku_price_by_id(
                    sku_info["service_id"],
                    sku_info["sku_id"]
                )
                if price is not None:
                    pricing[metric_type] = price
                    logger.info(
                        "Retrieved dynamic pricing",
                        metric=metric_type,
                        sku_id=sku_info["sku_id"],
                        price=price
                    )
                else:
                    logger.warning(
                        "No dynamic pricing found",
                        metric=metric_type,
                        sku_id=sku_info["sku_id"]
                    )
            except Exception as e:
                logger.error(
                    "Failed to get dynamic pricing",
                    metric=metric_type,
                    sku_id=sku_info.get("sku_id"),
                    error=str(e)
                )
        
        return pricing
    
    def _get_sku_price_by_id(self, service_id: str, sku_id: str) -> Optional[float]:
        """
        Get the price for a specific SKU by its ID.
        
        Args:
            service_id: The billing service ID
            sku_id: The specific SKU ID
            
        Returns:
            Price per unit or None if not found
        """
        try:
            parent = f"services/{service_id}"
            skus = self.client.list_skus(parent=parent)
            
            for sku in skus:
                if sku.sku_id == sku_id:
                    # Get pricing info
                    if sku.pricing_info:
                        for pricing_info in sku.pricing_info:
                            # Get the tiered rates
                            if pricing_info.pricing_expression.tiered_rates:
                                # Use the first tier (typically the base rate)
                                first_tier = pricing_info.pricing_expression.tiered_rates[0]
                                
                                # Convert from currency units to decimal
                                # Price is in nano units (10^-9)
                                if first_tier.unit_price:
                                    nanos = first_tier.unit_price.nanos or 0
                                    units = first_tier.unit_price.units or 0
                                    price = units + (nanos / 1_000_000_000)
                                    
                                    logger.debug(
                                        "Found SKU price by ID",
                                        sku_id=sku_id,
                                        description=sku.description,
                                        price=price
                                    )
                                    return price
            
            logger.warning("SKU not found by ID", sku_id=sku_id)
            return None
            
        except Exception as e:
            logger.error(
                "Error retrieving SKU price by ID",
                service_id=service_id,
                sku_id=sku_id,
                error=str(e)
            )
            return None
    
    def _get_sku_price(
        self, 
        service_name: str, 
        sku_description: str
    ) -> Optional[float]:
        """
        Get the price for a specific SKU.
        
        Args:
            service_name: The billing service ID
            sku_description: Description to match in SKU
            
        Returns:
            Price per unit or None if not found
        """
        try:
            # List SKUs for the service
            parent = f"services/{service_name}"
            skus = self.client.list_skus(parent=parent)
            
            for sku in skus:
                # Match SKU by description
                if sku_description.lower() in sku.description.lower():
                    # Get pricing info
                    if sku.pricing_info:
                        for pricing_info in sku.pricing_info:
                            # Get the tiered rates
                            if pricing_info.pricing_expression.tiered_rates:
                                # Use the first tier (typically the base rate)
                                first_tier = pricing_info.pricing_expression.tiered_rates[0]
                                
                                # Convert from currency units to decimal
                                # Price is in nano units (10^-9)
                                if first_tier.unit_price:
                                    nanos = first_tier.unit_price.nanos or 0
                                    units = first_tier.unit_price.units or 0
                                    price = units + (nanos / 1_000_000_000)
                                    
                                    logger.debug(
                                        "Found SKU price",
                                        sku_id=sku.sku_id,
                                        description=sku.description,
                                        price=price
                                    )
                                    return price
            
            # If using custom pricing with billing account
            if self.config.billing_account_id:
                return self._get_custom_price(service_name, sku_description)
            
        except Exception as e:
            logger.error(
                "Error retrieving SKU price",
                service=service_name,
                sku=sku_description,
                error=str(e)
            )
        
        return None
    
    def _get_custom_price(
        self, 
        service_name: str, 
        sku_description: str
    ) -> Optional[float]:
        """
        Get custom negotiated price for a billing account.
        
        Args:
            service_name: The billing service ID
            sku_description: Description to match in SKU
            
        Returns:
            Custom price per unit or None if not found
        """
        # This would use the billing account specific pricing API
        # For MVP, we'll use list prices
        logger.info(
            "Custom pricing lookup not yet implemented, using list price",
            billing_account=self.config.billing_account_id
        )
        return None
