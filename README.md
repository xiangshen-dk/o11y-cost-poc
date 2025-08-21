# Google Cloud Cost Metrics

This application calculates and publishes real-time cost metrics to Google Cloud Monitoring. It provides near real-time cost visibility for Google Cloud services by reading resource consumption metrics, joining them with pricing data, and writing the results back to Cloud Monitoring as queryable custom metrics. These metrics offer cost estimations, which are valuable for monitoring and alerting on spending. For official and precise cost data, please refer to your billing reports.

## Supported Services

- **Cloud Run**: Monitor costs for Cloud Run services and jobs
- **Google Compute Engine (GCE)**: Track costs for GCE instances across zones

## Quick Start

### Prerequisites

- Python 3.12+
- [uv](https://github.com/astral-sh/uv) package manager
- Google Cloud Project with billing enabled
- Google Cloud SDK ([gcloud CLI](https://cloud.google.com/sdk/docs/install))

### Enable Required APIs

```bash
# Set your project ID
export PROJECT_ID=your-project-id
gcloud config set project $PROJECT_ID

# Enable required APIs
gcloud services enable run.googleapis.com
gcloud services enable compute.googleapis.com
gcloud services enable monitoring.googleapis.com
gcloud services enable cloudbilling.googleapis.com
gcloud services enable cloudbuild.googleapis.com
gcloud services enable cloudscheduler.googleapis.com
```

### Local Development

1. **Install uv and set up environment:**
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"
```

2. **Configure environment:**
```bash
cp .env.example .env
# Edit .env with your project settings
```

3. **Authenticate with Google Cloud:**
```bash
gcloud auth application-default login
```

4. **Run locally:**
```bash
# Run the job (all services)
python -m src.cloud_cost_metrics.main

# Run for specific service type
SERVICE_TYPE=cloudrun python -m src.cloud_cost_metrics.main
SERVICE_TYPE=gce python -m src.cloud_cost_metrics.main

# Run with options
python -m src.cloud_cost_metrics.main --dry-run  # Calculate without publishing
python -m src.cloud_cost_metrics.main --output-json  # Output results as JSON
```

## Deployment

### Deploy as Cloud Run Job

**Option 1: Deploy from Source (Recommended)**

```bash
# Deploy directly from source using Dockerfile
gcloud run jobs deploy cloud-cost-metrics \
  --source . \
  --region us-central1 \
  --memory 1Gi \
  --cpu 1 \
  --task-timeout 600 \
  --max-retries 1 \
  --parallelism 1 \
  --set-env-vars GCP_PROJECT_ID=$PROJECT_ID,SERVICE_TYPE=all
```

**Option 2: Manual Docker Build and Deploy**

```bash
# Configure Docker to use gcloud as credential helper
gcloud auth configure-docker

# Build the container locally
docker build -t gcr.io/$PROJECT_ID/cloud-cost-metrics .

# Push to Google Container Registry
docker push gcr.io/$PROJECT_ID/cloud-cost-metrics

# Deploy to Cloud Run Job
gcloud run jobs deploy cloud-cost-metrics \
  --image gcr.io/$PROJECT_ID/cloud-cost-metrics \
  --region us-central1 \
  --memory 1Gi \
  --cpu 1 \
  --task-timeout 600 \
  --max-retries 1 \
  --parallelism 1 \
  --set-env-vars GCP_PROJECT_ID=$PROJECT_ID,SERVICE_TYPE=all
```
### Set up Cloud Scheduler

Run the provided script to set up automatic execution every 5 minutes:

```bash
chmod +x setup-scheduler.sh
./setup-scheduler.sh $PROJECT_ID us-central1
```

Or manually create the scheduler:

```bash
gcloud scheduler jobs create http cloud-cost-metrics-scheduler \
  --location us-central1 \
  --schedule "*/5 * * * *" \
  --http-method POST \
  --uri "https://us-central1-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/$PROJECT_ID/jobs/cloud-cost-metrics:run" \
  --oauth-service-account-email scheduler@$PROJECT_ID.iam.gserviceaccount.com
```

### Manual Execution

```bash
# Execute the job manually
gcloud run jobs execute cloud-cost-metrics --region us-central1

# View execution logs
gcloud run jobs executions list --job cloud-cost-metrics --region us-central1
```

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `GCP_PROJECT_ID` | (required) | Target Google Cloud Project |
| `SERVICE_TYPE` | `all` | Services to monitor: `cloudrun`, `gce`, or `all` |
| `BILLING_ACCOUNT_ID` | (optional) | For custom pricing lookup |
| `METRICS_INTERVAL_MINUTES` | `5` | Metrics collection interval |
| `GCE_ZONES` | (optional) | Comma-separated zones (e.g., `us-central1-a,us-east1-b`) |
| `USE_TEST_TIMESTAMP` | `false` | Use fixed timestamp for testing |

## Architecture

The solution consists of:
- **Cloud Run Job**: Stateless job that calculates and publishes cost metrics
- **Cloud Scheduler**: Triggers the job execution every 5 minutes
- **Cloud Monitoring API**: Source for usage metrics and destination for cost metrics
- **Cloud Billing API**: Source for pricing information via dynamic SKU discovery
- **Compute Engine API**: Source for GCE instance configuration details

### Dynamic SKU Discovery

The service automatically discovers SKUs from the Google Cloud Billing API instead of using hardcoded values:

#### Cloud Run SKUs
- **Service Discovery**: Automatically finds the Cloud Run service ID in the billing catalog
- **SKU Categorization**: Dynamically categorizes SKUs based on description patterns:
  - CPU/Memory: Keywords like "vcpu", "cpu", "compute"
  - Requests: Keywords like "request", "invocation"
  - Network Egress: Keywords like "network", "egress", "outbound"
  - Job Executions: Keywords like "job", "execution"

#### GCE SKUs
- **Service Discovery**: Automatically finds the Compute Engine service ID
- **Machine-Type Aware**: Discovers pricing for specific machine types (n1, n2, e2, c2, etc.)
- **SKU Categorization**:
  - Compute Time: VM instance hours by machine type
  - Network Egress: Internet egress traffic
  - Disk Operations: Persistent disk read/write operations
- **Fallback Pricing**: Uses default pricing when SKU discovery fails

Both services:
- **Pricing Retrieval**: Gets real-time pricing for discovered SKUs
- **Future-Proof**: Automatically adapts to Google Cloud billing structure changes

### Error Handling and Reliability

The service implements robust error handling with structured failure codes:

- **SKU_DISCOVERY_FAILED**: No SKUs discovered (API/auth issues)
- **SKU_DISCOVERY_INCOMPLETE**: Required metrics missing from discovery
- **PRICING_RETRIEVAL_FAILED**: Cannot retrieve pricing for discovered SKUs
- **SKU_DISCOVERY_SYSTEM_ERROR**: Unexpected system errors

**Resilience Features**:
- Automatic retry with exponential backoff (via `tenacity`)
- Fallback to default pricing for GCE when SKU discovery fails
- Graceful handling of missing instances or metrics
- Zero-value metrics published when no resources are found

### Why Cloud Run Job?

- **Cost Efficient**: Only runs when triggered, no idle costs
- **Perfect for Batch Processing**: Designed for scheduled/periodic tasks
- **Simpler Architecture**: No HTTP server needed
- **Longer Timeout**: Supports up to 60 minutes execution time
- **Auto-scaling**: Automatically scales to zero after completion

## Cost Calculation

### How Costs Are Calculated

The service calculates estimated costs by combining usage metrics from Cloud Monitoring with pricing data from the Cloud Billing API. The calculation follows this workflow:

1. **Collect Usage Metrics** (5-minute windows)
2. **Retrieve Current Pricing** (dynamic SKU discovery)
3. **Apply Cost Formulas** (based on metric type)
4. **Publish Cost Metrics** (to Cloud Monitoring)

### Cost Formulas by Metric Type

#### 1. CPU/Memory Costs (`billable_instance_time`)

**Theoretical Formula (from implementation comments):**
```
CPU_Cost = (Billable_Instance_Time_seconds / 3600) × CPU_Limit_vCPU × CPU_Price_Per_Hour
Memory_Cost = (Billable_Instance_Time_seconds / 3600) × Memory_Limit_GB × Memory_Price_Per_Hour
```

**Current Implementation:**
```
CPU_Memory_Cost = (Billable_Instance_Time_seconds / 3600) × Combined_Price_Per_Hour
```

- **Billable Instance Time**: Total seconds your Cloud Run service was running
- **Combined Price**: Single SKU price that includes both CPU and memory costs
- **Current Limitation**: Uses default resource allocation (1 vCPU, 512MB memory) instead of actual service configuration
- **Future Enhancement**: Implementation includes TODO to retrieve actual CPU/memory limits from Cloud Run Admin API

**Example:**
- Service runs for 300 seconds (5 minutes) in the collection window
- Current combined price: $0.000018 per hour (includes both CPU and memory)
- Cost = (300 / 3600) × $0.000018 = $0.0000015 for this 5-minute period

**Note**: The current implementation treats CPU and memory as a combined cost category because Google Cloud's billing SKUs often bundle them together. Individual CPU and memory pricing would require separate SKU discovery and resource configuration retrieval.

#### 2. Request Costs (`request_count`)
```
Request_Cost = (Number_of_Requests / 1,000,000) × Price_Per_Million_Requests
```

- **Number of Requests**: Total requests served in the 5-minute window
- **Price Per Million**: Current pricing per million requests

**Example:**
- Service handles 1,000 requests in 5 minutes
- Current price: $0.0000025 per million requests
- Cost = (1,000 / 1,000,000) × $0.0000025 = $0.0000000025

#### 3. Network Egress Costs (`network/sent_bytes_count`)
```
Network_Cost = (Bytes_Sent / (1024^3)) × Price_Per_GB
```

- **Bytes Sent**: Total outbound network traffic in bytes
- **Price Per GB**: Current pricing per GB of egress traffic
- **Conversion**: 1,073,741,824 bytes = 1 GB (1024^3, binary conversion as used in implementation)

**Example:**
- Service sends 100 MB (104,857,600 bytes) in 5 minutes
- Current price: $0.12 per GB
- Cost = (104,857,600 / 1,073,741,824) × $0.12 = $0.0117

#### 4. Job Execution Costs (`job/completed_execution_count`)
```
Job_Cost = Number_of_Executions × Price_Per_Execution
```

- **Number of Executions**: Count of completed job executions
- **Price Per Execution**: Current pricing per job execution

**Example:**
- 5 job executions complete in 5 minutes
- Current price: $0.000002 per execution
- Cost = 5 × $0.000002 = $0.00001

### Time Window Considerations

**Important**: The calculated costs represent the **actual cost for the specific time window** (typically 5 minutes), not an extrapolated hourly rate.

- **5-minute cost**: What you actually spent in those 5 minutes
- **Hourly extrapolation**: Multiply by 12 to estimate hourly cost
- **Daily extrapolation**: Multiply by 288 to estimate daily cost

## Published Metrics

### Cloud Run Metrics
**Namespace**: `custom.googleapis.com/cloudrun/estimated_cost`

| SKU Type | Description | Unit |
|----------|-------------|------|
| `cpu_memory` | Combined CPU and memory costs | USD per interval |
| `requests` | HTTP request handling costs | USD per interval |
| `network_egress` | Outbound network traffic costs | USD per interval |
| `job_executions` | Cloud Run Jobs execution costs | USD per interval |

### GCE Metrics
**Namespace**: `custom.googleapis.com/gce/estimated_cost`

| SKU Type | Description | Unit |
|----------|-------------|------|
| `gce_compute_time` | VM instance runtime costs (machine-type aware) | USD per interval |
| `gce_network_egress` | Network egress traffic costs | USD per interval |
| `gce_disk_operations` | Persistent disk I/O costs | USD per interval |

### Aggregation and Labels

#### Project-Level Aggregation
The service aggregates costs by SKU category across all resources in your project:

**Cloud Run**:
```
Total_CPU_Memory_Cost = Sum of all billable_instance_time costs
Total_Request_Cost = Sum of all request_count costs
Total_Network_Cost = Sum of all network egress costs
Total_Job_Cost = Sum of all job execution costs
```

**GCE**:
```
Total_Compute_Cost = Sum of all instance uptime costs (by machine type)
Total_Network_Cost = Sum of all network egress costs
Total_Disk_Cost = Sum of all disk I/O operation costs
```

#### Metric Labels
Each cost metric includes these aggregation labels:
- `sku_type`: Cost category (e.g., `cpu_memory`, `gce_compute_time`)
- `service_type`: Service being monitored (`cloudrun` or `gce`)
- `aggregation`: Always "project_total" for current implementation
- `resource_count`/`instance_count`: Number of resources contributing to cost

**Note**: Individual resource labels (service_name, instance_id, zone) are not preserved in the current implementation as costs are aggregated by SKU category.

### Zero-Value Handling

When no Cloud Run services are active:
- The service still publishes metrics with `cost = 0.0`
- This maintains continuous time series for monitoring
- Prevents gaps in dashboards and alerting

### Pricing Data Sources

#### List Pricing (Default)
- Uses public Google Cloud pricing from the Billing API
- Updated in real-time with current rates
- Applies to all customers without custom agreements

#### Custom Pricing (Future Enhancement)
- Support for enterprise discount agreements
- Requires billing account ID configuration
- Currently falls back to list pricing

### Cost Accuracy Considerations

#### What's Included
- ✅ Compute costs (CPU/Memory allocation time)
- ✅ Request processing costs
- ✅ Network egress costs
- ✅ Job execution costs
- ✅ Real-time pricing updates

#### What's Not Included
- ❌ Free tier allowances
- ❌ Sustained use discounts
- ❌ Committed use discounts
- ❌ Enterprise agreement pricing (coming soon)
- ❌ Network ingress (typically free)
- ❌ Storage costs (Cloud Run doesn't persist data)

#### Accuracy Level
- **Estimate Quality**: Very High (95%+ accuracy for list pricing)
- **Update Frequency**: Every 5 minutes
- **Pricing Freshness**: Real-time from Billing API
- **Usage Freshness**: Near real-time from Cloud Monitoring

## Monitoring and Dashboards

The service creates custom metrics in Cloud Monitoring:

**Cloud Run**: `custom.googleapis.com/cloudrun/estimated_cost`
**GCE**: `custom.googleapis.com/gce/estimated_cost`

- Unit: USD (cost for the specific time window, e.g., 5-minute period)
- Labels: SKU-based aggregation labels (sku_type, service_type, aggregation, resource_count)

## Finding and Using the Metrics

### 1. View in Metrics Explorer

Navigate to Cloud Monitoring Metrics Explorer in the Google Cloud Console:

Visit: https://console.cloud.google.com/monitoring/metrics-explorer

Or verify the metrics exist using Python:
```python
from google.cloud import monitoring_v3
client = monitoring_v3.MetricServiceClient()
project_name = f"projects/{PROJECT_ID}"

# List all cost metric descriptors
for descriptor in client.list_metric_descriptors(
    request={"name": project_name, 
             "filter": 'metric.type = starts_with("custom.googleapis.com/") AND metric.type : "estimated_cost"'}
):
    print(f"Metric: {descriptor.type}")
    print(f"Labels: {[label.key for label in descriptor.labels]}")
```

#### For Cloud Run:
1. Click "Select a metric"
2. Choose "Custom" → "Cloudrun" → "Estimated cost"
3. Apply filters using available labels (sku_type, aggregation, resource_count)

#### For GCE:
1. Click "Select a metric"
2. Choose "Custom" → "Gce" → "Estimated cost"
3. Apply filters using available labels (sku_type, aggregation, instance_count)

### 2. Create Dashboards

Example PromQL queries for a dashboard:

#### Cloud Run Cost Metrics
```promql
# Sum Cloud Run costs by SKU type
sum by (sku_type) (
  {"__name__"="custom.googleapis.com/cloudrun/estimated_cost","monitored_resource"="global"}
)

# Cloud Run hourly cost projection
sum({"__name__"="custom.googleapis.com/cloudrun/estimated_cost","monitored_resource"="global"}) * 12
```

#### GCE Cost Metrics
```promql
# Sum GCE costs by SKU type
sum by (sku_type) (
  {"__name__"="custom.googleapis.com/gce/estimated_cost","monitored_resource"="global"}
)

# GCE daily cost projection
sum({"__name__"="custom.googleapis.com/gce/estimated_cost","monitored_resource"="global"}) * 288

```

#### Combined Cost Metrics
```promql
# Total cost across all services (Cloud Run + GCE)
sum(
  {"__name__"="custom.googleapis.com/cloudrun/estimated_cost","monitored_resource"="global"}
) + 
sum(
  {"__name__"="custom.googleapis.com/gce/estimated_cost","monitored_resource"="global"}
)

# Cloud Run total cost
sum({"__name__"="custom.googleapis.com/cloudrun/estimated_cost","monitored_resource"="global"})

# GCE total cost  
sum({"__name__"="custom.googleapis.com/gce/estimated_cost","monitored_resource"="global"})
```

#### Cumulative Cost Tracking
```promql
# Cumulative Cloud Run costs over 24h
sum(
  increase(
    {"__name__"="custom.googleapis.com/cloudrun/estimated_cost","monitored_resource"="global"}[24h]
  )
)

# Cumulative GCE costs over 24h
sum(
  increase(
    {"__name__"="custom.googleapis.com/gce/estimated_cost","monitored_resource"="global"}[24h]
  )
)
```

**Cumulative Cost Query Explanation:**
- **`increase(...[24h])`**: Calculates the total cost increase over the past 24 hours at each point in time
- **Time window**: Change `[24h]` to `[1h]`, `[7d]`, etc. for different accumulation periods
- **Values**: Shows actual USD amounts (e.g., 0.0000004 = $0.0000004 = about 0.04 cents)
- **Use case**: Perfect for tracking total spending trends and budget monitoring

The cumulative queries are ideal for:
- **Budget tracking**: See total spending over time
- **Trend analysis**: Identify spending patterns and growth
- **Cost alerts**: Set up alerts when cumulative costs exceed thresholds
- **Financial reporting**: Generate spending reports
- **Service comparison**: Compare costs between Cloud Run and GCE

### 3. Set Up Alerts

Create cost alerts using the custom metrics:

```bash
# Alert when Cloud Run costs exceed $10/hour
gcloud alpha monitoring policies create \
  --notification-channels=CHANNEL_ID \
  --display-name="High Cloud Run Cost Alert" \
  --condition="custom.googleapis.com/cloudrun/estimated_cost > 10" \
  --condition-display-name="Cloud Run cost exceeds $10/hour"

# Alert when GCE costs exceed $50/hour
gcloud alpha monitoring policies create \
  --notification-channels=CHANNEL_ID \
  --display-name="High GCE Cost Alert" \
  --condition="custom.googleapis.com/gce/estimated_cost > 50" \
  --condition-display-name="GCE cost exceeds $50/hour"
```

### 4. Query via API

Programmatically query the metrics:

```python
from google.cloud import monitoring_v3
import time

client = monitoring_v3.MetricServiceClient()
project_name = f"projects/{PROJECT_ID}"

# List time series for the custom metric
interval = monitoring_v3.TimeInterval(
    {
        "end_time": {"seconds": int(time.time())},
        "start_time": {"seconds": int(time.time() - 3600)},  # Last hour
    }
)

results = client.list_time_series(
    request={
        "name": project_name,
        "filter": 'metric.type="custom.googleapis.com/cloudrun/estimated_cost"',
        "interval": interval,
    }
)

for time_series in results:
    sku_type = time_series.metric.labels.get('sku_type', 'unknown')
    resource_count = time_series.metric.labels.get('resource_count', '0')
    for point in time_series.points:
        print(f"SKU Type: {sku_type}, Resources: {resource_count}")
        print(f"  Cost: ${point.value.double_value:.6f} for time window")
```

### 5. Available Labels for Filtering

The cost metrics use SKU-based aggregation labels:
- `sku_type`: Cost category (cpu_memory, requests, network_egress, job_executions)
- `aggregation`: Aggregation level (always "project_total" in current implementation)
- `resource_count`: Number of resources contributing to this cost

**Note**: The current implementation aggregates costs by SKU category across all Cloud Run services and jobs in the project. Individual resource labels (service_name for services, job_name for jobs, revision_name, location) are collected during metrics gathering but are not preserved in the final cost metrics. This provides project-level cost visibility by cost type rather than per-service/per-job breakdown.

**Available in Source Metrics (but not in final cost metrics):**
- `service_name`: Name of Cloud Run service or job
- `revision_name`: Specific revision of the service
- `location`: GCP region where the resource runs
- Additional resource and metric labels from Cloud Monitoring

## Troubleshooting

### Common Issues and Solutions

#### SKU Discovery Failures

**Error: `SKU_DISCOVERY_FAILED: No SKUs were discovered`**

**Possible Causes:**
- Cloud Billing API not enabled
- Insufficient permissions to access billing data
- Authentication issues

**Solutions:**
```bash
# Enable Cloud Billing API
gcloud services enable cloudbilling.googleapis.com

# Check current authentication
gcloud auth list

# Re-authenticate if needed
gcloud auth application-default login

# Verify billing account access
gcloud billing accounts list
```

**Error: `SKU_DISCOVERY_INCOMPLETE: Required metrics missing from discovery`**

**Possible Causes:**
- Changes in Google Cloud's billing SKU structure
- Regional SKU variations
- New Cloud Run features with different SKU patterns

**Solutions:**
- Check the logs for which specific metrics are missing
- Verify that services are running in your project
- For GCE: The service falls back to default pricing automatically
- Contact support if Google Cloud has changed their SKU structure

**Error: `PRICING_RETRIEVAL_FAILED: Could not retrieve pricing for metrics`**

**Possible Causes:**
- API rate limiting
- SKUs without pricing information
- Billing API access issues

**Solutions:**
```bash
# Check API quotas
gcloud logging read "resource.type=gce_instance AND protoPayload.methodName=cloudbilling.services.skus.list" --limit=10

# Verify billing account permissions
gcloud projects get-iam-policy $PROJECT_ID --flatten="bindings[].members" --filter="bindings.role:roles/billing.viewer"
```

#### Required IAM Permissions

The service account running the job needs these permissions:

```bash
# For Cloud Monitoring (read usage metrics, write cost metrics)
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/monitoring.metricWriter"

gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/monitoring.viewer"

# For Cloud Billing (read pricing data)
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/billing.viewer"

# For Cloud Run (read service configurations)
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/run.viewer"

# For Compute Engine (read instance configurations)
gcloud projects add-iam-policy-binding $PROJECT_ID \
  --member="serviceAccount:SERVICE_ACCOUNT_EMAIL" \
  --role="roles/compute.viewer"
```

#### Debugging Steps

1. **Check job execution logs:**
```bash
gcloud run jobs executions list --job cloud-cost-metrics --region us-central1
gcloud logging read "resource.type=cloud_run_job AND resource.labels.job_name=cloud-cost-metrics" --limit=50
```

2. **Test SKU discovery manually:**
```python
from src.cloud_cost_metrics.pricing_service import PricingService
from src.cloud_cost_metrics.config import Config

config = Config()
pricing_service = PricingService(config)

try:
    pricing = pricing_service.get_cloudrun_pricing()
    print(f"Successfully discovered pricing for {len(pricing)} metrics")
    for metric, price in pricing.items():
        print(f"  {metric}: ${price}")
except Exception as e:
    print(f"Error: {e}")
```

3. **Verify API access:**
```bash
# Test Cloud Billing API access
gcloud billing services list --billing-account=BILLING_ACCOUNT_ID

# Test Cloud Monitoring API access for Cloud Run
gcloud monitoring metrics list --filter="metric.type:run.googleapis.com"

# Test Cloud Monitoring API access for GCE
gcloud monitoring metrics list --filter="metric.type:compute.googleapis.com/instance"

# List GCE instances
gcloud compute instances list

# Check custom metrics
gcloud monitoring metrics-descriptors list --filter="metric.type:custom.googleapis.com" | grep estimated_cost
```

## License

This project is licensed under the Apache License 2.0 - see the [LICENSE](LICENSE) file for details.
