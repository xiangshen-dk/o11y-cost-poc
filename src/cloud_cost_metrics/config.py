"""Configuration management for the Cloud Cost Metrics service."""

import os
from dataclasses import dataclass, field
from typing import Optional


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
    
    def validate(self) -> None:
        """Validate required configuration."""
        if not self.project_id:
            raise ValueError("GCP_PROJECT_ID environment variable is required")
        
    def __post_init__(self):
        """Validate configuration on initialization."""
        self.validate()