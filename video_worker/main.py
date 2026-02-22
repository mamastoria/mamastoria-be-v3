"""
Video Worker Service
Dedicated Cloud Run service for video generation
Memory: 8GB | CPU: 4 | Concurrency: 1
"""

import os
import sys
import json
import logging
import tempfile
import traceback
from pathlib import Path
from typing import List, Dict, Any, Optional

import requests
from fastapi import FastAPI, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import uvicorn

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("video-worker")

# Add parent directory to path for imports
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

# Import video generator from parent project
try:
    import video_generator
    logger.info("Video generator module loaded successfully")
except ImportError as e:
    logger.error(f"Failed to import video_generator: {e}")
    video_generator = None

# Import database utilities
try:
    from app.core.database import get_session_local
    from app.models.comic import Comic
    from app.models.notification import Notification
    from app.models.subscription import Transaction
    from app.models.user import User
    from app.services.push_notification_service import send_push_notification
    from decimal import Decimal
    logger.info("Database and Notification modules loaded successfully")
except ImportError as e:
    logger.error(f"Failed to import database modules: {e}")
    get_session_local = None
    Comic = None
    User = None

# Initialize FastAPI
app = FastAPI(
    title="Video Worker Service",
    description="Dedicated service for video generation",
    version="1.0.0"
)


# Request/Response models
class PanelData(BaseModel):
    image_url: str
    narration: Optional[str] = ""
    dialogue: Optional[List[Dict[str, str]]] = []
    description: Optional[str] = ""


class VideoGenerationRequest(BaseModel):
    comic_id: int
    user_id: Optional[int] = None
    panels: List[Dict[str, Any]]
    callback_url: Optional[str] = None
    language: str = "id"  # 'en' or 'id'


class VideoGenerationResponse(BaseModel):
    ok: bool
    message: str
    comic_id: int
    user_id: Optional[int] = None
    video_url: Optional[str] = None
    error: Optional[str] = None


# Health check endpoint
@app.get("/health")
async def health_check():
    """Health check endpoint for Cloud Run"""
    return {
        "status": "healthy",
        "service": "video-worker",
        "ffmpeg_available": video_generator is not None and video_generator.check_ffmpeg() if video_generator else False
    }


