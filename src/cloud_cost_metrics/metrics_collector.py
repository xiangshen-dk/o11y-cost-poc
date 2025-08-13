"""Collect usage metrics from Cloud Monitoring API."""

from datetime import datetime
from typing import List, Dict, Any
import structlog
from google.cloud import monitoring_v3
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class MetricsCollector:
    """Collects usage metrics from Cloud Monitoring."""
    
    def __init__(self, config: Config):
        self.config = config
        self.client = monitoring_v3.MetricServiceClient()
        self.project_name = f"projects/{config.project_id}"
    
    def collect_cloudrun_metrics(
        self, 
        start_time: datetime, 
        end_time: datetime
    ) -> List[Dict[str, Any]]:
        """
        Collect Cloud Run usage metrics for the specified time range.
        
        Args:
            start_time: Start of the time range
            end_time: End of the time range
            
        Returns:
            List of metric data points with labels
        """
        all_metrics = []
        has_any_metrics = False
        
        for metric_type in self.config.cloudrun_metrics:
            try:
                metrics = self._fetch_metric(metric_type, start_time, end_time)
                if metrics:
                    all_metrics.extend(metrics)
                    has_any_metrics = True
                logger.info(
                    "Collected metric", 
                    metric_type=metric_type, 
                    count=len(metrics)
                )
            except exceptions.GoogleAPIError as e:
                logger.error(
                    "Failed to collect metric", 
                    metric_type=metric_type, 
                    error=str(e)
                )
        
        # If no metrics found at all, return empty list (will trigger zero-value publishing)
        if not has_any_metrics:
            logger.info("No Cloud Run services found, will publish zero-value metrics")
        
        return all_metrics
    
    def _fetch_metric(
        self, 
        metric_type: str, 
        start_time: datetime, 
        end_time: datetime
    ) -> List[Dict[str, Any]]:
        """
        Fetch a specific metric from Cloud Monitoring.
        
        Args:
            metric_type: The metric type to fetch
            start_time: Start of the time range
            end_time: End of the time range
            
        Returns:
            List of metric data points
        """
        interval = monitoring_v3.TimeInterval(
            {
                "end_time": end_time,
                "start_time": start_time,
            }
        )
        
        aggregation = monitoring_v3.Aggregation(
            {
                "alignment_period": {"seconds": 300},  # 5 minutes
                "per_series_aligner": monitoring_v3.Aggregation.Aligner.ALIGN_RATE,
            }
        )
        
        results = self.client.list_time_series(
            request={
                "name": self.project_name,
                "filter": f'metric.type="{metric_type}"',
                "interval": interval,
                "aggregation": aggregation,
                "view": monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
            }
        )
        
        metrics = []
        for time_series in results:
            # Extract resource labels
            resource_labels = {}
            if time_series.resource:
                resource_labels = dict(time_series.resource.labels)
            
            # Extract metric labels
            metric_labels = {}
            if time_series.metric:
                metric_labels = dict(time_series.metric.labels)
            
            # Process each data point
            for point in time_series.points:
                metrics.append({
                    "metric_type": metric_type,
                    "value": self._get_point_value(point),
                    "timestamp": point.interval.end_time,  # Use actual metric timestamp
                    "service": resource_labels.get("service_name", "unknown"),
                    "labels": {
                        **resource_labels,
                        **metric_labels,
                    },
                })
        
        return metrics
    
    def _get_point_value(self, point: monitoring_v3.Point) -> float:
        """Extract numeric value from a monitoring data point."""
        value = point.value
        
        # Check which field is set in the TypedValue
        if hasattr(value, 'double_value') and value.double_value is not None:
            return value.double_value
        elif hasattr(value, 'int64_value') and value.int64_value is not None:
            return float(value.int64_value)
        elif hasattr(value, 'bool_value') and value.bool_value is not None:
            return float(value.bool_value)
        else:
            # Default to 0 if no value is set
            return 0.0