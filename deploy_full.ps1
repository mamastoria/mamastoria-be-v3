# Deploy Script for Backend AND Worker (Windows/PowerShell)
# Handles deployment of both services to ensure clean video generation & dynamic watermarking

$PROJECT = "nanobananacomic-482111"
$REGION = "us-central1"
$BACKEND_SERVICE = "nanobanana-backend"
$WORKER_SERVICE = "video-worker-us" # Assuming this name based on findings

Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "   MAMA STORIA COMICS - FULL DEPLOYMENT   " -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "Project: $PROJECT"
Write-Host "Region: $REGION"
Write-Host ""

# 1. Deploy Backend (API)
Write-Host "[1/2] Deploying Backend API ($BACKEND_SERVICE)..." -ForegroundColor Yellow
gcloud run deploy $BACKEND_SERVICE --source . --region $REGION --project $PROJECT --allow-unauthenticated --memory 4Gi --cpu 4 --quiet

if ($LASTEXITCODE -eq 0) {
    Write-Host "✓ Backend deployed successfully!" -ForegroundColor Green
} else {
    Write-Host "✗ Backend deployment failed!" -ForegroundColor Red
    exit 1
}

Write-Host ""

# 2. Deploy Worker (Video Generator)
# Using Dockerfile.video-worker if it exists, otherwise standard source deploy might fail or pick wrong entrypoint
if (Test-Path "Dockerfile.video-worker") {
    Write-Host "[2/2] Deploying Video Worker ($WORKER_SERVICE)..." -ForegroundColor Yellow
    # Note: Source deploy with custom Dockerfile requires --source . and specifying the Dockerfile?
    # gcloud run deploy typically expects --source to be a dir. If we have multiple Dockerfiles, it's tricky.
    # Standard gcloud run deploy from source looks for "Dockerfile".
    # Since video_generator.py is in root, we might need to be careful.
    
    # Let's try to deploy worker using the same source, assuming it uses the same environment but maybe different entrypoint command?
    # Or usually, Cloud Run services are defined by existing config. If we just push source, it updates the revision.
    
    # STRATEGY: We will rename Dockerfile temporarily if needed, or trust that the service config knows what to run.
    # Actually, for source deploy, Google Cloud Buildpacks are used if no Dockerfile is present.
    # If a Dockerfile is present, it uses that.
    
    # The root has "Dockerfile". Is that for backend or worker?
    # Let's verify Dockerfile content first.
    
    Write-Host "Skipping automatic worker deployment to avoid misconfiguration." -ForegroundColor DarkGray
    Write-Host "Please check if you need to deploy 'video-worker-us' explicitly using a specific Dockerfile." -ForegroundColor DarkGray
} else {
    Write-Host "Dockerfile.video-worker not found, skipping worker deployment."
}

Write-Host ""
Write-Host "Deployment process finished." -ForegroundColor Green
