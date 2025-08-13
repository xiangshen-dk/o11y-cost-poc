"""Retrieve Cloud Run service and job configurations for CPU/memory limits."""

from typing import Dict, Any, Optional, Tuple
import structlog
from google.cloud import run_v2
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class CloudRunConfigService:
    """Retrieves Cloud Run service and job configurations."""
    
    def __init__(self, config: Config):
        self.config = config
        self.services_client = run_v2.ServicesClient()
        self.jobs_client = run_v2.JobsClient()
        self.project_id = config.project_id
        
        # Cache for configurations to avoid repeated API calls
        self._service_cache: Dict[str, Tuple[float, float]] = {}
        self._job_cache: Dict[str, Tuple[float, float]] = {}
    
    def get_service_resources(self, service_name: str, location: str) -> Tuple[float, float]:
        """
        Get CPU and memory configuration for a Cloud Run service.
        
        Args:
            service_name: Name of the Cloud Run service
            location: Region where the service is deployed
            
        Returns:
            Tuple of (cpu_cores, memory_gb)
        """
        cache_key = f"{location}/{service_name}"
        
        # Check cache first
        if cache_key in self._service_cache:
            return self._service_cache[cache_key]
        
        try:
            # Construct the resource name
            name = f"projects/{self.project_id}/locations/{location}/services/{service_name}"
            
            # Get the service configuration
            service = self.services_client.get_service(name=name)
            
            # Extract CPU and memory from the template
            template = service.template
            if template and template.containers:
                container = template.containers[0]  # Use first container
                resources = container.resources
                
                # Parse CPU (e.g., "1", "1000m", "2")
                cpu_str = resources.limits.get("cpu", "1")
                cpu_cores = self._parse_cpu(cpu_str)
                
                # Parse memory (e.g., "512Mi", "1Gi", "2G")
                memory_str = resources.limits.get("memory", "512Mi")
                memory_gb = self._parse_memory(memory_str)
                
                self._service_cache[cache_key] = (cpu_cores, memory_gb)
                
                logger.info(
                    "Retrieved service configuration",
                    service=service_name,
                    location=location,
                    cpu_cores=cpu_cores,
                    memory_gb=memory_gb
                )
                
                return cpu_cores, memory_gb
                
        except exceptions.NotFound:
            logger.warning(
                "Service not found",
                service=service_name,
                location=location
            )
        except Exception as e:
            logger.error(
                "Failed to get service configuration",
                service=service_name,
                location=location,
                error=str(e)
            )
        
        # Return defaults if we can't get the config
        default = (1.0, 0.512)  # 1 vCPU, 512MB
        self._service_cache[cache_key] = default
        return default
    
    def get_job_resources(self, job_name: str, location: str) -> Tuple[float, float]:
        """
        Get CPU and memory configuration for a Cloud Run job.
        
        Args:
            job_name: Name of the Cloud Run job
            location: Region where the job is deployed
            
        Returns:
            Tuple of (cpu_cores, memory_gb)
        """
        cache_key = f"{location}/{job_name}"
        
        # Check cache first
        if cache_key in self._job_cache:
            return self._job_cache[cache_key]
        
        try:
            # Construct the resource name
            name = f"projects/{self.project_id}/locations/{location}/jobs/{job_name}"
            
            # Get the job configuration
            job = self.jobs_client.get_job(name=name)
            
            # Extract CPU and memory from the template
            template = job.template.template
            if template and template.containers:
                container = template.containers[0]  # Use first container
                resources = container.resources
                
                # Parse CPU
                cpu_str = resources.limits.get("cpu", "1")
                cpu_cores = self._parse_cpu(cpu_str)
                
                # Parse memory
                memory_str = resources.limits.get("memory", "512Mi")
                memory_gb = self._parse_memory(memory_str)
                
                self._job_cache[cache_key] = (cpu_cores, memory_gb)
                
                logger.info(
                    "Retrieved job configuration",
                    job=job_name,
                    location=location,
                    cpu_cores=cpu_cores,
                    memory_gb=memory_gb
                )
                
                return cpu_cores, memory_gb
                
        except exceptions.NotFound:
            logger.warning(
                "Job not found",
                job=job_name,
                location=location
            )
        except Exception as e:
            logger.error(
                "Failed to get job configuration",
                job=job_name,
                location=location,
                error=str(e)
            )
        
        # Return defaults if we can't get the config
        default = (1.0, 0.512)  # 1 vCPU, 512MB
        self._job_cache[cache_key] = default
        return default
    
    def _parse_cpu(self, cpu_str: str) -> float:
        """
        Parse CPU string to float cores.
        Examples: "1" -> 1.0, "1000m" -> 1.0, "500m" -> 0.5
        """
        if not cpu_str:
            return 1.0
            
        cpu_str = cpu_str.strip()
        
        # Handle millicores (e.g., "1000m")
        if cpu_str.endswith("m"):
            return float(cpu_str[:-1]) / 1000.0
        
        # Handle direct core count
        return float(cpu_str)
    
    def _parse_memory(self, memory_str: str) -> float:
        """
        Parse memory string to GB.
        Examples: "512Mi" -> 0.512, "1Gi" -> 1.0, "2G" -> 2.0
        """
        if not memory_str:
            return 0.512
            
        memory_str = memory_str.strip()
        
        # Handle different units
        if memory_str.endswith("Gi"):
            return float(memory_str[:-2])
        elif memory_str.endswith("G"):
            return float(memory_str[:-1])
        elif memory_str.endswith("Mi"):
            return float(memory_str[:-2]) / 1024.0
        elif memory_str.endswith("M"):
            return float(memory_str[:-1]) / 1024.0
        elif memory_str.endswith("Ki"):
            return float(memory_str[:-2]) / (1024.0 * 1024.0)
        elif memory_str.endswith("K"):
            return float(memory_str[:-1]) / (1024.0 * 1024.0)
        
        # Assume bytes if no unit
        return float(memory_str) / (1024.0 ** 3)