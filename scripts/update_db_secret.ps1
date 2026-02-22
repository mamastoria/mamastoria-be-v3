
$envFile = ".env"
if (Test-Path $envFile) {
    $lines = Get-Content $envFile
    $dbUrlLine = $lines | Where-Object { $_ -match "^DATABASE_URL=" }
    if ($dbUrlLine) {
        $dbUrl = $dbUrlLine -replace "^DATABASE_URL=", ""
        Write-Host "Found DATABASE_URL in .env: $dbUrl"
        
        # Determine Project ID
        $projLine = $lines | Where-Object { $_ -match "^GOOGLE_PROJECT_ID=" }
        $projectId = "nanobananacomic-482111"
        if ($projLine) {
            $projectId = $projLine -replace "^GOOGLE_PROJECT_ID=", ""
        }
        
        Write-Host "Updating secret DATABASE_URL in project $projectId..."
        
        # Initial check if secret exists
        $secretExists = gcloud secrets describe DATABASE_URL --project=$projectId 2>&1
        if ($secretExists -match "NOT_FOUND") {
            Write-Host "Secret DATABASE_URL not found. Creating..."
            gcloud secrets create DATABASE_URL --replication-policy="automatic" --project=$projectId
        }
        
        # Provide the new value
        # Provide the new value securely without newline
        $tempFile = [System.IO.Path]::GetTempFileName()
        [System.IO.File]::WriteAllText($tempFile, $dbUrl)
        gcloud secrets versions add DATABASE_URL --data-file=$tempFile --project=$projectId
        Remove-Item $tempFile
        
        Write-Host "Secret updated successfully."
    } else {
        Write-Host "DATABASE_URL not found in .env"
    }
} else {
    Write-Host ".env file not found"
}
