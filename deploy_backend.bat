@echo off
echo ===================================================
echo  MamaStoria Backend Deployment Script
echo ===================================================
echo.
echo Deploying to Cloud Run (us-central1)...

cd /d C:\Mamastoria 1.4\BE-MamaStoriaComics_v3-main

echo.
echo Deploying from source (Cloud Build auto-detect)...
call gcloud run deploy nanobanana-backend --source . --region us-central1 --project nanobananacomic-482111 --allow-unauthenticated --memory 4Gi --cpu 4 --quiet

echo.
echo Waiting 10 seconds for service to stabilize...
timeout /t 10 /nobreak

echo.
echo Patching Database (Adding timing columns)...
curl -X POST "https://nanobanana-backend-1089713441636.us-central1.run.app/api/v1/admin/db-patch-timing" -H "Content-Type: application/json"

echo.
echo ===================================================
echo  Deployment Complete!
echo  Dashboard: http://localhost/Admin-MamaStoria/monitoring.php
echo ===================================================
pause
