"""Tests for GCE pricing service."""

import pytest
from unittest.mock import Mock, MagicMock, patch
from google.cloud import billing_v1
from src.cloud_cost_metrics.config import Config
from src.cloud_cost_metrics.gce_pricing_service import GCEPricingService


@pytest.fixture
def config():
    """Create test configuration."""
    config = Mock(spec=Config)
    config.project_id = "test-project"
    config.billing_account_id = None
    config.gce_sku_categories = {
        "compute_time": ["compute.googleapis.com/instance/uptime"],
        "network_egress": ["compute.googleapis.com/instance/network/sent_bytes_count"],
    }
    return config


@pytest.fixture
def pricing_service(config):
    """Create GCE pricing service instance."""
    with patch("src.cloud_cost_metrics.gce_pricing_service.billing_v1.CloudCatalogClient"):
        return GCEPricingService(config)


def test_init(pricing_service, config):
    """Test GCEPricingService initialization."""
    assert pricing_service.config == config
    assert pricing_service._discovered_skus is None
    assert pricing_service._machine_type_prices == {}


def test_discover_compute_service_id(pricing_service):
    """Test discovering Compute Engine service ID."""
    # Mock service list
    mock_service = Mock()
    mock_service.display_name = "Compute Engine"
    mock_service.name = "services/12345-compute"
    
    pricing_service.client.list_services.return_value = [mock_service]
    
    service_id = pricing_service._discover_compute_service_id()
    
    assert service_id == "12345-compute"


def test_discover_compute_service_id_not_found(pricing_service):
    """Test when Compute Engine service is not found."""
    # Mock service list without Compute Engine
    mock_service = Mock()
    mock_service.display_name = "Cloud Storage"
    mock_service.name = "services/67890-storage"
    
    pricing_service.client.list_services.return_value = [mock_service]
    
    service_id = pricing_service._discover_compute_service_id()
    
    assert service_id is None


def test_discover_gce_skus(pricing_service):
    """Test discovering GCE SKUs."""
    # Mock service discovery
    mock_service = Mock()
    mock_service.display_name = "Compute Engine"
    mock_service.name = "services/12345-compute"
    pricing_service.client.list_services.return_value = [mock_service]
    
    # Mock SKUs
    mock_sku1 = Mock()
    mock_sku1.sku_id = "sku-vm-hours"
    mock_sku1.description = "N1 Standard Instance Core running in Americas per hour"
    
    mock_sku2 = Mock()
    mock_sku2.sku_id = "sku-network"
    mock_sku2.description = "Network Internet Egress from Americas to Americas per GiB"
    
    pricing_service.client.list_skus.return_value = [mock_sku1, mock_sku2]
    
    skus = pricing_service._discover_gce_skus()
    
    assert "compute.googleapis.com/instance/uptime" in skus
    assert skus["compute.googleapis.com/instance/uptime"]["sku_id"] == "sku-vm-hours"
    assert "compute.googleapis.com/instance/network/sent_bytes_count" in skus
    assert skus["compute.googleapis.com/instance/network/sent_bytes_count"]["sku_id"] == "sku-network"


def test_get_machine_type_price(pricing_service):
    """Test getting machine type specific pricing."""
    # Mock service discovery
    mock_service = Mock()
    mock_service.display_name = "Compute Engine"
    mock_service.name = "services/12345-compute"
    pricing_service.client.list_services.return_value = [mock_service]
    
    # Mock SKU for n1-standard-1
    mock_sku = Mock()
    mock_sku.sku_id = "sku-n1-standard"
    mock_sku.description = "n1-standard-1 running in us-central1"  # Lowercase to match search
    
    # Mock pricing info
    mock_pricing_info = Mock()
    mock_tier = Mock()
    mock_tier.unit_price.units = 0
    mock_tier.unit_price.nanos = 40000000  # $0.04
    mock_pricing_info.pricing_expression.tiered_rates = [mock_tier]
    mock_sku.pricing_info = [mock_pricing_info]
    
    pricing_service.client.list_skus.return_value = [mock_sku]
    
    price = pricing_service.get_machine_type_price("n1-standard-1", "us-central1-a")
    
    assert price == 0.04


def test_get_machine_type_price_cached(pricing_service):
    """Test machine type price caching."""
    # Pre-populate cache
    pricing_service._machine_type_prices["n1-standard-1:us-central1-a"] = 0.05
    
    price = pricing_service.get_machine_type_price("n1-standard-1", "us-central1-a")
    
    # Should return cached value without API call
    assert price == 0.05
    pricing_service.client.list_skus.assert_not_called()


def test_extract_sku_price(pricing_service):
    """Test extracting price from SKU object."""
    mock_sku = Mock()
    mock_sku.sku_id = "test-sku"
    mock_sku.description = "Test SKU"
    
    # Mock pricing info
    mock_pricing_info = Mock()
    mock_tier = Mock()
    mock_tier.unit_price.units = 1
    mock_tier.unit_price.nanos = 500000000  # $1.50
    mock_pricing_info.pricing_expression.tiered_rates = [mock_tier]
    mock_sku.pricing_info = [mock_pricing_info]
    
    price = pricing_service._extract_sku_price(mock_sku)
    
    assert price == 1.5


def test_extract_sku_price_no_pricing(pricing_service):
    """Test extracting price when SKU has no pricing info."""
    mock_sku = Mock()
    mock_sku.sku_id = "test-sku"
    mock_sku.description = "Test SKU"
    mock_sku.pricing_info = []
    
    price = pricing_service._extract_sku_price(mock_sku)
    
    assert price is None


def test_get_gce_pricing_success(pricing_service):
    """Test successful retrieval of GCE pricing."""
    # Mock service discovery
    mock_service = Mock()
    mock_service.display_name = "Compute Engine"
    mock_service.name = "services/12345-compute"
    pricing_service.client.list_services.return_value = [mock_service]
    
    # Mock SKUs
    mock_sku1 = Mock()
    mock_sku1.sku_id = "sku-vm"
    mock_sku1.description = "E2 Standard Instance Core running per hour"
    
    mock_pricing_info = Mock()
    mock_tier = Mock()
    mock_tier.unit_price.units = 0
    mock_tier.unit_price.nanos = 35000000  # $0.035
    mock_pricing_info.pricing_expression.tiered_rates = [mock_tier]
    mock_sku1.pricing_info = [mock_pricing_info]
    
    pricing_service.client.list_skus.return_value = [mock_sku1]
    
    pricing = pricing_service.get_gce_pricing()
    
    assert "compute.googleapis.com/instance/uptime" in pricing
    assert pricing["compute.googleapis.com/instance/uptime"] == 0.035


def test_get_gce_pricing_with_defaults(pricing_service):
    """Test GCE pricing with default values when SKU discovery fails."""
    # Mock service discovery failure
    pricing_service.client.list_services.return_value = []
    
    # Should raise an error when no SKUs are discovered
    with pytest.raises(RuntimeError, match="SKU_DISCOVERY_FAILED"):
        pricing = pricing_service.get_gce_pricing()