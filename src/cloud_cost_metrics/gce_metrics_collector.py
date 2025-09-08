"""Collect usage metrics from Google Compute Engine."""

from datetime import datetime
from typing import List, Dict, Any
import structlog
from google.cloud import monitoring_v3
from google.api_core import exceptions
from .config import Config

logger = structlog.get_logger()


class GCEMetricsCollector:
    """Collects usage metrics from Google Compute Engine."""
    
    def __init__(self, config: Config):
        self.config = config
        self.client = monitoring_v3.MetricServiceClient()
        self.project_name = f"projects/{config.project_id}"
    
    def collect_gce_metrics(
        self, 
        start_time: datetime, 
        end_time: datetime
    ) -> List[Dict[str, Any]]:
        """
        Collect GCE usage metrics for the specified time range.
        
        Args:
            start_time: Start of the time range
            end_time: End of the time range
            
        Returns:
            List of metric data points with labels
        """
        all_metrics = []
        has_any_metrics = False
        
        for metric_type in self.config.gce_metrics:
            try:
                metrics = self._fetch_metric(metric_type, start_time, end_time)
                if metrics:
                    all_metrics.extend(metrics)
                    has_any_metrics = True
                logger.info(
                    "Collected GCE metric", 
                    metric_type=metric_type, 
                    count=len(metrics)
                )
            except exceptions.GoogleAPIError as e:
                logger.error(
                    "Failed to collect GCE metric", 
                    metric_type=metric_type, 
                    error=str(e)
                )
        
        if not has_any_metrics:
            logger.info("No GCE instances found, will publish zero-value metrics")
        
        return all_metrics
    
    def _fetch_metric(
        self, 
        metric_type: str, 
        start_time: datetime, 
        end_time: datetime
    ) -> List[Dict[str, Any]]:
        """
        Fetch a specific metric from Cloud Monitoring for GCE.
        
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
        
        # NOTE: All GCE metrics currently being collected are CUMULATIVE metrics.
        # For CUMULATIVE metrics, ALIGN_DELTA is used to calculate the total usage
        # during the alignment period. This is the most accurate way to measure
        # usage for cost calculation. If GAUGE metrics are added in the future,
        # a different aligner (e.g., ALIGN_MEAN) may be needed for those metrics.
        aggregation = monitoring_v3.Aggregation(
            {
                "alignment_period": {"seconds": self.config.metrics_interval_minutes * 60},
                "per_series_aligner": monitoring_v3.Aggregation.Aligner.ALIGN_DELTA,
            }
        )
        
        # Build filter with optional zone filtering
        filter_str = f'metric.type="{metric_type}"'
        if hasattr(self.config, 'gce_zones') and self.config.gce_zones:
            zones_filter = ' OR '.join([f'resource.labels.zone="{zone}"' for zone in self.config.gce_zones])
            filter_str = f'{filter_str} AND ({zones_filter})'
        
        results = self.client.list_time_series(
            request={
                "name": self.project_name,
                "filter": filter_str,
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
            
            metric_value = self._get_point_value(time_series.points[0]) if time_series.points else 0.0

            metrics.append({
                "metric_type": metric_type,
                "value": metric_value,
                "instance_id": resource_labels.get("instance_id", "unknown"),
                "zone": resource_labels.get("zone", "unknown"),
                "machine_type": self._extract_machine_type(resource_labels),
                "labels": {
                    **resource_labels,
                    **metric_labels,
                },
            })
        
        return metrics
    
    def _extract_machine_type(self, resource_labels: Dict[str, Any]) -> str:
        """
        Extract machine type from resource labels.
        
        The machine type info might be in metadata or we might need to query it.
        For now, return a placeholder that can be enriched later.
        """
        # This will be enriched by the GCEConfigService
        return resource_labels.get("machine_type", "unknown")
    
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