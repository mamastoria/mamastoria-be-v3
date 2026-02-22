$project = "nanobananacomic-482111"
$region = "us-central1"
Write-Host "Getting access token..."
$token = gcloud auth print-access-token
if (!$token) { Write-Error "No token. Run 'gcloud auth login' first."; exit }

Write-Host "Fetching publisher models from API..."
$url = "https://$region-aiplatform.googleapis.com/v1/projects/$project/locations/$region/publishers/google/models"
try {
    $res = Invoke-RestMethod -Uri $url -Headers @{Authorization="Bearer $token"}
    $models = $res.models | Where-Object { $_.name -like "*image*" }
    
    if ($models) {
        Write-Host "✅ DITEMUKAN MODEL IMAGE BERIKUT:" -ForegroundColor Green
        $models | ForEach-Object { 
            $id = $_.name.Split("/")[-1]
            Write-Host " - $id" 
        }
    } else {
        Write-Host "❌ TIDAK ADA MODEL IMAGE YANG DITEMUKAN." -ForegroundColor Yellow
    }
} catch {
    Write-Host "Error accessing API: $_" -ForegroundColor Red
    Write-Host "Response: $($_.Exception.Response)"
}
