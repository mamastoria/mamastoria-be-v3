import sys
import os
import requests
from pathlib import Path
import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest

# Add root directory to python path
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT_DIR))

# Mock environment loading to get PROJECT_ID
from app.core.config import settings

PROJECT_ID = settings.GOOGLE_PROJECT_ID
LOCATION = "us-central1" # The region we are trying to use

def get_access_token():
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid:
        creds.refresh(GoogleAuthRequest())
    return creds.token

def list_image_models():
    print(f"Checking available models for Project: {PROJECT_ID} in Location: {LOCATION}...")
    
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    base_url = f"https://{LOCATION}-aiplatform.googleapis.com/v1"
    # Correct endpoint for model listing
    url = f"{base_url}/projects/{PROJECT_ID}/locations/{LOCATION}/publishers/google/models"
    
    try:
        response = requests.get(url, headers=headers)
        
        if response.status_code != 200:
            print(f"Error fetching models: {response.status_code}")
            # print(response.text) # Reduce noise
            if response.status_code == 404:
                print("Endpoint not found. This might be a regional issue or API disabling.")
            elif response.status_code == 403:
                print("Permission denied. Check API enablement.")
            return

        data = response.json()
        models = data.get("models", [])
        
        print(f"\nFound {len(models)} models total. Filtering for Image models...\n")
        
        found_any = False
        for model in models:
            model_id = model.get("name", "").split("/")[-1]
            title = model.get("versionDescription", model_id)
            
            # Filter for image related models
            if "image" in model_id.lower() or "imagen" in model_id.lower():
                found_any = True
                print(f"✅ AVAILABLE: {model_id}")
                # print(f"   Name: {title}")
                # print(f"   Resource: {model.get('name')}")
                print("-" * 40)

        if not found_any:
            print("❌ No 'image' or 'imagen' models found in this region.")
            print("Possibilities:")
            print("1. Your project is not whitelisted for Imagen.")
            print("2. You need to enable the API in Google Cloud Console.")
            print("3. Try a different region (us-central1 is standard).")
            
    except Exception as e:
        print(f"Exception: {e}")

if __name__ == "__main__":
    list_image_models()