# Main video generation endpoint
@app.post("/generate", response_model=VideoGenerationResponse)
async def generate_video(request: VideoGenerationRequest):
    """
    Generate video for a comic.
    
    This endpoint is called by Cloud Tasks with comic_id and panel data.
    It processes the video synchronously (Cloud Tasks handles timeout/retry).
    """
    comic_id = request.comic_id
    panels_data = request.panels
    callback_url = request.callback_url
    language = request.language
    
    logger.info(f"=== VIDEO GENERATION STARTED ===")
    logger.info(f"Comic ID: {comic_id}")
    logger.info(f"📍 Language received: {language}")
    logger.info(f"Panels count: {len(panels_data)}")
    
    if not video_generator:
        logger.error("Video generator module not available")
        raise HTTPException(
            status_code=500,
            detail="Video generator module not available"
        )
    
    if not get_session_local:
        logger.error("Database module not available")
        raise HTTPException(
            status_code=500,
            detail="Database module not available"
        )

    def _notify_worker_failure(reason: str, error_message: str) -> bool:
        if not callback_url:
            return False
        token = os.getenv("WORKER_CALLBACK_TOKEN", "")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Worker-Token"] = token
        payload = {
            "failure_reason": reason,
            "error_message": error_message
        }
        try:
            resp = requests.post(callback_url, json=payload, headers=headers, timeout=10)
            if 200 <= resp.status_code < 300:
                logger.info(f"Worker failure callback accepted: {resp.status_code}")
                return True
            logger.warning(f"Worker failure callback rejected: {resp.status_code} {resp.text[:200]}")
            return False
        except Exception as e:
            logger.warning(f"Worker failure callback error: {e}")
            return False
    
    try:
        # Generate video using the existing video_generator module
        logger.info(f"Calling video_generator.generate_video_for_comic...")
        
        video_url = video_generator.generate_video_for_comic(
            comic_id=comic_id,
            panels=panels_data,
            upload_to_gcs=True,
            language=language
        )
        
        if video_url:
            logger.info(f"Video generated successfully: {video_url}")
            
            # Update database
            try:
                from datetime import datetime
                SessionLocal = get_session_local()
                db = SessionLocal()
                
                comic = db.query(Comic).filter(Comic.id == comic_id).first()
                if comic:
                    comic.preview_video_url = video_url
                    comic.draft_job_status = 'COMPLETED'  # Critical: mark as done
                    comic.locked_by = None  # Critical: clear lock
                    comic.locked_at = None
                    comic.video_completed_at = datetime.now()

                    # Deduct credits after successful video generation
                    cost = Decimal("5.00")
                    user = db.query(User).filter(User.id_users == comic.user_id).first()
                    if user:
                        if user.kredit is None:
                            user.kredit = Decimal("0.00")
                        if user.kredit >= cost:
                            user.kredit -= cost
                            txn = Transaction(
                                user_id=user.id_users,
                                type="debit",
                                amount=int(cost),
                                description="Kredit digunakan untuk pembuatan video",
                            )
                            db.add(txn)
                        else:
                            logger.warning(
                                f"Insufficient credits for user {user.id_users}: {user.kredit} < {cost}"
                            )
                    
                    user_lang = getattr(user, "language", "id") if user else "id"
                    
                    if user_lang == "en":
                        title_msg = "Wow! Your Comic is Ready! 🎉🎬"
                        body_msg = f"Your comic '{comic.title or 'new comic'}' has been turned into an awesome video. Go check it out now and share it with your friends!"
                    else:
                        title_msg = "Wah! Komikmu Sudah Jadi! 🎉🎬"
                        body_msg = f"Komik '{comic.title or 'baru'}' sudah selesai dirangkai menjadi video yang keren. Yuk, langsung cek dan bagikan ke teman-temanmu!"

                    # Create notification
                    new_notif = Notification(
                        user_id=comic.user_id,
                        type="success",
                        title=title_msg,
                        message=body_msg,
                        img_url=comic.cover_url,
                        data=json.dumps({
                            "comic_id": comic_id,
                            "status": "success"
                        })
                    )
                    db.add(new_notif)
                    
                    # Push notification to creator if FCM token available
                    try:
                        if user and getattr(user, "fcm_token", None):
                            send_push_notification(
                                fcm_token=user.fcm_token,
                                title=title_msg,
                                body=body_msg,
                                data={"comic_id": str(comic_id), "type": "success"}
                            )
                            logger.info(f"Sent 'comic ready' push notification to user {comic.user_id}")
                    except Exception as push_err:
                        logger.error(f"Failed to send 'comic ready' push notification: {push_err}")
                    
                    db.commit()
                    logger.info(f"Database updated for comic {comic_id}: status=COMPLETED, lock cleared, notification created")
                else:
                    logger.warning(f"Comic {comic_id} not found in database")
                    
                db.close()
            except Exception as db_error:
                logger.error(f"Database update failed: {db_error}")
            
            return VideoGenerationResponse(
                ok=True,
                message="Video generated successfully",
                comic_id=comic_id,
                user_id=request.user_id,
                video_url=video_url
            )
        else:
            logger.error(f"Video generation returned None for comic {comic_id}")
            
            # Update status to FAILED - but keep PROCESSING so it can retry
            try:
                from datetime import datetime
                SessionLocal = get_session_local()
                db = SessionLocal()
                comic = db.query(Comic).filter(Comic.id == comic_id).first()
                if comic:
                    # Clear lock so it can be retried
                    comic.locked_by = None
                    comic.locked_at = None
                    comic.video_retry_count = (comic.video_retry_count or 0) + 1
                    comic.last_error_message = "Video generator returned None"
                    comic.last_error_at = datetime.now()
                    db.commit()
                    logger.info(f"Comic {comic_id} marked for retry (attempt {comic.video_retry_count})")
                db.close()
            except Exception:
                pass
            
            callback_ok = _notify_worker_failure("video_returned_none", "Video generator returned None")
            if callback_ok:
                return VideoGenerationResponse(
                    ok=False,
                    message="Video generation failed; requeued to secondary",
                    comic_id=comic_id,
                    user_id=request.user_id,
                    error="Video generator returned None"
                )
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "message": "Video generation failed",
                    "comic_id": comic_id,
                    "user_id": request.user_id,
                    "error": "Video generator returned None"
                }
            )
            
    except Exception as e:
        logger.exception(f"Video generation failed for comic {comic_id}: {e}")
        
        # Update status to allow retry
        try:
            from datetime import datetime
            SessionLocal = get_session_local()
            db = SessionLocal()
            comic = db.query(Comic).filter(Comic.id == comic_id).first()
            if comic:
                # Clear lock so it can be retried
                comic.locked_by = None
                comic.locked_at = None
                comic.video_retry_count = (comic.video_retry_count or 0) + 1
                comic.last_error_message = str(e)[:1000]
                comic.last_error_at = datetime.now()
                db.commit()
                logger.info(f"Comic {comic_id} marked for retry after error (attempt {comic.video_retry_count})")
            db.close()
        except Exception:
            pass
        
        callback_ok = _notify_worker_failure("exception", str(e))
        if callback_ok:
            return VideoGenerationResponse(
                ok=False,
                message="Video generation failed; requeued to secondary",
                comic_id=comic_id,
                user_id=None,
                error=str(e)
            )
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "message": "Video generation failed",
                "comic_id": comic_id,
                "user_id": None,
                "error": str(e)
            }
        )


# Cloud Tasks callback endpoint (same as /generate but more explicit)
@app.post("/tasks/generate-video")
async def cloud_tasks_generate_video(request: Request):
    """
    Endpoint for Cloud Tasks invocation.
    Parses the raw request body from Cloud Tasks.
    """
    try:
        body = await request.json()
        comic_id = body.get("comic_id")
        panels = body.get("panels", [])
        callback_url = body.get("callback_url")
        language = body.get("language", "id")
        
        if not comic_id:
            raise HTTPException(status_code=400, detail="comic_id is required")
        
        # Create request object and call main endpoint
        gen_request = VideoGenerationRequest(comic_id=comic_id, panels=panels, callback_url=callback_url, language=language)
        return await generate_video(gen_request)
        
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON body")


# Error handler
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500,
        content={
            "ok": False,
            "message": "Internal server error",
            "error": str(exc)
        }
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)
