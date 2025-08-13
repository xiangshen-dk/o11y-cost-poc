#!/bin/bash

# Cloud Scheduler setup script for Cloud Run Job
# This script creates a Cloud Scheduler job that triggers the cost metrics calculation

set -e

# Configuration
PROJECT_ID=${1:-$(gcloud config get-value project)}
REGION=${2:-us-central1}
JOB_NAME="cloud-cost-metrics"
SCHEDULE="*/5 * * * *"  # Every 5 minutes
TIMEZONE="UTC"

echo "Setting up Cloud Scheduler for project: $PROJECT_ID in region: $REGION"

# Enable required APIs
echo "Enabling required APIs..."
gcloud services enable cloudscheduler.googleapis.com --project=$PROJECT_ID
gcloud services enable run.googleapis.com --project=$PROJECT_ID

# Get the service account for Cloud Scheduler
SERVICE_ACCOUNT=$(gcloud iam service-accounts list \
    --filter="displayName:Cloud Scheduler Service Account" \
    --format="value(email)" \
    --project=$PROJECT_ID)

if [ -z "$SERVICE_ACCOUNT" ]; then
    echo "Creating service account for Cloud Scheduler..."
    SERVICE_ACCOUNT="cloud-scheduler-sa@${PROJECT_ID}.iam.gserviceaccount.com"
    gcloud iam service-accounts create cloud-scheduler-sa \
        --display-name="Cloud Scheduler Service Account" \
        --project=$PROJECT_ID
fi

echo "Using service account: $SERVICE_ACCOUNT"

# Grant necessary permissions to the service account
echo "Granting permissions to service account..."
gcloud projects add-iam-policy-binding $PROJECT_ID \
    --member="serviceAccount:${SERVICE_ACCOUNT}" \
    --role="roles/run.invoker" \
    --condition=None

gcloud projects add-iam-policy-binding $PROJECT_ID \
    --member="serviceAccount:${SERVICE_ACCOUNT}" \
    --role="roles/run.developer" \
    --condition=None

# Create Cloud Scheduler job
echo "Creating Cloud Scheduler job..."
gcloud scheduler jobs create http "${JOB_NAME}-scheduler" \
    --location=$REGION \
    --schedule="$SCHEDULE" \
    --time-zone="$TIMEZONE" \
    --http-method=POST \
    --uri="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/${JOB_NAME}:run" \
    --oauth-service-account-email="${SERVICE_ACCOUNT}" \
    --description="Triggers Cloud Run Job to calculate and publish Cloud Run cost metrics" \
    --attempt-deadline="10m" \
    --project=$PROJECT_ID

echo ""
echo "✅ Cloud Scheduler setup complete!"
echo ""
echo "The scheduler will trigger the Cloud Run Job every 5 minutes."
echo "To trigger the job manually, run:"
echo "  gcloud run jobs execute $JOB_NAME --region=$REGION"
echo ""
echo "To view the scheduler job, run:"
echo "  gcloud scheduler jobs describe ${JOB_NAME}-scheduler --location=$REGION"
echo ""
echo "To view job executions, run:"
echo "  gcloud run jobs executions list --job=$JOB_NAME --region=$REGION"
