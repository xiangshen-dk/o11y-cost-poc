"""Configuration management for the Cloud Cost Metrics service."""

import os
from dataclasses import dataclass, field
from typing import Optional, List, Dict


def get_env(key: str, default: str = "") -> str:
    """Get environment variable value."""
    return os.environ.get(key, default)


@dataclass
class Config:
    """Service configuration."""
    
    project_id: str = field(default_factory=lambda: get_env("GCP_PROJECT_ID"))
    billing_account_id: Optional[str] = field(default_factory=lambda: get_env("BILLING_ACCOUNT_ID") or None)
    
    # Monitoring configuration
    metrics_interval_minutes: int = int(os.environ.get("METRICS_INTERVAL_MINUTES", "5"))
    
    # Timestamp configuration
    # Set USE_TEST_TIMESTAMP=true for local testing with fixed timestamp
    # In production, leave unset or set to false to use current time
    use_test_timestamp: bool = get_env("USE_TEST_TIMESTAMP", "").lower() in ("true", "1", "yes")
    test_timestamp: str = get_env("TEST_TIMESTAMP", "2025-08-12T18:30:00")
    
    # Cloud Run metrics to monitor (for both services and jobs)
    # Based on https://cloud.google.com/monitoring/api/metrics_gcp#gcp-run
    cloudrun_metrics = [
        # Service metrics
        "run.googleapis.com/container/billable_instance_time",  # CPU/Memory time for services
        "run.googleapis.com/container/network/sent_bytes_count",  # Network egress
        "run.googleapis.com/request_count",  # Request count for services
        # Job metrics - Note: Jobs use container metrics too, not separate job metrics
        "run.googleapis.com/job/completed_execution_count",  # Job execution count
        # Note: Jobs also use container/billable_instance_time for their compute time
    ]
    
    # SKU mapping for cost aggregation
    sku_categories = {
        "cpu_memory": [
            "run.googleapis.com/container/billable_instance_time",  # Used by both services and jobs
        ],
        "network_egress": [
            "run.googleapis.com/container/network/sent_bytes_count",
        ],
        "requests": [
            "run.googleapis.com/request_count",
        ],
        "job_executions": [
            "run.googleapis.com/job/completed_execution_count",
        ],
    }
    
    # Custom metric namespace
    custom_metric_namespace: str = "custom.googleapis.com/cloudrun"
    custom_metric_name: str = "estimated_cost"
    
    # Service type configuration
    service_type: str = field(default_factory=lambda: get_env("SERVICE_TYPE", "all"))  # "cloudrun", "gce", or "all"
    
    # GCE metrics to monitor
    # Based on https://cloud.google.com/monitoring/api/metrics_gcp#gcp-compute
    gce_metrics = [
        "compute.googleapis.com/instance/uptime",  # VM uptime for billing
        "compute.googleapis.com/instance/cpu/utilization",  # CPU utilization
        "compute.googleapis.com/instance/network/sent_bytes_count",  # Network egress
    ]
    
    # GCE SKU mapping for cost aggregation
    gce_sku_categories = {
        "compute_time": [
            "compute.googleapis.com/instance/uptime",
        ],
        "network_egress": [
            "compute.googleapis.com/instance/network/sent_bytes_count",
        ],
    }
    
    # GCE-specific configuration
    gce_zones: List[str] = field(default_factory=lambda: get_env("GCE_ZONES", "").split(",") if get_env("GCE_ZONES") else [])
    gce_instance_filters: Dict[str, str] = field(default_factory=dict)  # For filtering specific instances
    
    # GCE custom metric namespace
    gce_custom_metric_namespace: str = "custom.googleapis.com/gce"
    gce_custom_metric_name: str = "estimated_cost"

    # Default GCE pricing (fallback when SKU discovery fails)
    DEFAULT_GCE_COMPUTE_PRICE_PER_HOUR: float = 0.04
    DEFAULT_GCE_PREEMPTIBLE_COMPUTE_PRICE_PER_HOUR: float = 0.01
    DEFAULT_GCE_EGRESS_PRICE_PER_GB: float = 0.12
    
    # Default GPU pricing per hour (fallback when SKU discovery fails)
    # Prices are approximate and may vary by region
    DEFAULT_GPU_PRICES_PER_HOUR: Dict[str, Dict[str, float]] = field(default_factory=lambda: {
        "nvidia-tesla-t4": {"on_demand": 0.35, "preemptible": 0.11},
        "nvidia-tesla-v100": {"on_demand": 2.48, "preemptible": 0.74},
        "nvidia-tesla-a100": {"on_demand": 3.67, "preemptible": 1.10},
        "nvidia-tesla-a100-80gb": {"on_demand": 5.00, "preemptible": 1.50},
        "nvidia-tesla-k80": {"on_demand": 0.45, "preemptible": 0.135},
        "nvidia-tesla-p4": {"on_demand": 0.60, "preemptible": 0.18},
        "nvidia-tesla-p100": {"on_demand": 1.46, "preemptible": 0.43},
        "nvidia-l4": {"on_demand": 0.65, "preemptible": 0.20},
    })
    
    def validate(self) -> None:
        """Validate required configuration."""
        if not self.project_id:
            raise ValueError("GCP_PROJECT_ID environment variable is required")
        
    def __post_init__(self):
        """Validate configuration on initialization."""
        self.validate()
