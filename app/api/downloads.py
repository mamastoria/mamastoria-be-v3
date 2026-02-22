"""
Downloads API endpoints
Handle file downloads from Google Cloud Storage
"""
from fastapi import APIRouter, HTTPException, Query, Depends, File, UploadFile, Form
from fastapi.responses import StreamingResponse
from app.services.google_storage_service import GoogleStorageService
from app.core.database import get_db
from app.core.dependencies import get_optional_user
from app.models.user import User
from sqlalchemy.orm import Session
from typing import Optional
import logging
from urllib.parse import urlparse
import io
import subprocess
import tempfile
import os
from pathlib import Path

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/download/video")
async def download_video(
    url: str = Form(..., description="Full URL of the video file in Google Cloud Storage"),
    watermark_image: Optional[UploadFile] = File(None, description="Custom watermark image to use"),
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Download video file from Google Cloud Storage
    
    - **url**: Full URL of the video file
    - **watermark_image**: Optional custom watermark image file causing this to be a POST request
    
    Watermark Priority: 
    1. Payload Image (if provided) - uploaded during download
    2. Sponsor Logo (if user selected sponsor in profile)
    3. User's Custom Watermark (if set in profile)
    4. System Default Watermark
    
    Watermark is always added for all users.
    """
    try:
        # Always add watermark for all users
        should_add_watermark = True
            
        # Parse URL to extract bucket and file path
        parsed_url = urlparse(url)
        
        # Validate that it's a Google Storage URL
        if "storage.googleapis.com" not in parsed_url.netloc:
            raise HTTPException(
                status_code=400,
                detail="Invalid URL. Must be a Google Cloud Storage URL (storage.googleapis.com)"
            )
        
        # Extract file path from URL
        # URL format: https://storage.googleapis.com/bucket-name/path/to/file.mp4
        path_parts = parsed_url.path.strip('/').split('/', 1)
        
        if len(path_parts) < 2:
            raise HTTPException(
                status_code=400,
                detail="Invalid URL format. Expected: https://storage.googleapis.com/bucket-name/path/to/file"
            )
        
        # bucket_name = path_parts[0]  # Not needed if using configured bucket
        file_path = path_parts[1]
        
        # Get filename from path
        filename = file_path.split('/')[-1]
        
        # Initialize Google Storage Service
        storage_service = GoogleStorageService()
        
        # Check if file exists
        if not storage_service.file_exists(file_path):
            raise HTTPException(
                status_code=404,
                detail=f"File not found: {file_path}"
            )
        
        # Get file metadata to determine content type
        try:
            metadata = storage_service.get_file_metadata(file_path)
            content_type = metadata.get('content_type', 'video/mp4')
        except Exception as e:
            logger.warning(f"Could not get metadata for {file_path}: {e}")
            content_type = 'video/mp4'
        
        # Download file from Google Storage
        logger.info(f"Downloading file: {file_path}")
        
        try:
            file_content = storage_service.download_file(file_path)
        except Exception as e:
            logger.error(f"Failed to download file from GCS: {e}")
            raise HTTPException(
                status_code=500,
                detail=f"Failed to download file from storage: {str(e)}"
            )
            
        # --- WATERMARK LOGIC ---
        if should_add_watermark:
            # Get watermark options from user
            custom_watermark_url = getattr(current_user, 'custom_watermark_path', None) if current_user else None
            sponsor_watermark_id = getattr(current_user, 'sponsor_watermark_id', None) if current_user else None
            
            watermark_source_path = None
            is_temp_watermark = False
            
            try:
                with tempfile.TemporaryDirectory() as temp_dir:
                    # Determine watermark source with priority:
                    # 1. Payload Image (upload saat download)
                    # 2. Sponsor Logo (dari profile user)
                    # 3. Custom Watermark (dari profile user)
                    # 4. System Default
                    
                    # 1. Payload Image (Highest Priority)
                    if watermark_image:
                        try:
                            logger.info("Using provided payload watermark image")
                            # Save uploaded file
                            # Sanitize filename slightly
                            safe_name = "".join([c for c in watermark_image.filename if c.isalnum() or c in "._-"])
                            temp_wm_path = os.path.join(temp_dir, f"payload_{safe_name}")
                            
                            content = await watermark_image.read()
                            with open(temp_wm_path, "wb") as f:
                                f.write(content)
                            
                            watermark_source_path = temp_wm_path
                            is_temp_watermark = True
                        except Exception as e:
                            logger.error(f"Failed to process payload watermark: {e}")
                    
                    # 2. Sponsor Logo (dari profile user)
                    if not watermark_source_path and sponsor_watermark_id:
                        try:
                            from app.models.sponsor_watermark import SponsorWatermark
                            
                            sponsor = db.query(SponsorWatermark).filter(
                                SponsorWatermark.id_sponsor == sponsor_watermark_id,
                                SponsorWatermark.is_active == True
                            ).first()
                            
                            if sponsor and (sponsor.logo_path or sponsor.logo_url):
                                logger.info(
                                    f"Using sponsor watermark for user {current_user.id_users}: {sponsor.sponsor_name}"
                                )

                                sponsor_content = None

                                # Prefer direct GCS path if available
                                if sponsor.logo_path:
                                    sponsor_content = storage_service.download_file(sponsor.logo_path)
                                elif sponsor.logo_url and "storage.googleapis.com" in sponsor.logo_url:
                                    parsed_sponsor_url = urlparse(sponsor.logo_url)
                                    sponsor_path_parts = parsed_sponsor_url.path.strip('/').split('/', 1)
                                    if len(sponsor_path_parts) >= 2:
                                        sponsor_gcs_path = sponsor_path_parts[1]
                                        sponsor_content = storage_service.download_file(sponsor_gcs_path)
                                else:
                                    logger.warning(
                                        f"Sponsor logo URL is not from GCS and no logo_path found: {sponsor.logo_url}"
                                    )

                                if sponsor_content:
                                    temp_sponsor_path = os.path.join(temp_dir, "sponsor_logo.png")
                                    with open(temp_sponsor_path, "wb") as f:
                                        f.write(sponsor_content)
                                    
                                    watermark_source_path = temp_sponsor_path
                                    is_temp_watermark = True
                            else:
                                logger.warning(f"Sponsor watermark not found or inactive: {sponsor_watermark_id}")
                        except Exception as e:
                            logger.error(f"Failed to download sponsor watermark: {e}. Falling back to next option.")
                    
                    # 3. Custom Watermark (dari profile user)
                    if not watermark_source_path and custom_watermark_url:
                        try:
                            logger.info(f"Using custom watermark for user {current_user.id_users}: {custom_watermark_url}")
                            # Download custom watermark
                            wm_content = None
                            if "storage.googleapis.com" in custom_watermark_url:
                                parsed_wm_url = urlparse(custom_watermark_url)
                                wm_path_parts = parsed_wm_url.path.strip('/').split('/', 1)
                                if len(wm_path_parts) >= 2:
                                    wm_gcs_path = wm_path_parts[1]
                                    wm_content = storage_service.download_file(wm_gcs_path)
                            else:
                                # Support raw GCS path (bucket/path) stored in DB
                                wm_content = storage_service.download_file(custom_watermark_url)
                            
                            if wm_content:
                                temp_wm_path = os.path.join(temp_dir, "custom_watermark_profile.png")
                                with open(temp_wm_path, "wb") as f:
                                    f.write(wm_content)
                                
                                watermark_source_path = temp_wm_path
                                is_temp_watermark = True
                        except Exception as e:
                            logger.error(f"Failed to download custom watermark: {e}. Falling back to default.")
                            
                    # 4. System Default (Fallback)
                    if not watermark_source_path:
                        root_dir = Path(__file__).resolve().parent.parent.parent
                        default_watermark = root_dir / "assets" / "img" / "mamastoria-large.png"
                        if default_watermark.exists():
                            watermark_source_path = str(default_watermark)
                        else:
                            logger.warning(f"Default watermark file not found at {default_watermark}")

                    # Apply watermark if source exists
                    if watermark_source_path:
                        logger.info(f"Applying watermark from: {watermark_source_path}")
                        
                        input_path = os.path.join(temp_dir, "input.mp4")
                        output_path = os.path.join(temp_dir, "output.mp4")
                        
                        # Write input file
                        with open(input_path, "wb") as f:
                            f.write(file_content)
                        
                        # FFmpeg command
                        # Overlay watermark at top-right with 20px padding and scale to 120px width
                        cmd = [
                            "ffmpeg", "-y",
                            "-i", input_path,
                            "-i", watermark_source_path,
                            "-filter_complex", "[1]scale=120:-1[wm];[0][wm]overlay=W-w-20:H-h-20",
                            "-c:v", "libx264",        # H.264 codec
                            "-crf", "23",             # Better quality/size balance for watermarked version
                            "-preset", "ultrafast",   # Fast processing
                            "-c:a", "copy",           # Audio copy
                            output_path
                        ]
                        
                        logger.info(f"Running FFmpeg command: {' '.join(cmd)}")
                        logger.info(f"Input video: {input_path}")
                        logger.info(f"Watermark image: {watermark_source_path}")
                        
                        # Run ffmpeg
                        process = subprocess.run(
                            cmd, 
                            capture_output=True, 
                            timeout=180 
                        )
                        
                        if process.returncode == 0 and os.path.exists(output_path):
                            # Read processed file
                            with open(output_path, "rb") as f:
                                file_content = f.read()
                            logger.info(f"Watermark added successfully to downloaded video. Output size: {len(file_content)} bytes")
                        else:
                            ffmpeg_stdout = process.stdout.decode() if process.stdout else "No stdout"
                            ffmpeg_stderr = process.stderr.decode() if process.stderr else "No stderr"
                            logger.error(f"FFmpeg failed with return code {process.returncode}")
                            logger.error(f"FFmpeg stdout: {ffmpeg_stdout}")
                            logger.error(f"FFmpeg stderr: {ffmpeg_stderr}")
                            # Fallback: use original video without watermark if FFmpeg fails
                            logger.warning("Falling back to original video without watermark due to FFmpeg error")
                    else:
                        logger.warning("No valid watermark source found. Skipping watermark.")
                        
            except Exception as e:
                 logger.error(f"Error in watermark processing block: {e}")
                 # Fallback to original content
        
        # Create a generator to stream the file content in chunks
        def iterfile():
            chunk_size = 8192 * 1024  # 8MB chunks
            offset = 0
            while offset < len(file_content):
                yield file_content[offset:offset + chunk_size]
                offset += chunk_size
        
        # Prepare headers for download
        headers = {
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Content-Type': content_type,
            'Content-Length': str(len(file_content)),
            'Access-Control-Expose-Headers': 'Content-Disposition, Content-Length',
            'Accept-Ranges': 'bytes',
        }
        
        # Return streaming response
        return StreamingResponse(
            iterfile(),
            media_type=content_type,
            headers=headers
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading video: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to download video: {str(e)}"
        )


@router.get("/download/file")
async def download_file(
    url: str = Query(..., description="Full URL of the file in Google Cloud Storage")
):
    """
    Download any file from Google Cloud Storage
    
    - **url**: Full URL of the file (e.g., https://storage.googleapis.com/bucket-name/path/to/file.pdf)
    
    Returns file as streaming response with proper headers for direct download in Flutter
    """
    try:
        # Parse URL to extract bucket and file path
        parsed_url = urlparse(url)
        
        # Validate that it's a Google Storage URL
        if "storage.googleapis.com" not in parsed_url.netloc:
            raise HTTPException(
                status_code=400,
                detail="Invalid URL. Must be a Google Cloud Storage URL (storage.googleapis.com)"
            )
        
        # Extract file path from URL
        # URL format: https://storage.googleapis.com/bucket-name/path/to/file.mp4
        path_parts = parsed_url.path.strip('/').split('/', 1)
        
        if len(path_parts) < 2:
            raise HTTPException(
                status_code=400,
                detail="Invalid URL format. Expected: https://storage.googleapis.com/bucket-name/path/to/file"
            )
        
        file_path = path_parts[1]
        
        # Get filename from path
        filename = file_path.split('/')[-1]
        
        # Initialize Google Storage Service
        storage_service = GoogleStorageService()
        
        # Check if file exists
        if not storage_service.file_exists(file_path):
            raise HTTPException(
                status_code=404,
                detail=f"File not found: {file_path}"
            )
        
        # Get file metadata to determine content type
        try:
            metadata = storage_service.get_file_metadata(file_path)
            content_type = metadata.get('content_type', 'application/octet-stream')
            file_size = metadata.get('size', 0)
        except Exception as e:
            logger.warning(f"Could not get metadata for {file_path}: {e}")
            content_type = 'application/octet-stream'
            file_size = None
        
        # Download file from Google Storage
        logger.info(f"Downloading file: {file_path}")
        
        # Download file content
        try:
            file_content = storage_service.download_file(file_path)
        except Exception as e:
            logger.error(f"Failed to download file from GCS: {e}")
            raise HTTPException(
                status_code=500,
                detail=f"Failed to download file from storage: {str(e)}"
            )
        
        # Create a generator to stream the file content in chunks
        def iterfile():
            chunk_size = 8192 * 1024  # 8MB chunks
            offset = 0
            while offset < len(file_content):
                yield file_content[offset:offset + chunk_size]
                offset += chunk_size
        
        # Prepare headers for download
        headers = {
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Content-Type': content_type,
            'Content-Length': str(len(file_content)),
            'Access-Control-Expose-Headers': 'Content-Disposition, Content-Length',
            'Accept-Ranges': 'bytes',
        }
        
        # Return streaming response
        return StreamingResponse(
            iterfile(),
            media_type=content_type,
            headers=headers
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error downloading file: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to download file: {str(e)}"
        )
