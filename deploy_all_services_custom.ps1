# Full Deployment Script for MamaStoria Backend and Workers
$PROJECT = "nanobananacomic-482111"
$REGION = "us-central1"

Write-Host "Starting Full Deployment..."

# 1. Deploy Backend API
Write-Host "[1/3] Deploying Backend API (nanobanana-backend-us)..."
gcloud run deploy nanobanana-backend-us --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory 4Gi --cpu 4 --quiet

# 2. Deploy Image Worker
Write-Host "[2/3] Deploying Image Worker (nanobanana-worker)..."
Move-Item Dockerfile Dockerfile.backend.bak
Move-Item Dockerfile.worker Dockerfile
try {
    gcloud run deploy nanobanana-worker --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory 4Gi --cpu 4 --quiet
} finally {
    Move-Item Dockerfile Dockerfile.worker
    Move-Item Dockerfile.backend.bak Dockerfile
}

# 3. Deploy Video Worker
Write-Host "[3/3] Deploying Video Worker (video-worker-us)..."
Move-Item Dockerfile Dockerfile.backend.bak
Move-Item Dockerfile.video-worker Dockerfile
try {
    gcloud run deploy video-worker-us --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory 8Gi --cpu 4 --quiet
} finally {
    Move-Item Dockerfile Dockerfile.video-worker
    Move-Item Dockerfile.backend.bak Dockerfile
}

Write-Host "All services deployed!"

# 4. Patch Database
Write-Host "Patching Database Schema..."
$SERVICE_URL = gcloud run services describe nanobanana-backend-us --region $REGION --project $PROJECT --format="value(status.url)"
$PATCH_URL = "$SERVICE_URL/api/v1/admin/db-patch-timing"

Write-Host "Calling Patch URL: $PATCH_URL"
try {
    $response = Invoke-RestMethod -Uri $PATCH_URL -Method Post
    Write-Host "Patch Response Success"
} catch {
    Write-Host "Patch call failed: $_"
}

Write-Host "Deployment Finished!"
