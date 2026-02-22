"""
Admin API endpoints for Cloud Logging integration and performance monitoring.
"""

from fastapi import APIRouter, Query, HTTPException, Depends, Body, Request, UploadFile, File
from typing import Optional, List
from decimal import Decimal
from datetime import datetime, timedelta
import logging
import re
import os
import mimetypes

from sqlalchemy import inspect, text, func
from sqlalchemy.orm import Session, joinedload

from app.core.dependencies import get_current_admin
from app.core.database import get_db
from app.models.user import User
from app.models.comic import Comic
from app.models.subscription import PaymentTransaction
from app.models.sponsor_watermark import SponsorWatermark
from app.models.referral import Referral
from app.services.google_storage_service import GoogleStorageService
from app.utils.timezone import (
    get_jakarta_now, 
    get_hours_since_jakarta_midnight,
    JAKARTA_TZ
)

logger = logging.getLogger("admin_api")

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["Admin"],
    dependencies=[Depends(get_current_admin)]
)

# Worker callback router (no admin auth; protect with token if configured)
worker_router = APIRouter(
    prefix="/api/v1/worker",
    tags=["Worker"]
)

# Temporary router for initial setup (NO AUTH)
setup_router = APIRouter(
    prefix="/api/v1/setup",
    tags=["Setup"]
)


# Lazy loading for Google Cloud Logging
CLOUD_LOGGING_AVAILABLE = None # Will be determined at runtime


def _get_logging_client():
    from google.cloud import logging as cloud_logging
    from google.cloud.logging_v2 import DESCENDING
    return cloud_logging.Client(), DESCENDING


def _get_storage_client():
    from google.cloud import storage
    return storage.Client()


