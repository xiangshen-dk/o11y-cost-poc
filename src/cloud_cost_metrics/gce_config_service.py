"""Retrieve GCE instance configuration details."""

from typing import Dict, Any, Optional, List
import structlog
from google.cloud import compute_v1
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class GCEConfigService:
    """Service to retrieve GCE instance configuration details."""
    
    def __init__(self, config: Config):
        self.config = config
        self.instances_client = compute_v1.InstancesClient()
        self.zones_client = compute_v1.ZonesClient()
        self._instance_cache = {}  # Cache instance details
        self._zone_cache = None  # Cache available zones
    
    def get_instance_details(self, instance_id: str, zone: str) -> Dict[str, Any]:
        """
        Get detailed configuration for a GCE instance.
        
        Args:
            instance_id: The instance ID
            zone: The zone where the instance is located
            
        Returns:
            Dictionary with instance configuration details
        """
        cache_key = f"{zone}:{instance_id}"
        if cache_key in self._instance_cache:
            return self._instance_cache[cache_key]
        
        try:
            instance = self.instances_client.get(
                project=self.config.project_id,
                zone=zone,
                instance=instance_id
            )
            
            # Extract machine type from the URL
            # Format: zones/us-central1-a/machineTypes/n1-standard-1
            machine_type = "unknown"
            if instance.machine_type:
                machine_type = instance.machine_type.split("/")[-1]
            
            # Check if instance is preemptible/spot
            is_preemptible = False
            if instance.scheduling:
                is_preemptible = instance.scheduling.preemptible or False
            
            # Get disk information
            disks = []
            for disk in instance.disks:
                disk_info = {
                    "type": "persistent-ssd" if "ssd" in str(disk.type).lower() else "persistent-standard",
                    "size_gb": disk.disk_size_gb if disk.disk_size_gb else 0,
                    "boot": disk.boot
                }
                disks.append(disk_info)
            
            # Get network interfaces
            network_interfaces = []
            for interface in instance.network_interfaces:
                network_info = {
                    "network": interface.network.split("/")[-1] if interface.network else "default",
                    "has_external_ip": bool(interface.access_configs)
                }
                network_interfaces.append(network_info)
            
            # Get labels and metadata
            labels = dict(instance.labels) if instance.labels else {}
            metadata = {}
            if instance.metadata and instance.metadata.items:
                for item in instance.metadata.items:
                    metadata[item.key] = item.value
            
            # Extract GPU/accelerator information
            gpu_type = None
            gpu_count = 0
            if hasattr(instance, 'guest_accelerators') and instance.guest_accelerators:
                # GCE API returns accelerators as a list
                for accelerator in instance.guest_accelerators:
                    if accelerator.accelerator_type:
                        # Extract type from URL format: zones/us-central1-a/acceleratorTypes/nvidia-tesla-t4
                        gpu_type = accelerator.accelerator_type.split('/')[-1]
                        gpu_count += accelerator.accelerator_count if accelerator.accelerator_count else 0
                
                logger.info(
                    "Found GPU accelerators on instance",
                    instance_id=instance_id,
                    gpu_type=gpu_type,
                    gpu_count=gpu_count
                )
            
            details = {
                "instance_id": instance_id,
                "name": instance.name,
                "zone": zone,
                "machine_type": machine_type,
                "status": instance.status,
                "is_preemptible": is_preemptible,
                "cpu_platform": instance.cpu_platform if instance.cpu_platform else "unknown",
                "disks": disks,
                "network_interfaces": network_interfaces,
                "labels": labels,
                "metadata": metadata,
                "creation_timestamp": instance.creation_timestamp,
                "gpu_type": gpu_type,
                "gpu_count": gpu_count
            }
            
            self._instance_cache[cache_key] = details
            logger.debug("Retrieved instance details", instance_id=instance_id, machine_type=machine_type)
            
            return details
            
        except exceptions.NotFound:
            logger.warning("Instance not found", instance_id=instance_id, zone=zone)
            return {
                "instance_id": instance_id,
                "zone": zone,
                "machine_type": "unknown",
                "status": "NOT_FOUND"
            }
        except Exception as e:
            logger.error(
                "Failed to get instance details",
                instance_id=instance_id,
                zone=zone,
                error=str(e)
            )
            return {
                "instance_id": instance_id,
                "zone": zone,
                "machine_type": "unknown",
                "status": "ERROR"
            }
    
    def list_instances_in_zones(self, zones: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """
        List all instances in specified zones or all zones.
        
        Args:
            zones: List of zones to check, or None for all zones
            
        Returns:
            List of instance details
        """
        instances = []
        
        # Get zones to check
        zones_to_check = zones if zones else self._get_all_zones()
        
        for zone in zones_to_check:
            try:
                # List instances in this zone
                request = compute_v1.ListInstancesRequest(
                    project=self.config.project_id,
                    zone=zone
                )
                
                page_result = self.instances_client.list(request=request)
                
                for instance in page_result:
                    details = self.get_instance_details(instance.name, zone)
                    instances.append(details)
                    
                logger.info(f"Found {len(page_result)} instances in zone {zone}")
                
            except Exception as e:
                logger.error(f"Failed to list instances in zone {zone}", error=str(e))
        
        return instances
    
    def _get_all_zones(self) -> List[str]:
        """
        Get all available zones in the project.
        
        Returns:
            List of zone names
        """
        if self._zone_cache is not None:
            return self._zone_cache
        
        zones = []
        try:
            request = compute_v1.ListZonesRequest(project=self.config.project_id)
            page_result = self.zones_client.list(request=request)
            
            for zone in page_result:
                zones.append(zone.name)
            
            self._zone_cache = zones
            logger.info(f"Discovered {len(zones)} zones in project")
            
        except Exception as e:
            logger.error("Failed to list zones", error=str(e))
            # Return common zones as fallback
            zones = [
                "us-central1-a", "us-central1-b", "us-central1-c",
                "us-east1-b", "us-east1-c", "us-east1-d",
                "us-west1-a", "us-west1-b", "us-west1-c"
            ]
        
        return zones
    
    def enrich_metrics_with_config(self, metrics: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Enrich metrics with instance configuration details.
        
        Args:
            metrics: List of metrics from GCEMetricsCollector
            
        Returns:
            Enriched metrics with machine type and other details
        """
        enriched = []
        
        for metric in metrics:
            instance_id = metric.get("instance_id", "unknown")
            zone = metric.get("zone", "unknown")
            
            if instance_id != "unknown" and zone != "unknown":
                details = self.get_instance_details(instance_id, zone)
                metric["machine_type"] = details.get("machine_type", "unknown")
                metric["is_preemptible"] = details.get("is_preemptible", False)
                metric["instance_name"] = details.get("name", instance_id)
                metric["instance_status"] = details.get("status", "UNKNOWN")
                
                # Add GPU information if present
                metric["gpu_type"] = details.get("gpu_type", None)
                metric["gpu_count"] = details.get("gpu_count", 0)
                
                # Add instance labels to metric labels
                if "labels" not in metric:
                    metric["labels"] = {}
                metric["labels"].update(details.get("labels", {}))
            
            enriched.append(metric)
        
        return enriched
