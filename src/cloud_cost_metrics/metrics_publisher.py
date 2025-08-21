"""Publish cost metrics to Cloud Monitoring."""

from datetime import datetime, timezone
from typing import List, Dict, Any
import structlog
from google.cloud import monitoring_v3
from google.api import metric_pb2, label_pb2
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class MetricsPublisher:
    """Publishes calculated cost metrics to Cloud Monitoring."""
    
    def __init__(self, config: Config):
        self.config = config
        self.client = monitoring_v3.MetricServiceClient()
        self.project_name = f"projects/{config.project_id}"
        self._ensure_metric_descriptors()
    
    def _ensure_metric_descriptors(self) -> None:
        """Create the custom metric descriptors for both Cloud Run and GCE if they don't exist."""
        # Create Cloud Run metric descriptor
        if self.config.service_type in ["cloudrun", "all"]:
            self._create_metric_descriptor(
                metric_type=f"{self.config.custom_metric_namespace}/{self.config.custom_metric_name}",
                display_name="Cloud Run Estimated Cost",
                description="Estimated cost for Cloud Run services for the collection window (e.g., 5-minute period)"
            )
        
        # Create GCE metric descriptor
        if self.config.service_type in ["gce", "all"]:
            self._create_metric_descriptor(
                metric_type=f"{self.config.gce_custom_metric_namespace}/{self.config.gce_custom_metric_name}",
                display_name="GCE Estimated Cost",
                description="Estimated cost for GCE instances for the collection window (e.g., 5-minute period)"
            )
    
    def _create_metric_descriptor(self, metric_type: str, display_name: str, description: str) -> None:
        """Create a custom metric descriptor if it doesn't exist."""
        descriptor = metric_pb2.MetricDescriptor()
        descriptor.type = metric_type
        descriptor.metric_kind = metric_pb2.MetricDescriptor.MetricKind.GAUGE
        descriptor.value_type = metric_pb2.MetricDescriptor.ValueType.DOUBLE
        descriptor.display_name = display_name
        descriptor.description = description
        descriptor.unit = "USD"  # Cost for the specific time window, not hourly
        
        # Define labels for SKU-based cost aggregation
        descriptor.labels.extend([
            label_pb2.LabelDescriptor(
                key="sku_type",
                value_type=label_pb2.LabelDescriptor.ValueType.STRING,
                description="SKU category (cpu_memory, network_egress, requests, job_executions)",
            ),
            label_pb2.LabelDescriptor(
                key="aggregation",
                value_type=label_pb2.LabelDescriptor.ValueType.STRING,
                description="Aggregation level (project_total)",
            ),
            label_pb2.LabelDescriptor(
                key="resource_count",
                value_type=label_pb2.LabelDescriptor.ValueType.INT64,
                description="Number of resources contributing to this cost",
            ),
            label_pb2.LabelDescriptor(
                key="service_type",
                value_type=label_pb2.LabelDescriptor.ValueType.STRING,
                description="Service type (cloudrun or gce)",
            ),
        ])
        
        try:
            # Try to create the descriptor
            self.client.create_metric_descriptor(
                name=self.project_name,
                metric_descriptor=descriptor
            )
            logger.info("Created metric descriptor", type=descriptor.type)
        except exceptions.AlreadyExists:
            logger.debug("Metric descriptor already exists", type=descriptor.type)
        except Exception as e:
            logger.error("Failed to create metric descriptor", error=str(e))
    
    def publish_cost_metrics(
        self, 
        cost_metrics: List[Dict[str, Any]], 
        timestamp: datetime
    ) -> int:
        """
        Publish cost metrics to Cloud Monitoring.
        
        Args:
            cost_metrics: List of calculated cost metrics
            timestamp: Timestamp for the metrics
            
        Returns:
            Number of metrics successfully published
        """
        if not cost_metrics:
            logger.warning("No cost metrics to publish")
            return 0
        
        series_list = []
        
        for metric in cost_metrics:
            try:
                series = self._create_time_series(metric, timestamp)
                series_list.append(series)
            except Exception as e:
                logger.error(
                    "Failed to create time series",
                    metric=metric,
                    error=str(e)
                )
        
        if not series_list:
            return 0
        
        # Batch write time series
        published_count = 0
        batch_size = 200  # Cloud Monitoring API limit
        
        for i in range(0, len(series_list), batch_size):
            batch = series_list[i:i + batch_size]
            try:
                self.client.create_time_series(
                    name=self.project_name,
                    time_series=batch
                )
                published_count += len(batch)
                logger.info(
                    "Published metric batch",
                    count=len(batch),
                    total_published=published_count
                )
            except exceptions.GoogleAPIError as e:
                logger.error(
                    "Failed to publish metric batch",
                    batch_size=len(batch),
                    error=str(e)
                )
        
        return published_count
    
    def _create_time_series(
        self, 
        metric: Dict[str, Any], 
        timestamp: datetime
    ) -> monitoring_v3.TimeSeries:
        """
        Create a time series object for a cost metric.
        
        Args:
            metric: Cost metric data
            timestamp: Timestamp for the metric
            
        Returns:
            TimeSeries object ready for publishing
        """
        series = monitoring_v3.TimeSeries()
        
        # Set the metric type based on service type
        service_type = metric.get("labels", {}).get("service_type", "cloudrun")
        if service_type == "gce":
            series.metric.type = f"{self.config.gce_custom_metric_namespace}/{self.config.gce_custom_metric_name}"
        else:
            series.metric.type = f"{self.config.custom_metric_namespace}/{self.config.custom_metric_name}"
        
        # Get labels from the metric
        labels = metric.get("labels", {})
        
        # Set SKU-based labels
        series.metric.labels["sku_type"] = labels.get("sku_type", metric.get("sku_category", "unknown"))
        series.metric.labels["aggregation"] = labels.get("aggregation", "project_total")
        series.metric.labels["service_type"] = labels.get("service_type", "cloudrun")
        series.metric.labels["resource_count"] = str(metric.get("resource_count", 0))
        
        # Set the resource type to global
        # Note: cloud_run_revision is not writable for custom metrics
        # We use global and store Cloud Run specific info in metric labels
        series.resource.type = "global"
        # Global resource type has no labels - all info goes in metric labels
        
        # Add the data point
        point = monitoring_v3.Point()
        cost_value = metric.get("cost", 0.0)
        point.value.double_value = cost_value
        
        # Ensure timestamp is properly formatted for Google Cloud Monitoring
        # Convert naive datetime to UTC timezone-aware datetime
        if timestamp.tzinfo is None:
            # Treat naive datetime as UTC
            utc_timestamp = timestamp.replace(tzinfo=timezone.utc)
        else:
            # Convert to UTC if it has timezone info
            utc_timestamp = timestamp.astimezone(timezone.utc)
        
        point.interval.end_time = utc_timestamp
        
        series.points.append(point)
        
        # Log what we're publishing
        logger.debug(
            "Creating time series",
            sku_type=series.metric.labels.get("sku_type"),
            cost_value=cost_value,
            timestamp=timestamp.isoformat() if hasattr(timestamp, 'isoformat') else str(timestamp)
        )
        
        return series
