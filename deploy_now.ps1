# Deploy Backend to Cloud Run
Write-Host "Starting deployment..." -ForegroundColor Cyan

# Set variables
$PROJECT = "nanobananacomic-482111"
$REGION = "us-central1"
$SERVICE = "nanobanana-backend"

Write-Host "Project: $PROJECT"
Write-Host "Region: $REGION"
Write-Host "Service: $SERVICE"
Write-Host ""

# Deploy from source
Write-Host "Deploying from source..." -ForegroundColor Yellow
gcloud run deploy $SERVICE --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory 4Gi --cpu 4 --quiet

Write-Host ""
Write-Host "Deployment complete!" -ForegroundColor Green

# Get service URL
Write-Host "Getting service URL..."
$SERVICE_URL = gcloud run services describe $SERVICE --region $REGION --project $PROJECT --format="value(status.url)"

Write-Host "Service URL: $SERVICE_URL"

# Patch Database
Write-Host "Patching Database (Schema & Timing)..."
$PATCH_URL = "$SERVICE_URL/api/v1/admin/db-patch-timing"
Invoke-RestMethod -Uri $PATCH_URL -Method Post -ErrorAction SilentlyContinue

Write-Host "Deployment Complete!" -ForegroundColor Green
