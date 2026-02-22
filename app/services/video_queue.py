"""
Video Queue Service
Handles queueing video generation jobs to Cloud Tasks with failover support
"""

import os
import json
import logging
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)

# Cloud Tasks settings
# Priority: GCP_PROJECT -> GOOGLE_CLOUD_PROJECT -> default
PROJECT_ID = os.getenv("GCP_PROJECT", os.getenv("GOOGLE_CLOUD_PROJECT", "nanobananacomic-482111"))
LOCATION = os.getenv("GCP_REGION", "us-central1")

# Dual-engine failover configuration
QUEUE_NAME_PRIMARY = os.getenv("VIDEO_QUEUE_NAME_PRIMARY", "video-generation-queue")
QUEUE_NAME_SECONDARY = os.getenv("VIDEO_QUEUE_NAME_SECONDARY", "video-generation-queue-backup")

VIDEO_WORKER_URL_PRIMARY = os.getenv(
    "VIDEO_WORKER_URL_PRIMARY", 
    "https://video-worker-us-1089713441636.us-central1.run.app/generate"
)
VIDEO_WORKER_URL_SECONDARY = os.getenv(
    "VIDEO_WORKER_URL_SECONDARY",
    "https://video-worker-us-1089713441636.us-central1.run.app/generate"
)

FAILOVER_ENABLED = os.getenv("FAILOVER_ENABLED", "true").lower() == "true"
FAILOVER_TIMEOUT_SECONDS = int(os.getenv("FAILOVER_TIMEOUT_SECONDS", "30"))

# Legacy fallback for single queue/URL configs
VIDEO_WORKER_URL = os.getenv(
    "VIDEO_WORKER_URL", 
    VIDEO_WORKER_URL_PRIMARY  # Use primary as fallback
)
QUEUE_NAME = os.getenv("VIDEO_QUEUE_NAME", QUEUE_NAME_PRIMARY)  # Use primary as fallback

SERVICE_ACCOUNT_EMAIL = os.getenv(
    "CLOUD_TASKS_SA", 
    f"cloud-tasks-invoker@{PROJECT_ID}.iam.gserviceaccount.com"
)

# Callback URL for worker to report failures (for webhook-based failover)
BACKEND_BASE_URL = os.getenv(
    "BACKEND_BASE_URL",
    "https://nanobanana-backend-1089713441636-490446117210.us-central1.run.app"
)
WORKER_FAILURE_CALLBACK_URL = f"{BACKEND_BASE_URL}/api/v1/worker/comics/{{comic_id}}/worker-failure"


def queue_video_generation_with_failover(
    comic_id: int, 
    panels_data: List[Dict[str, Any]], 
    user_id: Optional[int] = None,
    language: str = "id"
) -> Tuple[Optional[str], str]:
    """
    Queue a video generation job to Cloud Tasks with primary->secondary failover.
    
    Args:
        comic_id: ID of the comic to generate video for
        panels_data: List of panel data with image URLs and narration
        user_id: Optional user ID for tracking which user's video is being processed
        language: 'en' for English, 'id' for Indonesian (default)
    
    Returns:
        Tuple of (task_name, engine_used) where engine_used is "primary" or "secondary"
    """
    try:
        from google.cloud import tasks_v2
        
        client = tasks_v2.CloudTasksClient()
        payload = {
            "comic_id": comic_id,
            "user_id": user_id,
            "panels": panels_data,
            "language": language,
            "callback_url": WORKER_FAILURE_CALLBACK_URL.format(comic_id=comic_id)
        }
        
        # Try primary engine first
        if FAILOVER_ENABLED:
            logger.info(f"[Failover] Attempting PRIMARY queue: {QUEUE_NAME_PRIMARY}, URL: {VIDEO_WORKER_URL_PRIMARY}")
            result = _attempt_queue_on_engine(
                client, 
                comic_id, 
                payload, 
                QUEUE_NAME_PRIMARY, 
                VIDEO_WORKER_URL_PRIMARY,
                "primary"
            )
            
            if result[0] is not None:
                return result  # Primary succeeded
            
            # Primary failed, try secondary
            logger.warning(f"[Failover] PRIMARY failed for comic {comic_id}, attempting SECONDARY queue: {QUEUE_NAME_SECONDARY}, URL: {VIDEO_WORKER_URL_SECONDARY}")
            result = _attempt_queue_on_engine(
                client,
                comic_id,
                payload,
                QUEUE_NAME_SECONDARY,
                VIDEO_WORKER_URL_SECONDARY,
                "secondary"
            )
            
            if result[0] is not None:
                logger.warning(f"[Failover] SECONDARY succeeded for comic {comic_id} after PRIMARY failure")
                return result
            
            # Both failed
            logger.error(f"[Failover] Both PRIMARY and SECONDARY queues failed for comic {comic_id}")
            return (None, "both_failed")
        else:
            # Failover disabled, use single queue/URL
            logger.info(f"[NoFailover] Using single queue: {QUEUE_NAME}, URL: {VIDEO_WORKER_URL}")
            result = _attempt_queue_on_engine(
                client,
                comic_id,
                payload,
                QUEUE_NAME,
                VIDEO_WORKER_URL,
                "primary"
            )
            return result
            
    except ImportError:
        logger.error("google-cloud-tasks not installed. Install with: pip install google-cloud-tasks")
        return (None, "import_error")
    except Exception as e:
        logger.exception(f"Failover queueing failed for comic {comic_id}: {e}")
        return (None, "exception")