def parse_log_for_performance(entries: list) -> dict:
    """
    Analyze log entries to extract performance metrics.
    
    Looks for patterns like:
    - "JOB {job_id}: Starting PARALLEL rendering"
    - "JOB {job_id}: Parallel render DONE in {X}s"
    - "Smart Crop Success: Job {job_id}"
    - "Video generated successfully"
    """
    
    jobs = {}  # job_id -> {start_time, end_time, steps}
    
    for entry in entries:
        timestamp = entry.get("timestamp")
        message = entry.get("message", "")
        
        # Extract job/comic ID from various log patterns
        job_match = re.search(r'(?:JOB|Job|comic[_\s]?(?:id)?[:\s]*)(\d+)', message, re.IGNORECASE)
        comic_match = re.search(r'comic[_\s]?(\d+)', message, re.IGNORECASE)
        
        job_id = None
        if job_match:
            job_id = job_match.group(1)
        elif comic_match:
            job_id = comic_match.group(1)
        
        if not job_id:
            continue
            
        if job_id not in jobs:
            jobs[job_id] = {
                "job_id": job_id,
                "start_time": None,
                "end_time": None,
                "steps": [],
                "duration_seconds": None,
                "status": "unknown"
            }
        
        job = jobs[job_id]
        
        # Detect start of rendering
        if "Starting" in message and "render" in message.lower():
            job["start_time"] = timestamp
            job["steps"].append({"time": timestamp, "step": "render_start", "message": message})
        
        # Detect render completion
        if "render DONE" in message or "render done" in message.lower():
            job["end_time"] = timestamp
            job["status"] = "completed"
            
            # Extract duration from message if available
            duration_match = re.search(r'in\s+([\d.]+)s', message)
            if duration_match:
                job["duration_seconds"] = float(duration_match.group(1))
            
            job["steps"].append({"time": timestamp, "step": "render_complete", "message": message})
        
        # Detect Smart Crop
        if "Smart Crop" in message:
            job["steps"].append({"time": timestamp, "step": "smart_crop", "message": message})
        
        # Detect Video generation
        if "Video" in message and ("generated" in message or "uploaded" in message):
            job["steps"].append({"time": timestamp, "step": "video", "message": message})
            if "saved" in message.lower() or "uploaded" in message.lower():
                job["status"] = "completed"
        
        # Detect failures
        if "failed" in message.lower() or "error" in message.lower():
            job["status"] = "failed"
            job["steps"].append({"time": timestamp, "step": "error", "message": message})
    
    # Calculate durations for jobs without explicit duration
    for job_id, job in jobs.items():
        if job["start_time"] and job["end_time"] and not job["duration_seconds"]:
            try:
                start = datetime.fromisoformat(job["start_time"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(job["end_time"].replace("Z", "+00:00"))
                job["duration_seconds"] = (end - start).total_seconds()
            except:
                pass
    
    return jobs


def _calc_duration_seconds(start: datetime, end: datetime) -> Optional[float]:
    """Return duration in seconds if both datetimes exist."""
    if start and end:
        return (end - start).total_seconds()
    return None


@router.get("/comics/list-all")
async def list_all_comics(
    limit: int = Query(100, ge=1, le=500, description="Max comics to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_admin)
):
    """
    Admin endpoint: List all comics with video information
    
    Returns all comics (published and unpublished) with video data.
    """
    from app.models.comic import Comic
    
    # Fetch total count
    total = db.query(Comic).count()
    
    # Fetch comics with pagination
    comics = db.query(Comic).order_by(Comic.created_at.desc()).limit(limit).offset(offset).all()
    
    # Format response
    data = []
    for comic in comics:
        videos = comic.videos or {}
        video_languages = list(videos.keys()) if videos else []
        
        data.append({
            "id": comic.id_comics,
            "title": comic.title or "(No Title)",
            "language": comic.language or "unknown",
            "videos": videos,
            "video_languages": video_languages,
            "video_count": len(video_languages),
            "has_video": len(video_languages) > 0,
            "status": "published" if comic.status else "draft",
            "is_published": comic.status or False,
            "created_at": comic.created_at.isoformat() if comic.created_at else None,
            "updated_at": comic.updated_at.isoformat() if comic.updated_at else None,
        })
    
    return {
        "ok": True,
        "data": {
            "total": total,
            "comics": data,
            "limit": limit,
            "offset": offset
        }
    }


@router.get("/comics/generation-stats")
async def get_generation_stats(
    hours: int = Query(168, ge=1, le=720, description="Lookback window in hours"),
    limit: int = Query(100, ge=1, le=500, description="Max comics to return"),
    db: Session = Depends(get_db)
):
    """
    Detailed generation telemetry per comic for transparency of script → image → video stages.

    Returns per-comic stage status, durations, panel/image counts, retry counters, and errors,
    plus a summary rollup. This makes it easier to see where generation is stuck.
    """
    from app.models.comic import Comic
    from app.models.comic_panel import ComicPanel
    from app.models.user import User

    cutoff = datetime.utcnow() - timedelta(hours=hours)

    comics = (
        db.query(Comic)
        .options(joinedload(Comic.panels), joinedload(Comic.user))
        .filter(Comic.created_at >= cutoff)
        .order_by(Comic.id.desc())
        .limit(limit)
        .all()
    )

    items = []
    summary = {
        "completed": 0,
        "failed": 0,
        "in_progress": 0,
        "script_pending": 0,
        "image_pending": 0,
        "clipping_pending": 0,
        "video_pending": 0,
        "avg_durations": {
            "script_seconds": None,
            "clipping_seconds": None,
            "image_seconds": None,
            "video_seconds": None,
            "total_seconds": None,
        },
    }

    dur_script, dur_clip, dur_image, dur_video, dur_total = [], [], [], [], []

    for comic in comics:
        panels = comic.panels or []
        panel_count = len(panels)
        panels_with_images = sum(1 for p in panels if p.image_url)

        # Stage statuses
        script_status = "done" if comic.script_completed_at else ("in_progress" if comic.script_started_at else "pending")
        image_status = "unknown"
        if panels_with_images and panels_with_images == panel_count:
            image_status = "done"
        elif panels_with_images:
            image_status = "partial"
        elif comic.draft_job_status in ("SCRIPT_READY", "RENDERING"):
            image_status = "pending" if comic.draft_job_status == "SCRIPT_READY" else "in_progress"
        else:
            image_status = "pending"

        clipping_status = "done" if comic.clipping_completed_at else ("in_progress" if comic.clipping_started_at else "pending")

        video_present = bool(comic.preview_video_url)
        if video_present:
            video_status = "done"
        elif comic.draft_job_status == "PROCESSING":
            # Only mark as in_progress if panels are complete AND no video yet
            if panels_with_images == panel_count and panel_count > 0:
                video_status = "in_progress"
            else:
                # Panels not ready yet, video can't be in progress
                video_status = "pending"
        else:
            video_status = "pending"

        # Overall status buckets for summary
        if comic.draft_job_status == "COMPLETED" or (image_status == "done" and video_status == "done"):
            summary["completed"] += 1
        elif comic.draft_job_status == "FAILED":
            summary["failed"] += 1
        elif comic.draft_job_status in ("RENDERING", "PROCESSING"):
            summary["in_progress"] += 1
        else:
            # classify by pending stage
            if script_status != "done":
                summary["script_pending"] += 1
            elif image_status != "done":
                summary["image_pending"] += 1
            elif clipping_status != "done":
                summary["clipping_pending"] += 1
            elif video_status != "done":
                summary["video_pending"] += 1

        # Durations
        script_secs = _calc_duration_seconds(comic.script_started_at, comic.script_completed_at)
        clip_secs = _calc_duration_seconds(comic.clipping_started_at, comic.clipping_completed_at)
        image_secs = _calc_duration_seconds(comic.render_started_at, comic.render_completed_at)
        video_secs = _calc_duration_seconds(comic.video_started_at, comic.video_completed_at)
        total_secs = None
        if comic.created_at and comic.video_completed_at:
            total_secs = _calc_duration_seconds(comic.created_at, comic.video_completed_at)
        elif comic.created_at and comic.render_completed_at and not video_present:
            total_secs = _calc_duration_seconds(comic.created_at, comic.render_completed_at)

        if script_secs: dur_script.append(script_secs)
        if clip_secs: dur_clip.append(clip_secs)
        if image_secs: dur_image.append(image_secs)
        if video_secs: dur_video.append(video_secs)
        if total_secs: dur_total.append(total_secs)

        # Display status for UI (more precise than draft_job_status)
        display_status = comic.draft_job_status or "PENDING"
        if comic.last_error_message and display_status == "FAILED":
            if image_status == "done" and video_status != "done":
                display_status = "VIDEO_QUEUE_FAILED"
            elif script_status != "done":
                display_status = "SCRIPT_FAILED"
            elif image_status != "done":
                display_status = "IMAGE_FAILED"
        elif display_status == "FAILED" and image_status == "done" and video_status != "done":
            display_status = "VIDEO_PENDING"
        elif display_status in ("RENDERING", "SCRIPT_READY", "GENERATING_SCRIPT", "PROCESSING"):
            display_status = display_status
        elif image_status == "done" and video_status != "done":
            display_status = "VIDEO_PENDING"
        elif image_status != "done" and script_status == "done":
            display_status = "IMAGE_PENDING"
        elif script_status != "done":
            display_status = "SCRIPT_PENDING"

        items.append({
            "comic_id": comic.id,
            "title": comic.title,
            "created_at": comic.created_at,
            "user": {
                "id": comic.user.id_users if comic.user else None,
                "name": getattr(comic.user, "fullName", None) or getattr(comic.user, "username", None),
                "email": getattr(comic.user, "email", None),
            },
            "status": comic.draft_job_status,
            "display_status": display_status,
            "draft_job_id": comic.draft_job_id,
            "stage": {
                "script": {
                    "status": script_status,
                    "started_at": comic.script_started_at,
                    "completed_at": comic.script_completed_at,
                    "duration_seconds": script_secs,
                    "retry_count": comic.script_retry_count,
                },
                "clipping": {
                    "status": clipping_status,
                    "started_at": comic.clipping_started_at,
                    "completed_at": comic.clipping_completed_at,
                    "duration_seconds": clip_secs,
                    "retry_count": getattr(comic, "clipping_retry_count", 0),
                },
                "image": {
                    "status": image_status,
                    "started_at": comic.render_started_at,
                    "completed_at": comic.render_completed_at,
                    "panels_with_images": panels_with_images,
                    "panels_total": panel_count,
                    "duration_seconds": image_secs,
                    "retry_count": comic.image_retry_count,
                },
                "video": {
                    "status": video_status,
                    "started_at": comic.video_started_at,
                    "completed_at": comic.video_completed_at,
                    "has_video": video_present,
                    "duration_seconds": video_secs,
                    "retry_count": comic.video_retry_count,
                },
            },
            "assets": {
                "cover_url": comic.cover_url,
                "preview_video_url": comic.preview_video_url,
            },
            "timing": {
                "total_duration_seconds": total_secs,
            },
            "script_seconds": script_secs,
            "clipping_seconds": clip_secs,
            "render_seconds": image_secs,
            "video_seconds": video_secs,
            "total_seconds": total_secs,
            "locks": {
                "locked_by": comic.locked_by,
                "locked_at": comic.locked_at,
            },
            "error": {
                "last_message": comic.last_error_message,
                "last_at": comic.last_error_at,
            }
        })

    def _avg(values: list) -> Optional[float]:
        return round(sum(values) / len(values), 2) if values else None

    summary["avg_durations"]["script_seconds"] = _avg(dur_script)
    summary["avg_durations"]["clipping_seconds"] = _avg(dur_clip)
    summary["avg_durations"]["image_seconds"] = _avg(dur_image)
    summary["avg_durations"]["video_seconds"] = _avg(dur_video)
    summary["avg_durations"]["total_seconds"] = _avg(dur_total)

    return {
        "ok": True,
        "summary": summary,
        "count": len(items),
        "comics": items,
    }


@router.get("/comics/stuck")
async def get_stuck_comics(db: Session = Depends(get_db)):
    """
    Detect comics that are likely stuck based on lock age and status.
    Returns a list with minimal fields for dashboard monitoring.
    """
    from app.models.comic import Comic
    from datetime import datetime, timedelta, timezone
    try:
        from app.services.job_processor import JOB_CONFIG
    except Exception:
        JOB_CONFIG = {
            "script": {"lock_timeout_minutes": 10},
            "image": {"lock_timeout_minutes": 20},
            "video": {"lock_timeout_minutes": 30},
        }

    now = datetime.now(timezone.utc)
    script_timeout = JOB_CONFIG["script"]["lock_timeout_minutes"]
    image_timeout = JOB_CONFIG["image"]["lock_timeout_minutes"]
    video_timeout = JOB_CONFIG["video"]["lock_timeout_minutes"]

    stuck = []

    def _add(statuses, timeout_minutes, stage):
        cutoff = now - timedelta(minutes=timeout_minutes)
        rows = (
            db.query(Comic)
            .filter(
                Comic.draft_job_status.in_(statuses),
                Comic.locked_by.isnot(None),
                Comic.locked_at.isnot(None),
                Comic.locked_at < cutoff,
            )
            .order_by(Comic.locked_at.asc())
            .all()
        )
        for c in rows:
            minutes_locked = int((now - c.locked_at).total_seconds() // 60) if c.locked_at else None
            stuck.append({
                "comic_id": c.id,
                "title": c.title,
                "status": c.draft_job_status,
                "stage": stage,
                "locked_by": c.locked_by,
                "locked_at": c.locked_at,
                "minutes_locked": minutes_locked,
            })

    _add(["GENERATING_SCRIPT", "SCRIPT_FAILED"], script_timeout, "script")
    _add(["RENDERING"], image_timeout, "image")
    _add(["PROCESSING"], video_timeout, "video")

    return {
        "ok": True,
        "count": len(stuck),
        "comics": stuck,
        "generated_at": now,
    }


@router.post("/requeue-stuck-videos")
async def requeue_stuck_videos(
    timeout_minutes: int = Query(10, ge=5, le=60, description="Consider stuck after N minutes"),
    db: Session = Depends(get_db)
):
    """
    Re-queue stuck video generation jobs to Cloud Tasks.
    
    Scans comics with:
    - draft_job_status='PROCESSING' (video generation)
    - locked_at > timeout_minutes ago
    - No preview_video_url yet
    
    For each stuck comic, creates a new Cloud Tasks job to retry video generation.
    
    Returns list of comic IDs that were re-queued.
    """
    from datetime import datetime, timedelta, timezone
    from app.models.comic_panel import ComicPanel
    from app.services.video_queue import queue_video_generation_with_failover
    
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=timeout_minutes)
    
    # Find stuck video jobs
    stuck_comics = (
        db.query(Comic)
        .filter(
            Comic.draft_job_status == "PROCESSING",
            Comic.locked_at < cutoff,
            Comic.preview_video_url.is_(None)  # No video URL yet
        )
        .all()
    )
    
    if not stuck_comics:
        return {
            "ok": True,
            "message": "No stuck videos found",
            "requeued": [],
            "count": 0
        }
    
    requeued = []
    failed = []
    
    for comic in stuck_comics:
        try:
            # Get panels for this comic
            panels = (
                db.query(ComicPanel)
                .filter(
                    ComicPanel.comic_id == comic.id,
                    ComicPanel.image_url.isnot(None)
                )
                .order_by(ComicPanel.page_number, ComicPanel.panel_number)
                .all()
            )
            
            if not panels:
                logger.warning(f"Comic {comic.id} has no panels with images, skipping")
                failed.append({
                    "comic_id": comic.id,
                    "reason": "no_panels_with_images"
                })
                continue
            
            # Prepare panel data
            panel_data = []
            for p in panels:
                panel_data.append({
                    "image_url": p.image_url,
                    "narration": p.narration or p.page_narration or "",
                    "dialogue": p.dialogues or [],
                    "description": p.description or p.page_description or ""
                })
            
            # Extract language from comic (fallback to 'id' for old comics)
            language = comic.language if hasattr(comic, "language") else 'id'
            logger.info(f"🔄 Admin requeue - Comic {comic.id}: narrator_language={language.upper()}")
            
            # Queue to Cloud Tasks with failover
            task_name, engine = queue_video_generation_with_failover(
                comic.id, 
                panel_data,
                user_id=comic.user_id,
                language=language
            )
            
            if task_name:
                # Update comic record
                comic.draft_job_status = "PROCESSING"
                comic.draft_job_id = task_name
                comic.locked_by = f"requeue-{task_name.split('/')[-1]}"
                comic.locked_at = now
                
                requeued.append({
                    "comic_id": comic.id,
                    "title": comic.title,
                    "task_id": task_name.split("/")[-1] if "/" in task_name else task_name,
                    "engine": engine,
                    "panels_count": len(panel_data),
                    "stuck_for_minutes": int((now - comic.locked_at).total_seconds() // 60) if comic.locked_at else None
                })
                
                logger.info(f"Re-queued comic {comic.id} to {engine} queue: {task_name}")
            else:
                failed.append({
                    "comic_id": comic.id,
                    "reason": f"queue_failed_{engine}"
                })
                logger.error(f"Failed to re-queue comic {comic.id}: {engine}")
                
        except Exception as e:
            logger.exception(f"Error re-queueing comic {comic.id}: {e}")
            failed.append({
                "comic_id": comic.id,
                "reason": f"exception: {str(e)}"
            })
    
    # Commit all updates
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to commit re-queue updates: {e}")
        return {
            "ok": False,
            "error": "Database commit failed",
            "requeued": [],
            "failed": failed,
            "count": 0
        }
    
    return {
        "ok": True,
        "message": f"Re-queued {len(requeued)} stuck video(s)",
        "requeued": requeued,
        "failed": failed,
        "count": len(requeued),
        "timeout_minutes": timeout_minutes,
        "scanned_at": now
    }


@router.post("/requeue-comic/{comic_id}")
async def requeue_specific_comic(
    comic_id: int,
    force_secondary: bool = Query(False, description="Force queue to secondary (backup) queue"),
    db: Session = Depends(get_db)
):
    """
    Manually re-queue a specific comic to video generation queue.
    
    Useful when:
    - Initial queue failed
    - Manual retry after error
    - Force to secondary queue if primary is having issues
    
    Args:
        comic_id: Comic ID to requeue
        force_secondary: If True, queue directly to secondary queue
    
    Returns:
        Task ID and status
    """
    from app.models.comic_panel import ComicPanel
    from app.services.video_queue import queue_video_generation_with_failover, _attempt_queue_on_engine
    from google.cloud import tasks_v2
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
    
    # Get panels
    panels = (
        db.query(ComicPanel)
        .filter(
            ComicPanel.comic_id == comic_id,
            ComicPanel.image_url.isnot(None)
        )
        .order_by(ComicPanel.page_number, ComicPanel.panel_number)
        .all()
    )
    
    if not panels:
        raise HTTPException(
            status_code=400,
            detail=f"Comic {comic_id} has no panels with images"
        )
    
    # Prepare panel data
    panel_data = []
    for p in panels:
        panel_data.append({
            "image_url": p.image_url,
            "narration": p.narration or p.page_narration or "",
            "dialogue": p.dialogues or [],
            "description": p.description or p.page_description or ""
        })
    
    try:
        from app.services.video_queue import (
            PROJECT_ID, LOCATION, QUEUE_NAME_PRIMARY, QUEUE_NAME_SECONDARY,
            VIDEO_WORKER_URL_PRIMARY, VIDEO_WORKER_URL_SECONDARY,
            SERVICE_ACCOUNT_EMAIL, BACKEND_BASE_URL
        )
        
        client = tasks_v2.CloudTasksClient()
        
        # Extract language from comic (fallback to 'id' for old comics)
        language = comic.language if hasattr(comic, "language") else 'id'
        logger.info(f"🔄 Manual requeue - Comic {comic_id}: narrator_language={language.upper()}")
        
        if force_secondary:
            # Force to secondary queue
            logger.info(f"Force-queueing comic {comic_id} to SECONDARY queue")
            queue_name = QUEUE_NAME_SECONDARY
            worker_url = VIDEO_WORKER_URL_SECONDARY
            engine = "secondary"
        else:
            # Try primary, fallback to secondary
            logger.info(f"Queueing comic {comic_id} to PRIMARY queue (with failover)")
            queue_name = QUEUE_NAME_PRIMARY
            worker_url = VIDEO_WORKER_URL_PRIMARY
            engine = "primary"
        
        payload = {
            "comic_id": comic_id,
            "user_id": comic.user_id,
            "panels": panel_data,
            "language": language,
            "callback_url": f"{BACKEND_BASE_URL}/api/v1/worker/comics/{comic_id}/worker-failure"
        }
        
        task_name, used_engine = _attempt_queue_on_engine(
            client,
            comic_id,
            payload,
            queue_name,
            worker_url,
            engine
        )
        
        if not task_name and not force_secondary:
            # Primary failed, try secondary
            logger.warning(f"PRIMARY queue failed for comic {comic_id}, trying SECONDARY")
            task_name, used_engine = _attempt_queue_on_engine(
                client,
                comic_id,
                payload,
                QUEUE_NAME_SECONDARY,
                VIDEO_WORKER_URL_SECONDARY,
                "secondary"
            )
        
        if not task_name:
            raise HTTPException(
                status_code=502,
                detail=f"Failed to queue comic {comic_id} to {used_engine} queue"
            )
        
        # Update comic record
        from datetime import datetime
        now = datetime.utcnow()
        comic.draft_job_status = "PROCESSING"
        comic.draft_job_id = task_name
        comic.locked_by = f"manual-requeue-{task_name.split('/')[-1]}"
        comic.locked_at = now
        comic.video_retry_count = (comic.video_retry_count or 0) + 1
        comic.last_error_message = f"[MANUAL-REQUEUE] Queued to {used_engine} engine: {task_name}"
        
        db.commit()
        
        return {
            "ok": True,
            "message": f"Comic {comic_id} re-queued to {used_engine} queue",
            "comic_id": comic_id,
            "title": comic.title,
            "task_id": task_name.split("/")[-1] if "/" in task_name else task_name,
            "engine": used_engine,
            "panels_count": len(panel_data),
            "retry_count": comic.video_retry_count
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Error manually re-queueing comic {comic_id}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to requeue: {str(e)}")


@router.get("/analytics/monthly")
async def get_monthly_analytics(db: Session = Depends(get_db)):
    """
    Get monthly user and comic statistics for the last 6 months.
    
    Returns:
    - active users (logged in within last 30 days of each month)
    - inactive users (not logged in within last 30 days)
    - comics created per month
    """
    from app.models.user import User
    from app.models.comic import Comic
    from sqlalchemy import func, extract, and_
    from datetime import datetime, timedelta
    from dateutil.relativedelta import relativedelta
    
    # Get last 6 months starting from current month
    now = datetime.utcnow()
    months = []
    for i in range(5, -1, -1):
        month_date = now - relativedelta(months=i)
        months.append({
            "year": month_date.year,
            "month": month_date.month,
            "label": f"{month_date.year}-{month_date.month:02d}"
        })
    
    results = []
    
    for m in months:
        # Month boundaries
        month_start = datetime(m["year"], m["month"], 1)
        if m["month"] == 12:
            month_end = datetime(m["year"] + 1, 1, 1)
        else:
            month_end = datetime(m["year"], m["month"] + 1, 1)

        # Active users proxy (no last_login column): users created in last 30 days of the month
        active_threshold = month_end - timedelta(days=30)

        # Total users created up to this month
        total_users = db.query(func.count(User.id_users)).filter(User.created_at < month_end).scalar() or 0

        active_users = db.query(func.count(User.id_users)).filter(
            and_(
                User.created_at >= active_threshold,
                User.created_at < month_end,
            )
        ).scalar() or 0

        inactive_users = max(0, total_users - active_users)

        # Comics created in this month
        comics_count = db.query(func.count(Comic.id)).filter(
            and_(
                Comic.created_at >= month_start,
                Comic.created_at < month_end
            )
        ).scalar() or 0

        results.append({
            "month": m["label"],
            "active": active_users,
            "inactive": inactive_users,
            "comics": comics_count
        })
    
    return {
        "ok": True,
        "data": results
    }


@router.post("/comics/{comic_id}/retry")
async def retry_comic(comic_id: int, db: Session = Depends(get_db)):
    """
    Admin-triggered retry for a specific comic with smart recovery.

    Smart recovery logic:
    - If no panels exist → reset to PENDING (regenerate script)
    - If panels exist but no images → reset to PENDING (retry image rendering) 
    - If images exist but no video → reset to PROCESSING (retry video generation)
    - If everything exists → mark as COMPLETED

    **IMPORTANT**: Now returns PENDING (not SCRIPT_READY) for auto-retry!
    SCRIPT_READY causes job processor deadlock (processor only handles PENDING).
    
    Returns:
        {
            "ok": True,
            "message": "Comic #474 reset from FAILED to PENDING",
            "recovery_status": "PENDING",
            "comic_id": 474,
            "task_id": null (if video, contains task ID),
            "pipeline_triggered": true
        }
    """
    # Late import to avoid circulars
    from app.models.comic import Comic
    from app.models.comic_panel import ComicPanel
    from app.services.failed_job_recovery import analyze_failure_point
    from datetime import datetime
    import uuid

    comic = db.get(Comic, comic_id)
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")

    try:
        target_status = analyze_failure_point(comic, db)

        # Update status and clear locks
        previous_status = comic.draft_job_status
        comic.draft_job_status = target_status
        comic.locked_by = None
        comic.locked_at = None

        # Reset timing for retry (clear old render attempt)
        if target_status == "PENDING":
            # If retrying script or image generation, clear render attempt times
            comic.render_started_at = None
            comic.render_completed_at = None

        # If video should retry, queue it immediately to avoid waiting for scheduler
        task_name = None
        engine_used = None
        if target_status == "PROCESSING":
            panels = (
                db.query(ComicPanel)
                .filter(ComicPanel.comic_id == comic.id, ComicPanel.image_url.isnot(None))
                .order_by(ComicPanel.page_number, ComicPanel.panel_number)
                .all()
            )
            if not panels:
                # No images yet, fall back to image regeneration
                target_status = "PENDING"
                comic.draft_job_status = target_status
                comic.render_started_at = None
                comic.render_completed_at = None
            else:
                panels_data = [{
                    "image_url": p.image_url,
                    "narration": p.narration or p.page_narration or "",
                    "dialogue": p.dialogues or [],
                    "description": p.description or p.page_description or ""
                } for p in panels]
                from app.services.video_queue import queue_video_generation_with_failover
                try:
                    task_name, engine_used = queue_video_generation_with_failover(comic.id, panels_data, user_id=comic.user_id)
                except Exception as e:
                    comic.draft_job_status = "FAILED"
                    comic.locked_by = None
                    comic.locked_at = None
                    comic.last_error_message = f"[ADMIN-RETRY] Queue failed: {str(e)[:500]}"
                    comic.last_error_at = datetime.now()
                    db.commit()
                    raise HTTPException(status_code=502, detail="Failed to queue video generation")
                if not task_name:
                    comic.draft_job_status = "FAILED"
                    comic.locked_by = None
                    comic.locked_at = None
                    engine_msg = f" (engine fallback: {engine_used})" if engine_used else ""
                    comic.last_error_message = f"[ADMIN-RETRY] Queue failed: no task id returned{engine_msg}"
                    comic.last_error_at = datetime.now()
                    db.commit()
                    raise HTTPException(status_code=502, detail="Failed to queue video generation")
                # Lock to prevent duplicate queueing by job processor
                comic.locked_by = f"admin-retry-{uuid.uuid4().hex[:8]}"
                comic.locked_at = datetime.now()
                if not comic.video_started_at:
                    comic.video_started_at = datetime.now()
                comic.draft_job_id = task_name

        # Bump appropriate retry counter
        # ⚠️ NOTE: analyze_failure_point now returns PENDING for both script and image failures
        # We need to peek at error to determine which counter to bump
        if target_status == "PENDING":
            # Check if panels exist to determine script vs image retry
            panel_count = db.query(ComicPanel).filter(ComicPanel.comic_id == comic.id).count()
            if panel_count == 0:
                # No panels = script generation failed
                comic.script_retry_count = (comic.script_retry_count or 0) + 1
            else:
                # Panels exist but no images = image generation failed
                comic.image_retry_count = (comic.image_retry_count or 0) + 1
        elif target_status == "PROCESSING":
            comic.video_retry_count = (comic.video_retry_count or 0) + 1

        # Append admin note to last_error_message for traceability
        try:
            prev_msg = comic.last_error_message or ""
            engine_tag = f" [engine:{engine_used}]" if engine_used else ""
            note = f"[ADMIN-RETRY] queued task {task_name}{engine_tag}" if task_name else "[ADMIN-RETRY] Manual retry requested"
            if prev_msg:
                note = f"{note} | prev: {prev_msg[:500]}"
            comic.last_error_message = note
        except Exception:
            # Be tolerant if column text constraints differ
            comic.last_error_message = "[ADMIN-RETRY] Manual retry requested"
        comic.last_error_at = datetime.now()

        db.commit()

        pipeline_triggered = False
        try:
            from app.services.job_processor import process_all_jobs
            process_all_jobs(db)
            pipeline_triggered = True
        except Exception as e:
            logger.warning(f"Retry pipeline trigger failed: {e}")

        return {
            "ok": True,
            "message": f"Comic #{comic_id} reset from {previous_status} to {target_status}",
            "recovery_status": target_status,
            "comic_id": comic_id,
            "task_id": task_name,
            "pipeline_triggered": pipeline_triggered
        }
    except Exception as e:
        logger.exception("Retry failed")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@worker_router.post("/comics/{comic_id}/worker-success")
async def worker_success_callback(
    comic_id: int,
    video_url: str = Body(...),
    language: str = Body("en"),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Webhook endpoint for video worker to report successful video generation.
    
    🔧 FIX: Store video in comics.videos[language] JSON field for multi-language support.
    
    Called by video worker after successful generation.
    
    Args:
        comic_id: ID of the comic that generated video
        video_url: URL of the generated video
        language: Language of the video ('en', 'id')
    
    Returns:
        { ok: True, comic_id, language, message }
    """
    from app.models.comic import Comic
    from datetime import datetime
    
    try:
        callback_token = os.getenv("WORKER_CALLBACK_TOKEN")
        if callback_token:
            header_token = request.headers.get("X-Worker-Token") if request else None
            if header_token != callback_token:
                raise HTTPException(status_code=403, detail="Invalid worker token")
        
        comic = db.get(Comic, comic_id)
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")
        
        # Normalize language
        language = (language or "en").strip().lower()
        if language not in ALLOWED_VIDEO_LANGUAGES:
            language = "en"
        
        # 🔧 FIX: Update BOTH legacy and new video fields
        comic.preview_video_url = video_url
        comic.video_completed_at = datetime.now()
        comic.draft_job_status = "COMPLETED"
        comic.locked_by = None
        comic.locked_at = None
        
        # 🔧 FIX: ALSO update comics.videos[language] JSON field
        if not comic.videos:
            comic.videos = {}
        if isinstance(comic.videos, dict):
            comic.videos[language] = video_url
            logger.info(f"✓ [WORKER-SUCCESS] Comic#{comic_id}: Stored video variant [{language}] = {video_url[:60]}...")
        
        db.commit()
        
        logger.info(f"✓ [WORKER-SUCCESS] Comic {comic_id} completed with video for language '{language}'")
        
        return {
            "ok": True,
            "comic_id": comic_id,
            "language": language,
            "message": f"Video stored for comic#{comic_id} in language '{language}'",
            "video_url": video_url[:100]
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Worker success callback failed for comic {comic_id}: {e}")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@worker_router.post("/comics/{comic_id}/worker-failure")
async def worker_failure_callback(
    comic_id: int,
    failure_reason: Optional[str] = Body(None),
    error_message: Optional[str] = Body(None),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Webhook endpoint for video worker to report failure and trigger requeue to secondary.
    
    Called by primary video worker when it encounters a failure (5xx, timeout, etc).
    
    Args:
        comic_id: ID of the comic that failed
        failure_reason: Reason for failure (e.g., "timeout", "5xx_error", "invalid_panel")
        error_message: Detailed error message from worker
    
    Returns:
        { ok: True, requeued: True, secondary_task_id, message } or error
    """
    from app.models.comic import Comic
    from app.models.comic_panel import ComicPanel
    from app.services.video_queue import requeue_to_secondary
    from datetime import datetime
    
    try:
        callback_token = os.getenv("WORKER_CALLBACK_TOKEN")
        if callback_token:
            header_token = request.headers.get("X-Worker-Token") if request else None
            if header_token != callback_token:
                raise HTTPException(status_code=403, detail="Invalid worker token")

        comic = db.get(Comic, comic_id)
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")
        
        # Get panels for requeue
        panels = (
            db.query(ComicPanel)
            .filter(ComicPanel.comic_id == comic.id, ComicPanel.image_url.isnot(None))
            .order_by(ComicPanel.page_number, ComicPanel.panel_number)
            .all()
        )
        
        if not panels:
            # No panels, cannot requeue
            comic.draft_job_status = "FAILED"
            comic.last_error_message = f"[WORKER-FAILURE] No panels to requeue. Primary reason: {failure_reason or 'unknown'}"
            comic.last_error_at = datetime.now()
            db.commit()
            return {
                "ok": True,
                "requeued": False,
                "message": "No panels available for requeue"
            }
        
        # Attempt requeue to secondary
        panels_data = [{
            "image_url": p.image_url,
            "narration": p.narration or p.page_narration or "",
            "dialogue": p.dialogues or [],
            "description": p.description or p.page_description or ""
        } for p in panels]
        
        secondary_task_id = requeue_to_secondary(
            comic.id,
            panels_data,
            user_id=comic.user_id,
            failure_reason=failure_reason or "unknown"
        )
        
        if not secondary_task_id:
            # Secondary requeue also failed
            comic.draft_job_status = "FAILED"
            err_msg = (error_message or "none")[:500]
            comic.last_error_message = f"[WORKER-FAILURE] Primary failed + secondary requeue failed. Primary: {failure_reason or 'unknown'}. Worker error: {err_msg}"
            comic.last_error_at = datetime.now()
            db.commit()
            raise HTTPException(status_code=502, detail="Failed to requeue to secondary queue")
        
        # Secondary requeue succeeded, keep status as PROCESSING
        comic.draft_job_status = "PROCESSING"
        comic.draft_job_id = secondary_task_id
        comic.video_retry_count = (comic.video_retry_count or 0) + 1
        comic.last_error_message = f"[WORKER-FAILURE] Requeued to SECONDARY engine. Primary failure: {failure_reason or 'unknown'}"
        comic.last_error_at = datetime.now()
        db.commit()
        
        logger.info(f"[Webhook] Comic {comic_id} requeued from primary to secondary: {secondary_task_id}")
        
        return {
            "ok": True,
            "requeued": True,
            "secondary_task_id": secondary_task_id,
            "message": f"Requeued to secondary queue. Retry count: {comic.video_retry_count}"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Worker failure callback failed for comic {comic_id}: {e}")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@worker_router.post("/comics/{comic_id}/worker-error")
async def worker_error_report(
    comic_id: int,
    error_message: str = Body(...),
    error_type: Optional[str] = Body(None),
    request: Request = None,
    db: Session = Depends(get_db)
):
    """
    Webhook endpoint for video worker to report errors without requeue.
    Used to track errors in the database for debugging.
    
    This is called when a worker encounters an error and wants to log it
    without immediate requeue (e.g., permanent failures).
    
    Args:
        comic_id: ID of the comic that failed
        error_message: Detailed error message from worker
        error_type: Type of error (e.g., "vertex_api_error", "validation_error", "timeout")
    
    Returns:
        { ok: True, message }
    """
    from app.models.comic import Comic
    
    try:
        callback_token = os.getenv("WORKER_CALLBACK_TOKEN")
        if callback_token:
            header_token = request.headers.get("X-Worker-Token") if request else None
            if header_token != callback_token:
                raise HTTPException(status_code=403, detail="Invalid worker token")
        
        comic = db.get(Comic, comic_id)
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")
        
        # Truncate error message to 1000 chars
        error_msg = (error_message or "unknown error")[:1000]
        error_type_str = error_type or "unknown"
        
        # Save error to database
        comic.last_error_message = f"[WORKER-ERROR:{error_type_str}] {error_msg}"
        comic.last_error_at = datetime.now()
        db.commit()
        
        logger.error(f"[Worker Error Report] Comic {comic_id}: {error_type_str}: {error_msg}")
        
        return {
            "ok": True,
            "comic_id": comic_id,
            "error_recorded": True,
            "message": "Error recorded in database"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Worker error report callback failed for comic {comic_id}: {e}")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health/video-worker")
async def health_check_video_worker(db: Session = Depends(get_db)):
    """
    Check health status of video worker by analyzing recent video completions.
    
    Returns:
    - healthy: True if worker has processed videos in last 5 minutes
    - unhealthy: True if no recent video completions
    - latest_completion: Timestamp of most recent completed video
    - completed_in_5m: Count of videos completed in last 5 minutes
    """
    from datetime import datetime, timedelta
    from app.models.comic import Comic
    from sqlalchemy import func
    
    now = datetime.utcnow()
    five_minutes_ago = now - timedelta(minutes=5)
    
    # Check for recent video completions
    recent_videos = db.query(Comic).filter(
        Comic.video_completed_at.isnot(None),
        Comic.video_completed_at > five_minutes_ago
    ).all()
    
    # Get the latest video completion timestamp
    latest_completion = db.query(func.max(Comic.video_completed_at)).scalar()
    
    # Count stuck videos (video_started_at but no video_completed_at for > 30 min)
    thirty_minutes_ago = now - timedelta(minutes=30)
    stuck_videos = db.query(Comic).filter(
        Comic.video_started_at.isnot(None),
        Comic.video_completed_at.is_(None),
        Comic.video_started_at < thirty_minutes_ago
    ).all()
    
    # Health determination
    is_healthy = len(recent_videos) > 0
    
    health_status = {
        "ok": True,
        "service": "video-worker",
        "status": "healthy" if is_healthy else "unhealthy",
        "healthy": is_healthy,
        "unhealthy": not is_healthy,
        "timestamp": now.isoformat() + "Z",
        "recent_completions": {
            "count": len(recent_videos),
            "window_minutes": 5,
            "latest_at": latest_completion.isoformat() + "Z" if latest_completion else None,
            "minutes_since_last": int((now - latest_completion).total_seconds() / 60) if latest_completion else None
        },
        "stuck_detection": {
            "stuck_count": len(stuck_videos),
            "threshold_minutes": 30,
            "stuck_comic_ids": [c.id for c in stuck_videos[:10]]  # Top 10 stuck
        },
        "recommendation": (
            "✅ Video worker is processing tasks normally" 
            if is_healthy 
            else "⚠️ Video worker may be down - no completions in last 5 minutes. Check Cloud Run logs."
        )
    }
    
    return health_status


@router.post("/comics/{comic_id}/resume")
async def resume_comic(comic_id: int, db: Session = Depends(get_db)):
    """
    Admin-triggered resume for comics in SCRIPT_READY or stuck states.

    Behavior:
    - If status is RENDERING or PROCESSING and locked, clear lock to allow pickup
    - If status is SCRIPT_READY, keep as-is (image processor will pick it up)
    - If status is SCRIPT_FAILED, reset to PENDING to regenerate script
    Returns: { ok: True, message, new_status }
    """
    from app.models.comic import Comic
    from datetime import datetime

    comic = db.get(Comic, comic_id)
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")

    old = comic.draft_job_status or "UNKNOWN"

    try:
        if old in ("RENDERING", "PROCESSING"):
            # Clear locks to allow retry pickup
            comic.locked_by = None
            comic.locked_at = None
            # For rendering stuck, move back to SCRIPT_READY
            if old == "RENDERING":
                comic.draft_job_status = "SCRIPT_READY"
        elif old == "SCRIPT_FAILED" or old is None:
            comic.draft_job_status = "PENDING"
        else:
            # Keep current status (e.g., SCRIPT_READY)
            pass

        comic.last_error_message = f"[ADMIN-RESUME] Resume requested from {old}"
        comic.last_error_at = datetime.now()

        db.commit()
        return {
            "ok": True,
            "message": f"Comic #{comic_id} resumed",
            "old_status": old,
            "new_status": comic.draft_job_status,
            "comic_id": comic_id
        }
    except Exception as e:
        logger.exception("Resume failed")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs")
async def get_cloud_logs(
    service: str = Query("nanobanana-backend", description="Service name"),
    severity: str = Query("INFO", description="Minimum severity"),
    limit: int = Query(50, ge=1, le=200),
    hours: int = Query(24, ge=1, le=168, description="Hours to look back")
):
    """
    Fetch logs from Google Cloud Logging.
    """
    
    # Try to get client
    # Try to get client
    client, DESCENDING = _get_logging_client()
    
    if not client:
        # Return mock data for local testing
        return {
            "success": True,
            "source": "mock",
            "entries": [
                {
                    "timestamp": datetime.now().isoformat(),
                    "severity": "INFO",
                    "message": "Cloud Logging not available in local environment",
                    "service": service
                }
            ],
            "count": 1
        }
    
    try:
        
        # Build filter
        time_filter = (datetime.utcnow() - timedelta(hours=hours)).isoformat() + "Z"
        
        filter_str = f'''
            resource.type="cloud_run_revision"
            resource.labels.service_name="{service}"
            timestamp>="{time_filter}"
            severity>={severity}
        '''
        
        entries = []
        for entry in client.list_entries(
            filter_=filter_str,
            order_by=DESCENDING,
            max_results=limit
        ):
            entries.append({
                "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
                "severity": entry.severity or "DEFAULT",
                "message": entry.payload if isinstance(entry.payload, str) else str(entry.payload),
                "service": service,
                "insert_id": entry.insert_id
            })
        
        return {
            "success": True,
            "source": "cloud_logging",
            "entries": entries,
            "count": len(entries)
        }
        
    except Exception as e:
        logger.exception("Failed to fetch Cloud Logs")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/comics/{comic_id}/logs")
async def get_comic_logs(
    comic_id: int,
    hours: int = Query(72, ge=1, le=720),
    limit: int = Query(200, ge=10, le=1000)
):
    """
    Fetch log lines related to a specific comic ID from Cloud Logging.
    """
    client, DESCENDING = _get_logging_client()
    if not client:
        raise HTTPException(status_code=503, detail="Cloud Logging client unavailable")

    try:
        time_filter = (datetime.utcnow() - timedelta(hours=hours)).isoformat() + "Z"
        comic_id_str = str(comic_id)
        filter_str = f'''
            resource.type="cloud_run_revision"
            timestamp>="{time_filter}"
            (
                textPayload=~"comic[_\\s]?id[:= ]*{comic_id_str}"
                OR textPayload=~"Comic ID:\\s*{comic_id_str}"
                OR textPayload=~"comic\\s*#\\s*{comic_id_str}"
            )
        '''

        entries = []
        for entry in client.list_entries(
            filter_=filter_str,
            order_by=DESCENDING,
            max_results=limit
        ):
            message = entry.payload if isinstance(entry.payload, str) else str(entry.payload)
            timestamp = entry.timestamp.isoformat() if entry.timestamp else ""
            severity = entry.severity or "DEFAULT"
            entries.append(f"[{timestamp}] {severity}: {message}")

        entries.reverse()
        log_text = "\n".join(entries) if entries else "No logs found for this comic."

        return {
            "success": True,
            "source": "cloud_logging",
            "comic_id": comic_id,
            "count": len(entries),
            "log_text": log_text
        }
    except Exception as e:
        logger.exception("Failed to fetch comic logs")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/server/info")
async def get_server_info():
    """
    Get server timezone and current time information.
    Useful for synchronizing dashboard filters with server time.
    """
    now_utc = datetime.utcnow()
    now_jakarta = get_jakarta_now()
    hours_since_midnight = get_hours_since_jakarta_midnight()
    
    return {
        "success": True,
        "timezone": {
            "name": "Asia/Jakarta",
            "offset": "+07:00",
            "abbreviation": "WIB"
        },
        "current_time": {
            "utc": now_utc.isoformat() + "Z",
            "jakarta": now_jakarta.isoformat(),
            "hours_since_jakarta_midnight": round(hours_since_midnight, 2)
        },
        "recommendation": "Use 'hours_since_jakarta_midnight' for Today filter to match database timezone"
    }


@router.get("/summary")
async def get_admin_summary(db: Session = Depends(get_db)):
    users_total = db.query(func.count(User.id_users)).scalar() or 0
    comics_total = db.query(func.count(Comic.id)).scalar() or 0
    payments_total = db.query(func.count(PaymentTransaction.id)).scalar() or 0
    payments_success = db.query(func.count(PaymentTransaction.id)).filter(
        PaymentTransaction.status == "success"
    ).scalar() or 0
    payments_success_amount = db.query(
        func.coalesce(func.sum(PaymentTransaction.amount), 0)
    ).filter(PaymentTransaction.status == "success").scalar()

    return {
        "success": True,
        "users_total": users_total,
        "comics_total": comics_total,
        "payments_total": payments_total,
        "payments_success": payments_success,
        "payments_success_amount": float(payments_success_amount or 0),
    }


@router.get("/payments/recent")
async def get_recent_payments(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db)
):
    rows = (
        db.query(PaymentTransaction)
        .order_by(PaymentTransaction.created_at.desc())
        .limit(limit)
        .all()
    )

    items = []
    for r in rows:
        items.append({
            "id": r.id,
            "user_id": r.user_id,
            "invoice_number": r.invoice_number,
            "doku_order_id": r.doku_order_id,
            "amount": float(r.amount or 0),
            "payment_method": r.payment_method,
            "status": r.status,
            "type_transaction": r.type_transaction,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })

    return {"success": True, "count": len(items), "payments": items}


@router.get("/logs/performance")
async def get_performance_metrics(
    hours: int = Query(720, ge=1, le=8760),  # Default 720h = 30 days
    limit: int = Query(500, ge=10, le=1000),
    db: Session = Depends(get_db)
):
    """
    Analyze database to extract performance metrics for comic generation.
    Returns timing data for each processing stage (Draft AI, Render, PDF, Video).
    Default: last 30 days (720 hours)
    """
    from app.models.comic import Comic
    from sqlalchemy import func
    
    # Get comics from the last N hours
    cutoff_time = datetime.now() - timedelta(hours=hours)
    
    comics = db.query(Comic).filter(
        Comic.created_at >= cutoff_time
    ).limit(limit).all()
    
    # Calculate durations for each stage
    def calc_duration_minutes(start, end):
        """Calculate duration in minutes"""
        if start and end:
            return (end - start).total_seconds() / 60.0
        return None
    
    stage_durations = {
        'script': [],
        'clipping': [],
        'render': [],
        'video': []
    }
    
    total_jobs = len(comics)
    completed = 0
    failed = 0
    
    for comic in comics:
        # Script (Draft AI) duration
        if comic.script_started_at and comic.script_completed_at:
            duration = calc_duration_minutes(comic.script_started_at, comic.script_completed_at)
            if duration and duration > 0:
                stage_durations['script'].append(duration)
        
        # Render (Halaman Komik) duration
        if comic.render_started_at and comic.render_completed_at:
            duration = calc_duration_minutes(comic.render_started_at, comic.render_completed_at)
            if duration and duration > 0:
                stage_durations['render'].append(duration)
        
        # PDF/Clipping duration
        if comic.clipping_started_at and comic.clipping_completed_at:
            duration = calc_duration_minutes(comic.clipping_started_at, comic.clipping_completed_at)
            if duration and duration > 0:
                stage_durations['clipping'].append(duration)
        
        # Video duration
        if comic.video_started_at and comic.video_completed_at:
            duration = calc_duration_minutes(comic.video_started_at, comic.video_completed_at)
            if duration and duration > 0:
                stage_durations['video'].append(duration)
        
        # Count completion status based on draft_job_status or timing
        if comic.draft_job_status == "COMPLETED" or comic.video_completed_at:
            completed += 1
        elif comic.draft_job_status == "FAILED" or comic.last_error_message:
            failed += 1
    
    # Calculate statistics for each stage
    def calc_stats(durations):
        if not durations:
            return {"min": None, "avg": None, "max": None, "count": 0}
        return {
            "min": round(min(durations), 2),
            "avg": round(sum(durations) / len(durations), 2),
            "max": round(max(durations), 2),
            "count": len(durations)
        }
    
    stages_stats = {
        "script": calc_stats(stage_durations['script']),
        "render": calc_stats(stage_durations['render']),
        "clipping": calc_stats(stage_durations['clipping']),
        "video": calc_stats(stage_durations['video'])
    }
    
    # Calculate total samples with timing data
    total_with_timing = max(
        stages_stats['script']['count'],
        stages_stats['render']['count'],
        stages_stats['clipping']['count'],
        stages_stats['video']['count']
    )
    
    return {
        "success": True,
        "source": "database",
        "hours": hours,
        "summary": {
            "total_jobs": total_jobs,
            "completed": completed,
            "failed": failed,
            "in_progress": total_jobs - completed - failed,
            "with_timing_data": total_with_timing,
            "without_timing_data": total_jobs - total_with_timing,
            # Aliases expected by dashboard JS helpers
            "completed_comics": completed,
            "failed_comics": failed,
        },
        "stages": stages_stats
    }
    
    # TODO: Enable Cloud Logging integration later
    """
    try:
        client, DESCENDING = _get_logging_client()
        
        if not client:
             # Return sample mock data
            return {
                "success": True,
                "source": "mock",
                "summary": {
                    "total_jobs": 3,
                    "completed": 2,
                    "failed": 1,
                    "avg_duration_seconds": 95.5,
                    "min_duration_seconds": 78.2,
                    "max_duration_seconds": 112.8
                },
                "jobs": [
                    {
                        "job_id": "122",
                        "status": "completed",
                        "duration_seconds": 95.5,
                        "start_time": "2026-01-10T16:30:00Z",
                        "end_time": "2026-01-10T16:31:35Z",
                        "steps": []
                    }
                ]
            }

        time_filter = (datetime.utcnow() - timedelta(hours=hours)).isoformat() + "Z"
        
        # Query for render-related logs
        filter_str = f'''
            resource.type="cloud_run_revision"
            timestamp>="{time_filter}"
            (textPayload=~"render" OR textPayload=~"Video" OR textPayload=~"Smart Crop" OR textPayload=~"JOB")
        '''
        
        entries = []
        for entry in client.list_entries(
            filter_=filter_str,
            order_by=DESCENDING,
            max_results=limit
        ):
            entries.append({
                "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
                "severity": entry.severity or "DEFAULT",
                "message": entry.payload if isinstance(entry.payload, str) else str(entry.payload),
            })
        
        # Analyze logs
        jobs = parse_log_for_performance(entries)
        
        # Calculate summary stats
        completed_jobs = [j for j in jobs.values() if j["status"] == "completed" and j["duration_seconds"]]
        failed_jobs = [j for j in jobs.values() if j["status"] == "failed"]
        
        durations = [j["duration_seconds"] for j in completed_jobs if j["duration_seconds"]]
        
        summary = {
            "total_jobs": len(jobs),
            "completed": len(completed_jobs),
            "failed": len(failed_jobs),
            "avg_duration_seconds": round(sum(durations) / len(durations), 1) if durations else None,
            "min_duration_seconds": round(min(durations), 1) if durations else None,
            "max_duration_seconds": round(max(durations), 1) if durations else None
        }
        
        # Sort jobs by start time (most recent first)
        sorted_jobs = sorted(
            jobs.values(), 
            key=lambda x: x.get("start_time") or "", 
            reverse=True
        )
        
        return {
            "success": True,
            "source": "cloud_logging",
            "summary": summary,
            "jobs": sorted_jobs[:20]  # Return top 20
        }
        
    except Exception as e:
        logger.exception("Failed to analyze performance")
        raise HTTPException(status_code=500, detail=str(e))
    """


@router.get("/logs/video")
async def get_video_generation_logs(
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(50, ge=10, le=200)
):
    """
    Get video generation specific logs.
    """
    

    
    try:
        client, DESCENDING = _get_logging_client()
        if not client:
             return {
                "success": True,
                "source": "mock",
                "entries": [],
                "count": 0
             }
        
        time_filter = (datetime.utcnow() - timedelta(hours=hours)).isoformat() + "Z"
        
        filter_str = f'''
            resource.type="cloud_run_revision"
            timestamp>="{time_filter}"
            textPayload=~"[Vv]ideo"
        '''
        
        entries = []
        for entry in client.list_entries(
            filter_=filter_str,
            order_by=DESCENDING,
            max_results=limit
        ):
            entries.append({
                "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
                "severity": entry.severity or "DEFAULT",
                "message": entry.payload if isinstance(entry.payload, str) else str(entry.payload),
            })
        
        return {
            "success": True,
            "source": "cloud_logging",
            "entries": entries,
            "count": len(entries)
        }
        
    except Exception as e:
        logger.exception("Failed to fetch video logs")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/comics/generation-stats")
async def get_comic_generation_stats(
    hours: int = Query(24, ge=1, le=168),
    limit: int = Query(50, ge=1, le=200)
):
    """
    Get detailed comic generation statistics with timing breakdown.
    Returns data for monitoring who created comics and how long each step took.
    """
    from app.core.database import get_session_local
    from app.models.comic import Comic
    from app.models.user import User
    from app.models.master_data import Style, Genre
    
    SessionLocal = get_session_local()
    db = SessionLocal()
    
    try:
        # Get comics created in the last N hours
        cutoff_time = datetime.utcnow() - timedelta(hours=hours)
        
        comics = db.query(Comic).filter(
            Comic.created_at >= cutoff_time
        ).order_by(Comic.created_at.desc()).limit(limit).all()
        
        results = []
        
        for comic in comics:
            # Get user info
            user = db.query(User).filter(User.id_users == comic.user_id).first()
            user_name = user.full_name if user else f"User {comic.user_id}"
            user_email = user.email if user else None
            
            # Get style name
            style_name = "Unknown"
            if comic.style:
                try:
                    style = db.query(Style).filter(Style.id == int(comic.style)).first()
                    style_name = style.name if style else comic.style
                except:
                    style_name = comic.style
            
            # Get genre names
            genre_names = []
            if comic.genre:
                for genre_id in comic.genre:
                    try:
                        genre = db.query(Genre).filter(Genre.id == int(genre_id)).first()
                        if genre:
                            genre_names.append(genre.name)
                    except:
                        pass
            
            # Calculate durations for each step
            def calc_duration(start, end):
                if start and end:
                    delta = end - start
                    return round(delta.total_seconds(), 1)
                return None
            
            script_duration = calc_duration(comic.script_started_at, comic.script_completed_at)
            render_duration = calc_duration(comic.render_started_at, comic.render_completed_at)
            clipping_duration = calc_duration(comic.clipping_started_at, comic.clipping_completed_at)
            video_duration = calc_duration(comic.video_started_at, comic.video_completed_at)
            
            # Total duration from script start to video complete
            total_duration = None
            if comic.script_started_at and comic.video_completed_at:
                total_duration = calc_duration(comic.script_started_at, comic.video_completed_at)
            elif comic.script_started_at and comic.render_completed_at:
                total_duration = calc_duration(comic.script_started_at, comic.render_completed_at)
            
            results.append({
                "comic_id": comic.id,
                "created_at": comic.created_at.isoformat() if comic.created_at else None,
                "user": {
                    "id": comic.user_id,
                    "name": user_name,
                    "email": user_email
                },
                "title": comic.title or "Untitled",
                "style": style_name,
                "genres": genre_names,
                "story_idea": comic.story_idea[:200] if comic.story_idea else None,
                "language": comic.language or 'id',
                "status": comic.draft_job_status or "PENDING",
                "timing": {
                    "script_duration_seconds": script_duration,
                    "render_duration_seconds": render_duration,
                    "clipping_duration_seconds": clipping_duration,
                    "video_duration_seconds": video_duration,
                    "total_duration_seconds": total_duration,
                    "script_started_at": comic.script_started_at.isoformat() if comic.script_started_at else None,
                    "script_completed_at": comic.script_completed_at.isoformat() if comic.script_completed_at else None,
                    "render_started_at": comic.render_started_at.isoformat() if comic.render_started_at else None,
                    "render_completed_at": comic.render_completed_at.isoformat() if comic.render_completed_at else None,
                    "clipping_started_at": comic.clipping_started_at.isoformat() if comic.clipping_started_at else None,
                    "clipping_completed_at": comic.clipping_completed_at.isoformat() if comic.clipping_completed_at else None,
                    "video_started_at": comic.video_started_at.isoformat() if comic.video_started_at else None,
                    "video_completed_at": comic.video_completed_at.isoformat() if comic.video_completed_at else None
                }
            })
        
        # Calculate summary stats
        completed = [r for r in results if r["status"] == "COMPLETED"]
        
        def avg_duration(key):
            durations = [r["timing"][f"{key}_duration_seconds"] for r in completed if r["timing"].get(f"{key}_duration_seconds")]
            return round(sum(durations) / len(durations), 1) if durations else None
        
        total_durations = [r["timing"]["total_duration_seconds"] for r in completed if r["timing"]["total_duration_seconds"]]
        
        summary = {
            "total_comics": len(results),
            "completed": len(completed),
            "failed": len([r for r in results if r["status"] == "FAILED"]),
            "in_progress": len([r for r in results if r["status"] in ["GENERATING_SCRIPT", "SCRIPT_READY", "RENDERING", "PROCESSING"]]),
            "avg_script_duration": avg_duration("script"),
            "avg_render_duration": avg_duration("render"),
            "avg_clipping_duration": avg_duration("clipping"),
            "avg_video_duration": avg_duration("video"),
            "avg_total_duration": round(sum(total_durations) / len(total_durations), 1) if total_durations else None
        }
        
        return {
            "success": True,
            "summary": summary,
            "comics": results
        }
        
    except Exception as e:
        logger.exception("Failed to get generation stats")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.post("/db-patch-timing")
async def patch_database_timing_columns():
    """
    Manually patch database to include timing columns.
    Run this once after deployment.
    """
    from app.core.database import get_engine
    from sqlalchemy import text
    
    engine = get_engine()
    try:
        with engine.connect() as conn:
            # We use generic text execution.
            # Depending on DB dialect, syntax might slightly differ but TIMESTAMP usually works.
            # Postgres supports TIMESTAMP WITH TIME ZONE. MySQL just TIMESTAMP / DATETIME.
            # Since requirements specify pg8000, we strictly use Postgres syntax.
            
            columns = [
                "script_started_at", "script_completed_at", 
                "render_started_at", "render_completed_at", 
                "clipping_started_at", "clipping_completed_at", 
                "video_started_at", "video_completed_at"
            ]
            
            for col in columns:
                try:
                    conn.execute(text(f"ALTER TABLE comics ADD COLUMN IF NOT EXISTS {col} TIMESTAMP WITH TIME ZONE"))
                except Exception as e:
                    logger.warning(f"Error adding {col}: {e}")
            
            # Patch users table - Fix missing column
            try:
                conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS custom_watermark_path VARCHAR"))
                conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS language VARCHAR(10) DEFAULT 'id'"))
                logger.info("Added custom_watermark_path and language to users table")
            except Exception as e:
                logger.warning(f"Error adding custom_watermark_path: {e}")
            
            conn.commit()
            return {"success": True, "message": "Schema patched successfully"}
    except Exception as e:
        logger.exception("DB Patch failed connection")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/test-users")
async def get_test_users(limit: int = Query(10, ge=1, le=50)):
    """
    Get list of test users for load testing purposes.
    Returns users with phone numbers (no passwords).
    """
    from app.core.database import get_session_local
    from app.models.user import User
    
    SessionLocal = get_session_local()
    db = SessionLocal()
    
    try:
        users = db.query(User).limit(limit).all()
        
        result = []
        for user in users:
            result.append({
                "id": user.id_users,
                "full_name": user.full_name,
                "phone_number": user.phone_number,
                "email": user.email,
                "kredit": user.kredit,
                "is_verified": user.is_verified
            })
        
        return {
            "success": True,
            "users": result,
            "total": len(result),
            "note": "Use phone_number and password to login for load testing"
        }
    except Exception as e:
        logger.exception("Failed to get test users")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.post("/create-test-user")
async def create_test_user(
    phone_number: str = Query(..., description="Phone number for login"),
    password: str = Query("loadtest123", description="Password for login"),
    full_name: str = Query("Load Test User", description="User's full name"),
    kredit: Decimal = Query(Decimal("10000.00"), description="Initial credits")
):
    """
    Create a new test user for load testing purposes.
    """
    from app.core.database import get_session_local
    from app.models.user import User
    import bcrypt
    import secrets
    
    SessionLocal = get_session_local()
    db = SessionLocal()
    
    try:
        # Check if phone number already exists
        existing = db.query(User).filter(User.phone_number == phone_number).first()
        if existing:
            # Update existing user's credit
            existing.kredit = kredit
            db.commit()
            return {
                "success": True,
                "message": "User already exists, credits updated",
                "user": {
                    "id": existing.id_users,
                    "phone_number": existing.phone_number,
                    "full_name": existing.full_name,
                    "kredit": existing.kredit
                }
            }
        
        # Hash password
        password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        
        # Generate referral code
        referral_code = secrets.token_hex(4).upper()
        
        # Create new user
        new_user = User(
            phone_number=phone_number,
            password=password_hash,
            full_name=full_name,
            kredit=kredit,
            is_verified=True,
            referral_code_id=referral_code,
            role="creator"
        )
        
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
        
        return {
            "success": True,
            "message": "Test user created successfully",
            "user": {
                "id": new_user.id_users,
                "phone_number": new_user.phone_number,
                "full_name": new_user.full_name,
                "kredit": new_user.kredit,
                "password": password  # Return plain password for testing
            }
        }
    except Exception as e:
        db.rollback()
        logger.exception("Failed to create test user")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.get("/users/{user_id}")
async def get_user_detail(
    user_id: int,
    db: Session = Depends(get_db)
):
    """
    Get detailed information about a specific user.
    """
    try:
        user = db.query(User).filter(User.id_users == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        return {
            "ok": True,
            "data": {
                "id": user.id_users,
                "username": user.username,
                "email": user.email,
                "phone_number": user.phone_number,
                "full_name": user.full_name,
                "kredit": float(user.kredit or 0),
                "is_verified": user.is_verified,
                "watermark": user.watermark if hasattr(user, 'watermark') else True,
                "sponsor_watermark_id": user.sponsor_watermark_id if hasattr(user, 'sponsor_watermark_id') else None,
                "is_premium": user.is_premium if hasattr(user, 'is_premium') else False,
                "premium_activated_at": user.premium_activated_at.isoformat() if hasattr(user, 'premium_activated_at') and user.premium_activated_at else None,
                "role": user.role,
                "referral_code_id": user.referral_code_id,
                "referrals_for": user.referrals_for,
                "created_at": user.created_at.isoformat() if user.created_at else None,
                "updated_at": user.updated_at.isoformat() if hasattr(user, 'updated_at') and user.updated_at else None,
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception(f"Failed to get user {user_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/users/{user_id}")
async def update_user(
    user_id: int,
    email: Optional[str] = Query(None),
    phone_number: Optional[str] = Query(None),
    full_name: Optional[str] = Query(None),
    kredit: Optional[Decimal] = Query(None),
    password: Optional[str] = Query(None),
    watermark: Optional[bool] = Query(None),
    is_verified: Optional[bool] = Query(None),
    role: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """
    Update user information. Provide only the fields you want to update.
    Fields: email, phone_number, full_name, kredit, password, watermark, is_verified, role
    """
    try:
        user = db.query(User).filter(User.id_users == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Track what was updated
        updated_fields = []
        
        if email is not None:
            user.email = email
            updated_fields.append("email")
        
        if phone_number is not None:
            user.phone_number = phone_number
            updated_fields.append("phone_number")
        
        if full_name is not None:
            user.full_name = full_name
            updated_fields.append("full_name")
        
        if kredit is not None:
            user.kredit = kredit
            updated_fields.append("kredit")
        
        if password is not None:
            import bcrypt
            user.password = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
            updated_fields.append("password")
        
        if watermark is not None:
            if hasattr(user, 'watermark'):
                user.watermark = watermark
                updated_fields.append("watermark")
        
        if is_verified is not None:
            user.is_verified = is_verified
            updated_fields.append("is_verified")
        
        if role is not None and role in ["admin", "moderator", "creator", "user"]:
            user.role = role
            updated_fields.append("role")
        
        db.commit()
        db.refresh(user)
        
        return {
            "ok": True,
            "message": f"User updated successfully",
            "updated_fields": updated_fields,
            "data": {
                "id": user.id_users,
                "username": user.username,
                "email": user.email,
                "phone_number": user.phone_number,
                "full_name": user.full_name,
                "kredit": float(user.kredit or 0),
                "is_verified": user.is_verified,
                "role": user.role
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to update user {user_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    db: Session = Depends(get_db)
):
    """
    Delete a user and all their related data. Use with extreme caution!
    This will delete:
    - User account
    - Comics created by user
    - Transactions
    - Comments
    """
    try:
        user = db.query(User).filter(User.id_users == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        username = user.username or user.full_name or f"User_{user_id}"
        
        # Count related records before deletion
        comics_count = db.query(Comic).filter(Comic.user_id == user_id).count()
        
        # Delete user (cascading deletes will handle related records)
        db.delete(user)
        db.commit()
        
        return {
            "ok": True,
            "message": f"User '{username}' has been deleted",
            "data": {
                "user_id": user_id,
                "username": username,
                "related_comics_deleted": comics_count
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to delete user {user_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(
    user_id: int,
    new_password: Optional[str] = Query(None, description="New password. If not provided, a random one will be generated."),
    db: Session = Depends(get_db)
):
    """
    Reset user password. Either provide new_password or it will be auto-generated.
    """
    try:
        user = db.query(User).filter(User.id_users == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        import bcrypt
        import secrets
        
        # Use provided password or generate random one
        if new_password is None:
            new_password = secrets.token_urlsafe(12)
        
        user.password = bcrypt.hashpw(new_password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
        db.commit()
        
        return {
            "ok": True,
            "message": "Password reset successfully",
            "data": {
                "user_id": user_id,
                "username": user.username or user.full_name,
                "new_password": new_password,
                "note": "Share this password with the user securely"
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to reset password for user {user_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/users/{user_id}/set-kredit")
async def set_user_kredit(
    user_id: int,
    amount: Decimal = Query(..., description="Amount of kredits to set"),
    operation: str = Query("set", description="Operation: 'set' (replace), 'add' (increment), 'subtract' (decrement)"),
    db: Session = Depends(get_db)
):
    """
    Manage user kredit balance.
    operation: 'set' to replace, 'add' to add, 'subtract' to subtract
    """
    try:
        user = db.query(User).filter(User.id_users == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        old_kredit = user.kredit or Decimal("0")
        
        if operation == "set":
            user.kredit = amount
        elif operation == "add":
            user.kredit = (user.kredit or Decimal("0")) + amount
        elif operation == "subtract":
            user.kredit = (user.kredit or Decimal("0")) - amount
        else:
            raise HTTPException(status_code=400, detail="Invalid operation. Use 'set', 'add', or 'subtract'")
        
        # Ensure kredit doesn't go negative
        if user.kredit < 0:
            user.kredit = Decimal("0")
        
        db.commit()
        db.refresh(user)
        
        return {
            "ok": True,
            "message": f"Kredit {operation}ed successfully",
            "data": {
                "user_id": user_id,
                "username": user.username or user.full_name,
                "operation": operation,
                "old_kredit": float(old_kredit),
                "new_kredit": float(user.kredit or 0),
                "change": float(user.kredit - old_kredit)
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to set kredit for user {user_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/comics/{comic_id}/force-fail")
async def force_fail_comic(comic_id: int):
    """
    Force fail a stuck comic job. Useful for clearing stuck jobs in monitoring.
    """
    from app.core.database import get_session_local
    from app.models.comic import Comic
    
    SessionLocal = get_session_local()
    db = SessionLocal()
    
    try:
        comic = db.query(Comic).filter(Comic.id == comic_id).first()
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")
            
        previous_status = comic.draft_job_status
        comic.draft_job_status = "FAILED"
        
        db.commit()
        return {
            "success": True, 
            "message": f"Comic {comic_id} forced to FAILED status (was {previous_status})",
            "comic_id": comic_id,
            "previous_status": previous_status,
            "new_status": "FAILED"
        }
    except Exception as e:
        logger.exception(f"Failed to force fail comic {comic_id}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        db.close()


@router.delete("/comics/{comic_id}/delete")
async def delete_comic(
    comic_id: int,
    db: Session = Depends(get_db)
):
    """
    Delete a comic and its related records. Use with caution.
    Admin only.
    """
    from app.models.comic import Comic

    try:
        comic = db.query(Comic).filter(Comic.id == comic_id).first()
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")

        db.delete(comic)
        db.commit()
        return {
            "ok": True,
            "message": f"Comic {comic_id} deleted",
            "data": {
                "comic_id": comic_id,
                "panels_removed": 0  # Placeholder for compatibility
            }
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to delete comic {comic_id}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/comics/{comic_id}/delete-video")
async def delete_comic_video(
    comic_id: int,
    delete_gcs: bool = Query(True, description="Also delete video file from GCS"),
    db: Session = Depends(get_db)
):
    """
    Clear video URL from database for a comic and optionally delete from GCS.
    Allows regeneration of video with updated language/settings.
    Admin only.
    """
    from app.models.comic import Comic
    from google.cloud import storage
    import os
    
    try:
        comic = db.query(Comic).filter(Comic.id == comic_id).first()
        if not comic:
            raise HTTPException(status_code=404, detail="Comic not found")
        
        old_video_url = comic.preview_video_url
        if not old_video_url:
            raise HTTPException(status_code=400, detail="Comic has no video to delete")
        
        # Optionally delete from GCS
        deleted_gcs = False
        if delete_gcs:
            try:
                gcs_bucket = os.getenv("GCS_BUCKET_NAME", "mamastoria-storage")
                # Extract path from GCS URL: gs://bucket/path -> path
                if old_video_url.startswith("gs://"):
                    path = old_video_url.replace(f"gs://{gcs_bucket}/", "")
                else:
                    path = old_video_url.split(f"{gcs_bucket}/")[-1]
                
                storage_client = storage.Client()
                bucket = storage_client.bucket(gcs_bucket)
                blob = bucket.blob(path)
                blob.delete()
                deleted_gcs = True
                logger.info(f"Deleted video file from GCS: gs://{gcs_bucket}/{path}")
            except Exception as e:
                logger.warning(f"Failed to delete video from GCS: {str(e)}")
                # Continue anyway - clear DB record
        
        # Clear database record
        comic.preview_video_url = None
        comic.video_completed_at = None
        comic.video_started_at = None
        comic.video_retry_count = 0
        db.commit()
        
        return {
            "success": True,
            "message": f"Video deleted for Comic #{comic_id}",
            "comic_id": comic_id,
            "video_deleted": True,
            "gcs_deleted": deleted_gcs,
            "old_url": old_video_url
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(f"Failed to delete video for comic {comic_id}")
        raise HTTPException(status_code=500, detail=str(e))


# =============================
# DATABASE ADMIN (SAFE / WHITELISTED)
# =============================
ALLOWED_TABLE_PREVIEW = {
    "users": "id_users",
    "comics": "id",
    "comic_requests": "id",
}


@router.get("/db/tables")
async def list_tables(db: Session = Depends(get_db)):
    inspector = inspect(db.bind)
    return {"tables": inspector.get_table_names()}


@router.get("/db/preview/{table}")
async def preview_table(
    table: str,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db)
):
    if table not in ALLOWED_TABLE_PREVIEW:
        raise HTTPException(status_code=403, detail="Table not allowed")

    pk = ALLOWED_TABLE_PREVIEW[table]
    sql = text(f"SELECT * FROM {table} ORDER BY {pk} DESC LIMIT :limit")
    rows = db.execute(sql, {"limit": limit}).mappings().all()
    rows = [dict(r) for r in rows]
    return {"success": True, "table": table, "rows": rows, "count": len(rows)}


@router.post("/db/update/{table}/{pk_value}")
async def update_row(
    table: str,
    pk_value: int,
    payload: dict = Body(..., embed=True),
    db: Session = Depends(get_db)
):
    if table not in ALLOWED_TABLE_PREVIEW:
        raise HTTPException(status_code=403, detail="Table not allowed")

    pk = ALLOWED_TABLE_PREVIEW[table]
    if not payload:
        raise HTTPException(status_code=400, detail="Empty payload")

    # Build SET clause safely using parameters
    set_clauses = []
    params = {"pk_value": pk_value}
    for idx, (col, val) in enumerate(payload.items()):
        param_key = f"v{idx}"
        set_clauses.append(f"{col} = :{param_key}")
        params[param_key] = val

    set_sql = ", ".join(set_clauses)
    sql = text(f"UPDATE {table} SET {set_sql} WHERE {pk} = :pk_value")

    try:
        db.execute(sql, params)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("Failed to update row")
        raise HTTPException(status_code=500, detail=str(e))

    return {"success": True, "table": table, "pk": pk_value, "updated_fields": list(payload.keys())}


@router.delete("/db/delete/{table}/{pk_value}")
async def delete_row(
    table: str,
    pk_value: int,
    db: Session = Depends(get_db)
):
    if table not in ALLOWED_TABLE_PREVIEW:
        raise HTTPException(status_code=403, detail="Table not allowed")

    pk = ALLOWED_TABLE_PREVIEW[table]
    sql = text(f"DELETE FROM {table} WHERE {pk} = :pk_value")
    try:
        result = db.execute(sql, {"pk_value": pk_value})
        db.commit()
        return {"success": True, "table": table, "pk": pk_value, "deleted": result.rowcount}
    except Exception as e:
        db.rollback()
        logger.exception("Failed to delete row")
        raise HTTPException(status_code=500, detail=str(e))


# =============================
# STORAGE (GCS) ADMIN
# =============================
GCS_BUCKET = os.getenv("GCS_BUCKET_NAME", "mamastoria-storage")


@router.get("/storage/list")
async def list_storage_objects(
    prefix: str = Query("", description="Folder prefix"),
    limit: int = Query(50, ge=1, le=500)
):
    client = _get_storage_client()
    bucket = client.bucket(GCS_BUCKET)
    blobs = client.list_blobs(bucket, prefix=prefix, max_results=limit)

    items = []
    for b in blobs:
        items.append({
            "name": b.name,
            "size": b.size,
            "updated": b.updated.isoformat() if b.updated else None,
            "content_type": b.content_type,
            "public_url": b.public_url,
        })

    return {"success": True, "bucket": GCS_BUCKET, "count": len(items), "objects": items}


@router.delete("/storage/delete")
async def delete_storage_object(
    path: str = Query(..., description="Object path to delete")
):
    client = _get_storage_client()
    bucket = client.bucket(GCS_BUCKET)
    blob = bucket.blob(path)
    if not blob.exists():
        raise HTTPException(status_code=404, detail="Object not found")

    try:
        blob.delete()
        return {"success": True, "bucket": GCS_BUCKET, "path": path, "deleted": True}
    except Exception as e:
        logger.exception("Failed to delete object")
        raise HTTPException(status_code=500, detail=str(e))


# =============================
# INITIAL SETUP (NO AUTH) - ONE TIME USE
# =============================
@setup_router.post("/create-initial-admin")
async def create_initial_admin(
    phone_number: Optional[str] = Query(None, description="Phone number for admin"),
    username: Optional[str] = Query(None, description="Username for admin"),
    password: str = Query("admin123", description="Password for admin"),
    full_name: str = Query("Admin Dashboard", description="Admin's full name"),
    db: Session = Depends(get_db)
):
    """
    ONE-TIME setup endpoint to create initial admin user.
    NO AUTHENTICATION REQUIRED (use carefully, disable after first use).
    """
    import secrets
    from app.models.user import User
    from app.core.security import get_password_hash
    
    try:
        # Use phone_number as default if username not provided
        if not username and not phone_number:
            phone_number = "+6281234567890"
        
        # Check if admin already exists
        if username:
            existing = db.query(User).filter(User.username == username).first()
        else:
            existing = db.query(User).filter(User.phone_number == phone_number).first()
            
        if existing:
            # Update to admin role
            existing.role = "admin"
            existing.kredit = Decimal("999999.00")
            existing.is_verified = True
            # Update password if provided - IMPORTANT: use get_password_hash!
            password_hash = get_password_hash(password)
            existing.password = password_hash
            db.commit()
            return {
                "ok": True,
                "message": "User updated to admin role",
                "identifier": username or phone_number,
                "password": password,
                "note": "Use these credentials to login to dashboard"
            }
        
        # Hash password using correct method
        password_hash = get_password_hash(password)
        
        # Generate referral code
        referral_code = secrets.token_hex(4).upper()
        
        # Create new admin user
        new_user = User(
            phone_number=phone_number,
            username=username,
            password=password_hash,
            full_name=full_name,
            kredit=Decimal("999999.00"),
            is_verified=True,
            referral_code_id=referral_code,
            role="admin"
        )
        
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
        
        return {
            "ok": True,
            "message": "Admin user created successfully",
            "user_id": new_user.id_users,
            "identifier": username or phone_number,
            "password": password,
            "credits": "999999.00",
            "note": "Use these credentials to login to dashboard"
        }
    except Exception as e:
        db.rollback()
        logger.exception("Failed to create admin")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# USER ANALYTICS
# ============================================================

@router.get("/users", response_model=dict)
async def get_users_analytics(
    limit: int = Query(1000, le=10000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """
    Get all users with analytics data
    
    - **limit**: Number of users to return (max 10000)
    - **offset**: Pagination offset
    
    Returns users with their token balance, comics created, commissions, and withdrawals
    """
    try:
        # Query users with related data
        users_query = db.query(User).order_by(User.created_at.desc())
        total = users_query.count()
        users = users_query.offset(offset).limit(limit).all()
        
        users_data = []
        for user in users:
            # Count comics created
            comics_count = db.query(func.count(Comic.id)).filter(
                Comic.user_id == user.id_users
            ).scalar() or 0
            
            # Calculate commission earned from downloads of their comics
            # Money earned when OTHER users (not the creator) download their comics
            # Get all comics created by this user
            user_comics = db.query(Comic.id).filter(Comic.user_id == user.id_users).all()
            user_comic_ids = [str(comic[0]) for comic in user_comics] if user_comics else []
            
            # Calculate commission from credit transactions where:
            # 1. User received credit (type='credit')
            # 2. Description contains komisi (commission)
            # 3. From reading/downloading their own comics
            # 4. Excluding self-transactions (already excluded in comic_service.py)
            commission_earned = Decimal("0.00")
            if user_comic_ids:
                # Query transactions for commission from reads/downloads
                # These are credit transactions with reference_id pointing to comic_ids
                from app.models.subscription import Transaction as TransactionModel
                commission_transactions = db.query(func.sum(TransactionModel.amount)).filter(
                    TransactionModel.user_id == user.id_users,
                    TransactionModel.type == "credit",
                    TransactionModel.description.ilike('%komisi%'),
                    TransactionModel.reference_id.in_(user_comic_ids)
                ).scalar() or Decimal("0.00")
                commission_earned = commission_transactions
            
            # Calculate total withdrawn (from withdrawal records)
            total_withdrawn = Decimal("0.00")
            
            # Count referrals
            referral_count = db.query(func.count(Referral.id)).filter(
                Referral.referrer_id == user.id_users
            ).scalar() or 0
            
            users_data.append({
                "id": user.id_users,
                "username": user.username or user.full_name or f"User_{user.id_users}",
                "email": user.email or "",
                "phone": user.phone_number or "",
                "full_name": user.full_name or "",
                "kredit": float(user.kredit or 0),
                "total_comics_created": int(comics_count),
                "commission_earned": float(commission_earned),
                "total_withdrawn": float(total_withdrawn),
                "referral_count": int(referral_count),
                "created_at": user.created_at.isoformat() if user.created_at else None,
                "is_verified": user.is_verified or False,
                "watermark": user.watermark if hasattr(user, 'watermark') else True
            })
        
        return {
            "ok": True,
            "data": users_data,
            "pagination": {
                "total": total,
                "limit": limit,
                "offset": offset,
                "count": len(users_data)
            }
        }
        
    except Exception as e:
        logger.exception("Failed to get users analytics: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


# ============ SPONSOR WATERMARK MANAGEMENT ============

@router.post("/sponsor-watermarks/upload-logo", response_model=dict)
async def upload_sponsor_logo(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    Upload sponsor logo image to GCS (Admin only)
    
    - Supported formats: PNG, JPG, JPEG, SVG
    - Max size: 5MB
    - Returns public URL and GCS path
    """
    try:
        # Validate file type
        allowed_types = {'image/png', 'image/jpeg', 'image/jpg', 'image/svg+xml'}
        file_type = file.content_type or mimetypes.guess_type(file.filename)[0]
        
        if file_type not in allowed_types:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid file type. Allowed: PNG, JPG, SVG. Got: {file_type}"
            )
        
        # Read file content
        content = await file.read()
        if len(content) > 5 * 1024 * 1024:  # 5MB
            raise HTTPException(
                status_code=413,
                detail="File size exceeds 5MB limit"
            )
        
        # Generate filename
        import uuid
        file_extension = file.filename.split('.')[-1].lower()
        logo_filename = f"sponsor_logos/{uuid.uuid4()}.{file_extension}"
        
        # Upload to Google Cloud Storage
        storage_service = GoogleStorageService()
        await file.seek(0)
        content = await file.read()
        
        # Upload file
        blob = storage_service.bucket.blob(logo_filename)
        blob.upload_from_string(
            content,
            content_type=file_type
        )
        
        # Make public
        blob.make_public()
        logo_url = blob.public_url
        
        logger.info(
            f"Sponsor logo uploaded by admin {current_user.email}. "
            f"URL: {logo_url}, Path: {logo_filename}"
        )
        
        return {
            "ok": True,
            "message": "Logo uploaded successfully",
            "data": {
                "logo_url": logo_url,
                "logo_path": logo_filename,
                "file_size": len(content),
                "file_type": file_type
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error uploading sponsor logo: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to upload logo: {str(e)}"
        )


@router.post("/sponsor-watermarks", response_model=dict)
async def create_sponsor_watermark(
    sponsor_name: str = Body(..., embed=True),
    sponsor_code: str = Body(..., embed=True),
    logo_url: str = Body(..., embed=True),
    logo_path: str = Body(..., embed=True),
    description: Optional[str] = Body(None, embed=True),
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    Create a new sponsor watermark (Admin only)
    
    - sponsor_name: Display name (e.g., "Bank XYZ", "Telkom")
    - sponsor_code: Unique code (e.g., "bank_xyz")
    - logo_url: Public URL of logo image
    - logo_path: Path in GCS storage
    - description: Optional description
    
    Returns:
    - created_sponsor: Full sponsor object
    """
    try:
        # Check if sponsor code already exists
        existing = db.query(SponsorWatermark).filter(
            SponsorWatermark.sponsor_code == sponsor_code
        ).first()
        
        if existing:
            raise HTTPException(
                status_code=400,
                detail=f"Sponsor with code '{sponsor_code}' already exists"
            )
        
        # Create sponsor
        sponsor = SponsorWatermark(
            sponsor_name=sponsor_name,
            sponsor_code=sponsor_code,
            logo_url=logo_url,
            logo_path=logo_path,
            description=description,
            is_active=True,
            created_by=current_user.email or f"admin_{current_user.id_users}"
        )
        
        db.add(sponsor)
        db.commit()
        db.refresh(sponsor)
        
        logger.info(
            f"New sponsor watermark created: {sponsor.sponsor_name} ({sponsor.sponsor_code}) "
            f"by admin {current_user.email}"
        )
        
        return {
            "ok": True,
            "message": f"Sponsor '{sponsor_name}' created successfully",
            "data": {
                "created_sponsor": sponsor.to_dict()
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating sponsor watermark: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sponsor-watermarks", response_model=dict)
async def list_sponsor_watermarks(
    is_active: Optional[bool] = Query(None),
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    List all sponsor watermarks (Admin only)
    
    - is_active: Filter by status (True/False/None for all)
    
    Returns:
    - sponsors: List of sponsor watermarks
    """
    try:
        query = db.query(SponsorWatermark)
        
        if is_active is not None:
            query = query.filter(SponsorWatermark.is_active == is_active)
        
        sponsors = query.order_by(SponsorWatermark.created_at.desc()).all()
        sponsor_list = [sponsor.to_dict() for sponsor in sponsors]
        
        return {
            "ok": True,
            "data": {
                "sponsors": sponsor_list,
                "total": len(sponsor_list)
            }
        }
        
    except Exception as e:
        logger.error(f"Error fetching sponsor watermarks: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/sponsor-watermarks/{sponsor_id}", response_model=dict)
async def update_sponsor_watermark(
    sponsor_id: int,
    sponsor_name: Optional[str] = Body(None, embed=True),
    description: Optional[str] = Body(None, embed=True),
    is_active: Optional[bool] = Body(None, embed=True),
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    Update sponsor watermark (Admin only)
    
    - sponsor_id: Sponsor to update
    - sponsor_name: Optional new name
    - description: Optional new description
    - is_active: Optional status change
    
    Returns:
    - updated_sponsor: Updated sponsor object
    """
    try:
        sponsor = db.query(SponsorWatermark).filter(
            SponsorWatermark.id_sponsor == sponsor_id
        ).first()
        
        if not sponsor:
            raise HTTPException(status_code=404, detail="Sponsor not found")
        
        # Update fields
        if sponsor_name is not None:
            sponsor.sponsor_name = sponsor_name
        if description is not None:
            sponsor.description = description
        if is_active is not None:
            sponsor.is_active = is_active
        
        sponsor.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(sponsor)
        
        logger.info(
            f"Sponsor watermark updated: {sponsor.sponsor_name} (ID {sponsor_id}) "
            f"by admin {current_user.email}"
        )
        
        return {
            "ok": True,
            "message": f"Sponsor '{sponsor.sponsor_name}' updated successfully",
            "data": {
                "updated_sponsor": sponsor.to_dict()
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating sponsor watermark: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/sponsor-watermarks/{sponsor_id}", response_model=dict)
async def delete_sponsor_watermark(
    sponsor_id: int,
    current_user: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """
    Delete sponsor watermark (Admin only)
    
    - Sets is_active=False instead of actual deletion (soft delete)
    
    Returns:
    - message: Success message
    - affected_users: Count of users using this sponsor
    """
    try:
        sponsor = db.query(SponsorWatermark).filter(
            SponsorWatermark.id_sponsor == sponsor_id
        ).first()
        
        if not sponsor:
            raise HTTPException(status_code=404, detail="Sponsor not found")
        
        # Count users using this sponsor
        affected_users_count = db.query(User).filter(
            User.sponsor_watermark_id == sponsor_id
        ).count()
        
        # Soft delete (deactivate)
        sponsor.is_active = False
        sponsor.updated_at = datetime.utcnow()
        
        # Clear sponsor from users using it
        db.query(User).filter(
            User.sponsor_watermark_id == sponsor_id
        ).update({User.sponsor_watermark_id: None})
        
        db.commit()
        
        logger.info(
            f"Sponsor watermark deactivated: {sponsor.sponsor_name} (ID {sponsor_id}) "
            f"by admin {current_user.email}. Affected {affected_users_count} users."
        )
        
        return {
            "ok": True,
            "message": f"Sponsor '{sponsor.sponsor_name}' has been deactivated. "
                       f"{affected_users_count} users were reverted to default watermark.",
            "data": {
                "deactivated_sponsor_id": sponsor_id,
                "affected_users": affected_users_count
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting sponsor watermark: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

