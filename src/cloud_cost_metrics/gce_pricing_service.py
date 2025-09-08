"""Retrieve GCE pricing information from Cloud Billing API."""

from typing import Dict, Optional, List
import structlog
from google.cloud import billing_v1
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class GCEPricingService:
    """Retrieves pricing information for GCE SKUs using dynamic discovery."""
    
    # Required metric types that must be discovered
    REQUIRED_METRICS = [
        "compute.googleapis.com/instance/uptime",  # VM instance hours
        "compute.googleapis.com/instance/network/sent_bytes_count",  # Network egress
        "compute.googleapis.com/instance/disk/read_bytes_count",  # Disk operations
        "compute.googleapis.com/instance/disk/write_bytes_count",  # Disk operations
    ]
    
    # Machine type prefixes for SKU matching
    MACHINE_TYPE_PREFIXES = {
        "e2": "E2",
        "n1": "N1",
        "n2": "N2", 
        "n2d": "N2D",
        "c2": "C2",
        "c2d": "C2D",
        "m1": "M1",
        "m2": "M2",
        "a2": "A2",
        "g2": "G2",
        "t2d": "T2D",
        "t2a": "T2A",
    }
    
    def __init__(self, config: Config):
        self.config = config
        self.client = billing_v1.CloudCatalogClient()
        self._discovered_skus = None  # Cache for discovered SKUs
        self._machine_type_prices = {}  # Cache for machine type prices
    
    def get_gce_pricing(self) -> Dict[str, float]:
        """
        Get pricing for all GCE metrics using dynamic SKU discovery.
        
        Returns:
            Map of metric type to price per unit
        """
        logger.info("Starting dynamic SKU discovery for GCE pricing")
        
        try:
            # Step 1: Discover GCE SKUs
            discovered_skus = self._discover_gce_skus()
            
            if not discovered_skus:
                logger.warning(
                    "No GCE SKUs discovered, using default pricing. "
                    "This could indicate: 1) Compute Engine service not found in billing catalog, "
                    "2) API authentication issues, 3) Insufficient permissions to access billing data."
                )
                # Use default pricing when discovery fails
                return self._get_default_pricing()
            
            # Step 2: Get pricing for discovered SKUs
            pricing = self._get_pricing_from_discovered_skus(discovered_skus)
            
            logger.info(
                "GCE pricing retrieval completed successfully",
                metrics_with_pricing=len(pricing)
            )
            
            return pricing
            
        except Exception as e:
            logger.error(
                "Unexpected error during GCE SKU discovery and pricing retrieval",
                error_type=type(e).__name__,
                error_message=str(e),
                exc_info=True
            )
            raise
    
    def _get_default_pricing(self) -> Dict[str, float]:
        """
        Return default GCE pricing when SKU discovery fails.
        
        Returns:
            Map of metric type to default price per unit
        """
        default_prices = {
            "compute.googleapis.com/instance/uptime": self.config.DEFAULT_GCE_COMPUTE_PRICE_PER_HOUR,
            "compute.googleapis.com/instance/network/sent_bytes_count": self.config.DEFAULT_GCE_EGRESS_PRICE_PER_GB,
            # Note: Disk I/O metrics removed as they don't directly map to billing
            # Disk costs are based on provisioned storage, not I/O operations
        }
        
        logger.info(
            "Using default GCE pricing",
            prices=default_prices
        )
        
        return default_prices
    
    def normalize_gpu_type(self, accelerator_type: str) -> str:
        """
        Normalize GPU type string for consistent matching.
        
        Args:
            accelerator_type: Raw accelerator type from metrics
            
        Returns:
            Normalized GPU type string
        """
        # Convert to lowercase for matching
        normalized = accelerator_type.lower()
        
        # Map common variations to standard names
        gpu_mappings = {
            "t4": "nvidia-tesla-t4",
            "tesla-t4": "nvidia-tesla-t4",
            "v100": "nvidia-tesla-v100",
            "tesla-v100": "nvidia-tesla-v100",
            "a100-80gb": "nvidia-tesla-a100-80gb",
            "tesla-a100-80gb": "nvidia-tesla-a100-80gb",
            "a100": "nvidia-tesla-a100",
            "tesla-a100": "nvidia-tesla-a100",
            "k80": "nvidia-tesla-k80",
            "tesla-k80": "nvidia-tesla-k80",
            "p4": "nvidia-tesla-p4",
            "tesla-p4": "nvidia-tesla-p4",
            "p100": "nvidia-tesla-p100",
            "tesla-p100": "nvidia-tesla-p100",
            "l4": "nvidia-l4",
        }
        
        # Check each mapping
        for pattern, standard_name in gpu_mappings.items():
            if pattern in normalized:
                return standard_name
        
        # If no mapping found, return the original (lowercased)
        return normalized
    
    def get_gpu_price(self, gpu_type: str, zone: str, is_preemptible: bool = False, count: int = 1) -> Optional[float]:
        """
        Get the hourly price for GPU accelerators.
        
        Args:
            gpu_type: The GPU type (e.g., "nvidia-tesla-t4", "nvidia-tesla-v100")
            zone: The zone (e.g., "us-central1-a")
            is_preemptible: Whether the instance is preemptible (Spot VM)
            count: Number of GPUs
            
        Returns:
            Total hourly price for all GPUs or None if not found
        """
        # Normalize the GPU type
        normalized_gpu = self.normalize_gpu_type(gpu_type)
        
        # Check cache first
        cache_key = f"gpu:{normalized_gpu}:{zone}:{'preemptible' if is_preemptible else 'on-demand'}"
        if cache_key in self._machine_type_prices:
            return self._machine_type_prices[cache_key] * count
        
        try:
            # Extract region from zone
            region = "-".join(zone.split("-")[:-1])
            
            # Try to discover GPU SKU from billing API
            compute_service_id = self._discover_compute_service_id()
            if compute_service_id:
                parent = f"services/{compute_service_id}"
                skus = self.client.list_skus(parent=parent)
                
                for sku in skus:
                    description = sku.description.lower()
                    
                    # Check for GPU-related SKUs
                    is_gpu_sku = any(gpu_term in description for gpu_term in ["gpu", "accelerator", "nvidia"])
                    if not is_gpu_sku:
                        continue
                    
                    # Check for specific GPU type
                    gpu_search_terms = [
                        normalized_gpu.replace("nvidia-", ""),
                        normalized_gpu.replace("nvidia-tesla-", ""),
                        normalized_gpu
                    ]
                    
                    is_matching_gpu = any(term in description for term in gpu_search_terms)
                    is_matching_region = region.lower() in description
                    is_matching_preemptible = ("preemptible" in description or "spot" in description) == is_preemptible
                    is_commitment = "commitment" in description
                    
                    if is_matching_gpu and is_matching_region and is_matching_preemptible and not is_commitment:
                        price = self._extract_sku_price(sku)
                        if price is not None:
                            self._machine_type_prices[cache_key] = price
                            logger.info(
                                "Found GPU pricing from SKU",
                                gpu_type=normalized_gpu,
                                zone=zone,
                                is_preemptible=is_preemptible,
                                price_per_gpu=price,
                                total_price=price * count
                            )
                            return price * count
        
        except Exception as e:
            logger.warning(
                "Failed to get GPU pricing from SKU, using defaults",
                gpu_type=normalized_gpu,
                error=str(e)
            )
        
        # Fall back to default pricing
        if normalized_gpu in self.config.DEFAULT_GPU_PRICES_PER_HOUR:
            price_type = "preemptible" if is_preemptible else "on_demand"
            price_per_gpu = self.config.DEFAULT_GPU_PRICES_PER_HOUR[normalized_gpu][price_type]
            total_price = price_per_gpu * count
            
            logger.warning(
                "Using default GPU pricing",
                gpu_type=normalized_gpu,
                zone=zone,
                is_preemptible=is_preemptible,
                price_per_gpu=price_per_gpu,
                count=count,
                total_price=total_price
            )
            
            # Cache the default price
            self._machine_type_prices[cache_key] = price_per_gpu
            return total_price
        
        logger.error(
            "GPU type not found in default pricing",
            gpu_type=gpu_type,
            normalized_gpu=normalized_gpu
        )
        return None
    
    def get_machine_type_price(self, machine_type: str, zone: str, is_preemptible: bool = False) -> Optional[float]:
        """
        Get the hourly price for a specific machine type in a zone.
        
        Args:
            machine_type: The machine type (e.g., "n1-standard-1", "e2-medium")
            zone: The zone (e.g., "us-central1-a")
            is_preemptible: Whether the instance is preemptible (Spot VM)
            
        Returns:
            Hourly price or None if not found
        """
        cache_key = f"{machine_type}:{zone}:{'preemptible' if is_preemptible else 'on-demand'}"
        if cache_key in self._machine_type_prices:
            return self._machine_type_prices[cache_key]
        
        try:
            # Extract region from zone (e.g., "us-central1" from "us-central1-a")
            region = "-".join(zone.split("-")[:-1])
            
            # Discover Compute Engine service ID if not already done
            compute_service_id = self._discover_compute_service_id()
            if not compute_service_id:
                logger.error("Could not discover Compute Engine service ID")
                return None
            
            # Get machine type family from the machine type string
            machine_family = machine_type.split("-")[0].upper()
            
            # Search for the specific machine type SKU
            parent = f"services/{compute_service_id}"
            skus = self.client.list_skus(parent=parent)
            
            for sku in skus:
                description = sku.description.lower()
                
                # Check for machine type, region, and preemptible status
                is_matching_machine_type = machine_type.lower() in description
                is_matching_region = region.lower() in description
                is_matching_preemptible = ("preemptible" in description) == is_preemptible
                is_commitment = "commitment" in description
                
                if is_matching_machine_type and is_matching_region and is_matching_preemptible and not is_commitment:
                    # Get pricing
                    price = self._extract_sku_price(sku)
                    if price is not None:
                        self._machine_type_prices[cache_key] = price
                        logger.info(
                            "Found machine type pricing",
                            machine_type=machine_type,
                            zone=zone,
                            is_preemptible=is_preemptible,
                            price=price
                        )
                        return price
            
            logger.warning(
                "Machine type pricing not found",
                machine_type=machine_type,
                zone=zone,
                is_preemptible=is_preemptible
            )
            return None
            
        except Exception as e:
            logger.error(
                "Failed to get machine type pricing",
                machine_type=machine_type,
                zone=zone,
                is_preemptible=is_preemptible,
                error=str(e)
            )
            return None
    
    def _discover_gce_skus(self) -> Dict[str, Dict]:
        """
        Dynamically discover GCE SKUs from the Google Cloud Billing API.
        
        Returns:
            Dictionary mapping metric types to discovered SKU information
        """
        if self._discovered_skus is not None:
            return self._discovered_skus
        
        discovered_skus = {}
        
        try:
            # First, discover the Compute Engine service ID
            compute_service_id = self._discover_compute_service_id()
            if not compute_service_id:
                logger.error("Could not discover Compute Engine service ID")
                return {}
            
            logger.info("Discovered Compute Engine service ID", service_id=compute_service_id)
            
            # Then discover relevant SKUs for Compute Engine
            parent = f"services/{compute_service_id}"
            skus = self.client.list_skus(parent=parent)
            
            for sku in skus:
                description = sku.description.lower()
                
                # Categorize SKUs based on description patterns
                # VM instance hours (various machine types)
                if any(mt in description for mt in ["n1", "n2", "e2", "c2", "m1", "m2", "a2", "g2", "t2"]) and "hour" in description:
                    if "compute.googleapis.com/instance/uptime" not in discovered_skus:
                        discovered_skus["compute.googleapis.com/instance/uptime"] = {
                            "service_id": compute_service_id,
                            "sku_id": sku.sku_id,
                            "description": sku.description,
                            "category": "compute_time"
                        }
                        logger.info("Discovered VM Instance Hours SKU", sku_id=sku.sku_id, description=sku.description)
                
                # Network egress
                elif any(keyword in description for keyword in ["network", "egress", "internet"]) and "gib" in description:
                    discovered_skus["compute.googleapis.com/instance/network/sent_bytes_count"] = {
                        "service_id": compute_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "network_egress"
                    }
                    logger.info("Discovered Network Egress SKU", sku_id=sku.sku_id, description=sku.description)
                
                # Persistent disk operations
                elif "pd" in description and "iops" in description:
                    discovered_skus["compute.googleapis.com/instance/disk/read_bytes_count"] = {
                        "service_id": compute_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "disk_operations"
                    }
                    discovered_skus["compute.googleapis.com/instance/disk/write_bytes_count"] = {
                        "service_id": compute_service_id,
                        "sku_id": sku.sku_id,
                        "description": sku.description,
                        "category": "disk_operations"
                    }
                    logger.info("Discovered Disk Operations SKU", sku_id=sku.sku_id, description=sku.description)
            
            # Cache the results
            self._discovered_skus = discovered_skus
            logger.info("GCE SKU discovery completed", discovered_count=len(discovered_skus))
            
        except Exception as e:
            logger.error("Failed to discover GCE SKUs", error=str(e))
            return {}
        
        return discovered_skus
    
    def _discover_compute_service_id(self) -> Optional[str]:
        """
        Discover the Compute Engine service ID from the Google Cloud Billing API.
        
        Returns:
            Compute Engine service ID or None if not found
        """
        try:
            services = self.client.list_services()
            
            for service in services:
                display_name = service.display_name.lower()
                # Look for Compute Engine service
                if "compute engine" in display_name or "compute" in display_name:
                    service_id = service.name.split('/')[-1]
                    logger.debug("Found Compute Engine service", 
                               service_id=service_id, 
                               display_name=service.display_name)
                    return service_id
            
            logger.warning("Compute Engine service not found in billing services")
            return None
            
        except Exception as e:
            logger.error("Failed to discover Compute Engine service ID", error=str(e))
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
                        "Retrieved GCE dynamic pricing",
                        metric=metric_type,
                        sku_id=sku_info["sku_id"],
                        price=price
                    )
                else:
                    # Set default prices for GCE metrics
                    default_prices = self._get_default_pricing()
                    if metric_type in default_prices:
                        pricing[metric_type] = default_prices[metric_type]
                        logger.warning(
                            "Using default GCE pricing",
                            metric=metric_type,
                            price=default_prices[metric_type]
                        )
            except Exception as e:
                logger.error(
                    "Failed to get GCE dynamic pricing",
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
                    return self._extract_sku_price(sku)
            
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
    
    def _extract_sku_price(self, sku) -> Optional[float]:
        """
        Extract price from a SKU object.
        
        Args:
            sku: The SKU object from billing API
            
        Returns:
            Price per unit or None if not found
        """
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
                            "Extracted SKU price",
                            sku_id=sku.sku_id,
                            description=sku.description,
                            price=price
                        )
                        return price
        
        return None