def _attempt_queue_on_engine(
    client: Any,
    comic_id: int,
    payload: Dict[str, Any],
    queue_name: str,
    worker_url: str,
    engine_label: str
) -> Tuple[Optional[str], str]:
    """
    Attempt to queue a job on a specific engine (primary or secondary).
    
    Returns:
        Tuple of (task_name, engine_label) or (None, engine_label) if failed
    """
    try:
        parent = client.queue_path(PROJECT_ID, LOCATION, queue_name)
        logger.debug(f"[{engine_label}] Targeting queue path: {parent}")
        
        from google.cloud import tasks_v2
        task = {
            "http_request": {
                "http_method": tasks_v2.HttpMethod.POST,
                "url": worker_url,
                "headers": {
                    "Content-Type": "application/json"
                },
                "body": json.dumps(payload).encode(),
                "oidc_token": {
                    "service_account_email": SERVICE_ACCOUNT_EMAIL,
                    "audience": worker_url
                }
            }
        }
        
        response = client.create_task(parent=parent, task=task)
        task_name = response.name
        logger.info(f"[{engine_label}] Created task for comic {comic_id}: {task_name}")
        return (task_name, engine_label)
        
    except Exception as e:
        logger.exception(f"[{engine_label}] Failed to queue on {engine_label} engine: {e}")
        import traceback
        logger.error(f"[{engine_label}] Full traceback: {traceback.format_exc()}")
        return (None, engine_label)


def queue_video_generation(
    comic_id: int, 
    panels_data: List[Dict[str, Any]], 
    user_id: Optional[int] = None, 
    language: str = "id"
) -> Optional[str]:
    """
    Legacy wrapper for queue_video_generation_with_failover.
    Returns only the task name for backward compatibility.
    
    Args:
        comic_id: ID of the comic to generate video for
        panels_data: List of panel data with image URLs and narration
        user_id: Optional user ID for tracking which user's video is being processed
        language: 'en' for English, 'id' for Indonesian (default)
    
    Returns:
        Task name if successful, None otherwise
    """
    task_name, engine = queue_video_generation_with_failover(comic_id, panels_data, user_id, language)
    return task_name


def get_task_status(task_name: str) -> Optional[Dict[str, Any]]:
    """
    Get the status of a Cloud Task.
    
    Args:
        task_name: Full task name from queue_video_generation
    
    Returns:
        Task info dict if found, None otherwise
    """
    try:
        from google.cloud import tasks_v2
        
        client = tasks_v2.CloudTasksClient()
        
        try:
            task = client.get_task(name=task_name)
            return {
                "name": task.name,
                "create_time": task.create_time.isoformat() if task.create_time else None,
                "schedule_time": task.schedule_time.isoformat() if task.schedule_time else None,
                "dispatch_count": task.dispatch_count,
                "response_count": task.response_count
            }
        except Exception as e:
            # Task might have been completed and deleted
            logger.info(f"Task not found (may be completed): {task_name}")
            return None
            
    except ImportError:
        logger.error("google-cloud-tasks not installed")
        return None
    except Exception as e:
        logger.exception(f"Failed to get task status: {e}")
        return None


def requeue_to_secondary(
    comic_id: int,
    panels_data: List[Dict[str, Any]],
    user_id: Optional[int] = None,
    failure_reason: str = "primary_worker_failed"
) -> Optional[str]:
    """
    Requeue a job from primary to secondary queue after primary worker failure.
    Called by worker failure callback endpoint.
    
    Args:
        comic_id: ID of the comic
        panels_data: List of panel data
        user_id: Optional user ID
        failure_reason: Reason for requeue (logged)
    
    Returns:
        Task name if successful, None otherwise
    """
    try:
        from google.cloud import tasks_v2
        
        client = tasks_v2.CloudTasksClient()
        
        logger.info(f"[Webhook-Requeue] Requeuing comic {comic_id} from PRIMARY to SECONDARY queue. Reason: {failure_reason}")
        
        # Build payload with failure reason and callback URL
        payload = {
            "comic_id": comic_id,
            "user_id": user_id,
            "panels": panels_data,
            "retry_from_primary": True,
            "failure_reason": failure_reason,
            "callback_url": WORKER_FAILURE_CALLBACK_URL.format(comic_id=comic_id)
        }
        
        task_name, engine = _attempt_queue_on_engine(
            client,
            comic_id,
            payload,
            QUEUE_NAME_SECONDARY,
            VIDEO_WORKER_URL_SECONDARY,
            "secondary_webhook"
        )
        
        if task_name:
            logger.warning(f"[Webhook-Requeue] Successfully requeued comic {comic_id} to secondary: {task_name}")
        else:
            logger.error(f"[Webhook-Requeue] Failed to requeue comic {comic_id} to secondary queue")
        
        return task_name
        
    except Exception as e:
        logger.exception(f"[Webhook-Requeue] Requeue to secondary failed for comic {comic_id}: {e}")
        return None


# Fallback: Direct video generation (no queue)
def generate_video_directly(comic_id: int, panels_data: List[Dict[str, Any]], language: str = "id") -> Optional[str]:
    """
    Generate video directly without Cloud Tasks (fallback).
    This runs in the same process and may block.
    
    Use this only if Cloud Tasks is unavailable.
    
    Args:
        comic_id: ID of the comic
        panels_data: Panel data
        language: 'en' for English, 'id' for Indonesian (default)
    """
    try:
        import sys
        from pathlib import Path
        
        ROOT_DIR = Path(__file__).resolve().parent.parent.parent
        if str(ROOT_DIR) not in sys.path:
            sys.path.append(str(ROOT_DIR))
        
        import video_generator
        
        logger.info(f"Generating video directly for comic {comic_id} (language={language})...")
        
        video_url = video_generator.generate_video_for_comic(
            comic_id=comic_id,
            panels=panels_data,
            upload_to_gcs=True,
            language=language
        )
        
        return video_url
        
    except Exception as e:
        logger.exception(f"Direct video generation failed: {e}")
        return None
