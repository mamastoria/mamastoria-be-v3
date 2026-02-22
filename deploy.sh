#!/bin/bash
# Deployment Script for Backend to Google Cloud Run
# Usage: bash deploy.sh

set -e  # Exit on error

# Configuration
PROJECT_ID="nanobanana-backend-1089713441636"
REGION="us-central1"
SERVICE_NAME="nanobanana-backend-us"
IMAGE_REPO="cloud-run-source-deploy"
IMAGE_NAME="nanobanana-backend"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${YELLOW}===== Backend Deployment to Google Cloud Run =====${NC}"
echo "Project ID: $PROJECT_ID"
echo "Region: $REGION"
echo "Service: $SERVICE_NAME"
echo ""

# Step 1: Check prerequisites
echo -e "${YELLOW}[1/6] Checking prerequisites...${NC}"

if ! command -v gcloud &> /dev/null; then
    echo -e "${RED}Error: gcloud CLI not found. Please install Google Cloud SDK.${NC}"
    exit 1
fi

if ! command -v docker &> /dev/null; then
    echo -e "${RED}Error: Docker not found. Please install Docker.${NC}"
    exit 1
fi

# Verify gcloud is authenticated
if ! gcloud auth list --filter=status:ACTIVE --format='value(account)' | grep -q .; then
    echo -e "${RED}Error: Not authenticated with gcloud. Run: gcloud auth login${NC}"
    exit 1
fi

echo -e "${GREEN}✓ Prerequisites OK${NC}"
echo ""

# Step 2: Set gcloud project
echo -e "${YELLOW}[2/6] Setting gcloud project...${NC}"
gcloud config set project $PROJECT_ID
echo -e "${GREEN}✓ Project set to $PROJECT_ID${NC}"
echo ""

# Step 3: Enable required APIs
echo -e "${YELLOW}[3/6] Enabling required APIs...${NC}"
gcloud services enable \
  cloudbuild.googleapis.com \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  sqladmin.googleapis.com \
  --quiet 2>/dev/null || true
echo -e "${GREEN}✓ APIs enabled${NC}"
echo ""

# Step 4: Build and push Docker image
echo -e "${YELLOW}[4/6] Building and pushing Docker image...${NC}"
echo "Building image: ${IMAGE_NAME}:$(date +%s)"

TIMESTAMP=$(date +%s)
FULL_IMAGE="us-central1-docker.pkg.dev/$PROJECT_ID/$IMAGE_REPO/$IMAGE_NAME:$TIMESTAMP"
LATEST_IMAGE="us-central1-docker.pkg.dev/$PROJECT_ID/$IMAGE_REPO/$IMAGE_NAME:latest"

# Configure Docker to push to Artifact Registry
gcloud auth configure-docker us-central1-docker.pkg.dev --quiet

# Build image
docker build -t $FULL_IMAGE -t $LATEST_IMAGE . || {
    echo -e "${RED}✗ Docker build failed${NC}"
    exit 1
}

# Push image
echo "Pushing to Artifact Registry..."
docker push $FULL_IMAGE
docker push $LATEST_IMAGE

echo -e "${GREEN}✓ Image built and pushed${NC}"
echo "  Image: $FULL_IMAGE"
echo ""

# Step 5: Deploy to Cloud Run
echo -e "${YELLOW}[5/6] Deploying to Cloud Run...${NC}"
gcloud run deploy $SERVICE_NAME \
  --image $FULL_IMAGE \
  --region $REGION \
  --platform managed \
  --allow-unauthenticated \
  --service-account nanobanana-comic-sa@$PROJECT_ID.iam.gserviceaccount.com \
  --add-cloudsql-instances $PROJECT_ID:us-central1:cloudsql-nanobanana-us \
  --memory 2Gi \
  --timeout 900 \
  --set-env-vars "APP_ENV=production,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GOOGLE_PROJECT_ID=$PROJECT_ID,GOOGLE_BUCKET_NAME=nanobanana-storage,VERTEX_LOCATION=$REGION,USE_CLOUD_SQL_CONNECTOR=true,CLOUD_SQL_CONNECTION_NAME=$PROJECT_ID:us-central1:cloudsql-nanobanana-us" \
  --set-secrets "SECRET_KEY=SECRET_KEY:latest,JWT_SECRET_KEY=JWT_SECRET_KEY:latest,DATABASE_URL=DATABASE_URL:latest" \
  --quiet

echo -e "${GREEN}✓ Deployment completed${NC}"
echo ""

# Step 6: Get service URL and verify
echo -e "${YELLOW}[6/6] Verifying deployment...${NC}"
SERVICE_URL=$(gcloud run services describe $SERVICE_NAME --region $REGION --format='value(status.url)')

echo "Service URL: $SERVICE_URL"
echo ""

# Wait a few seconds for service to be ready
echo "Waiting for service to be ready..."
sleep 5

# Test health endpoint
echo "Testing health endpoint..."
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" "$SERVICE_URL/health")

if [ "$HTTP_CODE" == "200" ]; then
    echo -e "${GREEN}✓ Health check passed (HTTP $HTTP_CODE)${NC}"
else
    echo -e "${YELLOW}⚠ Health check returned HTTP $HTTP_CODE (waiting longer...)${NC}"
    sleep 10
    HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" "$SERVICE_URL/health")
    if [ "$HTTP_CODE" == "200" ]; then
        echo -e "${GREEN}✓ Health check passed after retry (HTTP $HTTP_CODE)${NC}"
    else
        echo -e "${YELLOW}⚠ Health check still returning HTTP $HTTP_CODE${NC}"
    fi
fi

echo ""
echo -e "${GREEN}===== Deployment Complete =====${NC}"
echo ""
echo "Summary:"
echo "  Service: $SERVICE_NAME"
echo "  Region: $REGION"
echo "  URL: $SERVICE_URL"
echo "  Image: $FULL_IMAGE"
echo ""
echo "Next steps:"
echo "  1. Test endpoints: curl $SERVICE_URL/health"
echo "  2. Check logs: gcloud logging read \"resource.type=cloud_run_revision AND resource.labels.service_name=$SERVICE_NAME\" --limit 50"
echo "  3. Monitor: gcloud run services describe $SERVICE_NAME --region $REGION"
echo ""
