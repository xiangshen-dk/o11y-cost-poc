"""Tests for GCE metrics collector."""

import pytest
from datetime import datetime, timezone
from unittest.mock import Mock, MagicMock, patch
from google.cloud import monitoring_v3
from src.cloud_cost_metrics.config import Config
from src.cloud_cost_metrics.gce_metrics_collector import GCEMetricsCollector


@pytest.fixture
def config():
    """Create test configuration."""
    config = Mock(spec=Config)
    config.project_id = "test-project"
    config.gce_metrics = [
        "compute.googleapis.com/instance/uptime",
        "compute.googleapis.com/instance/network/sent_bytes_count",
    ]
    config.gce_zones = ["us-central1-a", "us-central1-b"]
    return config


@pytest.fixture
def collector(config):
    """Create GCE metrics collector instance."""
    with patch("src.cloud_cost_metrics.gce_metrics_collector.monitoring_v3.MetricServiceClient"):
        return GCEMetricsCollector(config)


def test_init(collector, config):
    """Test GCEMetricsCollector initialization."""
    assert collector.config == config
    assert collector.project_name == "projects/test-project"


def test_collect_gce_metrics_success(collector):
    """Test successful collection of GCE metrics."""
    # Mock time series data
    mock_point = Mock()
    mock_point.interval.end_time = datetime.now(timezone.utc)
    mock_point.value.double_value = 3600.0  # 1 hour of uptime
    
    mock_time_series = Mock()
    mock_time_series.resource.labels = {
        "instance_id": "1234567890",
        "zone": "us-central1-a",
    }
    mock_time_series.metric.labels = {}
    mock_time_series.points = [mock_point]
    
    # Mock the client response
    collector.client.list_time_series.return_value = [mock_time_series]
    
    # Collect metrics
    start_time = datetime(2025, 8, 12, 18, 0, 0)
    end_time = datetime(2025, 8, 12, 18, 5, 0)
    
    metrics = collector.collect_gce_metrics(start_time, end_time)
    
    # Verify results
    assert len(metrics) == 2  # 2 metric types
    assert metrics[0]["metric_type"] == "compute.googleapis.com/instance/uptime"
    assert metrics[0]["value"] == 3600.0
    assert metrics[0]["instance_id"] == "1234567890"
    assert metrics[0]["zone"] == "us-central1-a"


def test_collect_gce_metrics_no_data(collector):
    """Test collection when no metrics are available."""
    # Mock empty response
    collector.client.list_time_series.return_value = []
    
    start_time = datetime(2025, 8, 12, 18, 0, 0)
    end_time = datetime(2025, 8, 12, 18, 5, 0)
    
    metrics = collector.collect_gce_metrics(start_time, end_time)
    
    # Should return empty list
    assert metrics == []


def test_collect_gce_metrics_with_error(collector):
    """Test handling of API errors during collection."""
    from google.api_core import exceptions
    
    # Mock API error
    collector.client.list_time_series.side_effect = exceptions.GoogleAPIError("API Error")
    
    start_time = datetime(2025, 8, 12, 18, 0, 0)
    end_time = datetime(2025, 8, 12, 18, 5, 0)
    
    # Should handle error gracefully
    metrics = collector.collect_gce_metrics(start_time, end_time)
    assert metrics == []


def test_fetch_metric_with_zone_filter(collector):
    """Test metric fetching with zone filtering."""
    # Mock time series data
    mock_point = Mock()
    mock_point.interval.end_time = datetime.now(timezone.utc)
    mock_point.value.double_value = None
    mock_point.value.int64_value = 1024  # 1KB network traffic
    mock_point.value.bool_value = None
    
    mock_time_series = Mock()
    mock_time_series.resource.labels = {
        "instance_id": "9876543210",
        "zone": "us-central1-b",
    }
    mock_time_series.metric.labels = {}
    mock_time_series.points = [mock_point]
    
    collector.client.list_time_series.return_value = [mock_time_series]
    
    start_time = datetime(2025, 8, 12, 18, 0, 0)
    end_time = datetime(2025, 8, 12, 18, 5, 0)
    
    metrics = collector._fetch_metric(
        "compute.googleapis.com/instance/network/sent_bytes_count",
        start_time,
        end_time
    )
    
    # Verify zone filter was applied
    call_args = collector.client.list_time_series.call_args
    filter_str = call_args[1]["request"]["filter"]
    assert "us-central1-a" in filter_str or "us-central1-b" in filter_str
    
    # Verify metrics returned
    assert len(metrics) == 1
    assert metrics[0]["value"] == 1024.0


def test_get_point_value_double(collector):
    """Test extracting double value from point."""
    mock_point = Mock()
    mock_point.value.double_value = 123.45
    mock_point.value.int64_value = None
    mock_point.value.bool_value = None
    
    value = collector._get_point_value(mock_point)
    assert value == 123.45


def test_get_point_value_int64(collector):
    """Test extracting int64 value from point."""
    mock_point = Mock()
    mock_point.value.double_value = None
    mock_point.value.int64_value = 100
    mock_point.value.bool_value = None
    
    value = collector._get_point_value(mock_point)
    assert value == 100.0


def test_get_point_value_bool(collector):
    """Test extracting bool value from point."""
    mock_point = Mock()
    mock_point.value.double_value = None
    mock_point.value.int64_value = None
    mock_point.value.bool_value = True
    
    value = collector._get_point_value(mock_point)
    assert value == 1.0


def test_get_point_value_none(collector):
    """Test handling of missing value in point."""
    mock_point = Mock()
    mock_point.value.double_value = None
    mock_point.value.int64_value = None
    mock_point.value.bool_value = None
    
    value = collector._get_point_value(mock_point)
    assert value == 0.0