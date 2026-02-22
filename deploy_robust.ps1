# Robust Full Deployment Script
$PROJECT = "nanobananacomic-482111"
$REGION = "us-central1"

function Deploy-Service {
    param($Service, $Dockerfile, $Memory = "4Gi", $CPU = 4)
    Write-Host "Deploying $Service using $Dockerfile..." -ForegroundColor Yellow
    
    # 1. Prepare Dockerfile
    if ($Dockerfile -ne "Dockerfile") {
        Move-Item Dockerfile Dockerfile.temp.bak
        Copy-Item $Dockerfile Dockerfile
    }
    
    try {
        gcloud run deploy $Service --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory $Memory --cpu $CPU --quiet
    } finally {
        # 2. Restore Dockerfile
        if ($Dockerfile -ne "Dockerfile") {
            Remove-Item Dockerfile
            Move-Item Dockerfile.temp.bak Dockerfile
        }
    }
}

Write-Host "Starting Robust Deployment..." -ForegroundColor Cyan

# 1. Backend
Deploy-Service -Service "nanobanana-backend-us" -Dockerfile "Dockerfile" -Memory "4Gi"
Deploy-Service -Service "nanobanana-backend-1089713441636" -Dockerfile "Dockerfile" -Memory "4Gi"
Deploy-Service -Service "nanobanana-backend" -Dockerfile "Dockerfile" -Memory "4Gi"

# 2. Worker
Deploy-Service -Service "nanobanana-worker" -Dockerfile "Dockerfile.worker" -Memory "4Gi"

# 3. Video Worker
Deploy-Service -Service "video-worker-us" -Dockerfile "Dockerfile.video-worker" -Memory "8Gi"

Write-Host "All services deployed successfully!" -ForegroundColor Green

# 4. Patch Database
Write-Host "Patching Database Schema..." -ForegroundColor Cyan
$SERVICE_URL = gcloud run services describe nanobanana-backend-us --region $REGION --project $PROJECT --format="value(status.url)"
$PATCH_URL = "$SERVICE_URL/api/v1/admin/db-patch-timing"

Write-Host "Calling Patch URL: $PATCH_URL"
try {
    # Note: Use -SkipHttpErrorCheck or similar if you expect 401/403 but want to know it reached
    $response = Invoke-RestMethod -Uri $PATCH_URL -Method Post -ErrorAction SilentlyContinue
    Write-Host "Patch Response sent."
} catch {
    Write-Host "Patch call failed: $_"
}

Write-Host "Deployment Finished!" -ForegroundColor Green
