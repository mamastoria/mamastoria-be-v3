"""
Timeout Monitor Service
Detects and handles comics stuck in rendering or processing
Prevents deadlocks caused by Gemini API timeouts or network issues
"""

import logging
from datetime import datetime, timedelta
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_

from app.models.comic import Comic
from app.models.comic_panel import ComicPanel

logger = logging.getLogger(__name__)

# Configuration
TIMEOUT_CONFIG = {
    "rendering_timeout_seconds": 300,  # 5 minutes max per image render (not 15!)
    "rendering_alert_seconds": 120,    # Alert after 2 minutes
    "processing_timeout_seconds": 600,  # 10 minutes max for video generation
    "script_timeout_seconds": 300,     # 5 minutes max for script generation
    "auto_fail_minutes": 30,           # Auto-fail if stuck > 30 min
    "check_interval_seconds": 60,      # Check every minute
}


def get_stuck_comics(db: Session) -> Dict[str, List[Comic]]:
    """
    Find comics stuck in processing
    
    Returns:
        {
            "stuck_rendering": [comics stuck > 2 min],
            "stuck_processing": [comics stuck > 10 min],
            "stuck_scripts": [comics stuck > 5 min],
            "critical": [comics stuck > 30 min - ready to fail]
        }
    """
    now = datetime.now()
    stuck_comics = {
        "stuck_rendering": [],
        "stuck_processing": [],
        "stuck_scripts": [],
        "critical": []
    }
    
    # Check RENDERING state
    rendering_alert = now - timedelta(seconds=TIMEOUT_CONFIG["rendering_alert_seconds"])
    rendering_timeout = now - timedelta(seconds=TIMEOUT_CONFIG["rendering_timeout_seconds"])
    critical_timeout = now - timedelta(minutes=TIMEOUT_CONFIG["auto_fail_minutes"])
    
    # Comics stuck in RENDERING
    rendering_comics = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'RENDERING',
            Comic.render_started_at.isnot(None),
            Comic.render_started_at < rendering_alert
        )
    ).order_by(Comic.render_started_at.asc()).all()
    
    for comic in rendering_comics:
        elapsed = (now - comic.render_started_at).total_seconds()
        
        if comic.render_started_at < critical_timeout:
            stuck_comics["critical"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "rendering",
                "severity": "CRITICAL",
                "recommendation": "Auto-fail and retry"
            })
        else:
            stuck_comics["stuck_rendering"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "rendering",
                "severity": "HIGH" if elapsed > TIMEOUT_CONFIG["rendering_timeout_seconds"] else "MEDIUM"
            })
    
    # Check PROCESSING state (video)
    processing_timeout = now - timedelta(seconds=TIMEOUT_CONFIG["processing_timeout_seconds"])
    processing_critical = now - timedelta(minutes=TIMEOUT_CONFIG["auto_fail_minutes"])
    
    processing_comics = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'PROCESSING',
            Comic.video_started_at.isnot(None),
            Comic.video_started_at < processing_timeout
        )
    ).order_by(Comic.video_started_at.asc()).all()
    
    for comic in processing_comics:
        elapsed = (now - comic.video_started_at).total_seconds()
        
        if comic.video_started_at < processing_critical:
            stuck_comics["critical"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "video_processing",
                "severity": "CRITICAL"
            })
        else:
            stuck_comics["stuck_processing"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "video_processing"
            })
    
    # Check GENERATING_SCRIPT state
    script_timeout = now - timedelta(seconds=TIMEOUT_CONFIG["script_timeout_seconds"])
    script_critical = now - timedelta(minutes=TIMEOUT_CONFIG["auto_fail_minutes"])
    
    script_comics = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'GENERATING_SCRIPT',
            Comic.script_started_at.isnot(None),
            Comic.script_started_at < script_timeout
        )
    ).order_by(Comic.script_started_at.asc()).all()
    
    for comic in script_comics:
        elapsed = (now - comic.script_started_at).total_seconds()
        
        if comic.script_started_at < script_critical:
            stuck_comics["critical"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "script_generation",
                "severity": "CRITICAL"
            })
        else:
            stuck_comics["stuck_scripts"].append({
                "comic": comic,
                "elapsed_seconds": elapsed,
                "stage": "script_generation"
            })
    
    return stuck_comics


def alert_stuck_comics(db: Session, stuck_comics: Dict) -> Dict[str, int]:
    """
    Alert stuck comics and optionally auto-fail critical ones
    
    Returns count of each action taken
    """
    results = {
        "alerted": 0,
        "auto_failed": 0,
        "auto_unlocked": 0,
        "errors": 0
    }
    
    now = datetime.now()
    
    # Alert rendering timeouts
    for item in stuck_comics["stuck_rendering"]:
        comic = item["comic"]
        elapsed_min = item["elapsed_seconds"] / 60
        
        if item["severity"] == "HIGH":
            logger.warning(
                f"⚠️  ALERT: Comic #{comic.id} stuck rendering for {elapsed_min:.1f} minutes! "
                f"Started at {comic.render_started_at}"
            )
            results["alerted"] += 1
    
    # Alert processing (video) timeouts
    for item in stuck_comics["stuck_processing"]:
        comic = item["comic"]
        elapsed_min = item["elapsed_seconds"] / 60
        
        logger.warning(
            f"⚠️  ALERT: Comic #{comic.id} stuck processing (video) for {elapsed_min:.1f} minutes! "
            f"Started at {comic.video_started_at}"
        )
        results["alerted"] += 1
    
    # Auto-fail critical ones
    for item in stuck_comics["critical"]:
        comic = item["comic"]
        elapsed_min = item["elapsed_seconds"] / 60
        
        try:
            logger.error(
                f"🔴 CRITICAL: Comic #{comic.id} auto-failing! "
                f"Stuck in {item['stage']} for {elapsed_min:.1f} minutes"
            )
            
            # Set to FAILED
            comic.draft_job_status = 'FAILED'
            comic.locked_by = None
            comic.locked_at = None
            comic.last_error_message = (
                f"[AUTO-FAIL] Stuck {item['stage']} for {elapsed_min:.0f}+ minutes "
                f"(timeout: {TIMEOUT_CONFIG['auto_fail_minutes']} min)"
            )
            comic.last_error_at = now
            
            db.commit()
            results["auto_failed"] += 1
            
        except Exception as e:
            logger.error(f"Failed to auto-fail comic #{comic.id}: {e}")
            results["errors"] += 1
    
    # Unlock old locks (prevent deadlocks)
    lock_timeout = now - timedelta(minutes=60)  # 1 hour
    old_locks = db.query(Comic).filter(
        and_(
            Comic.locked_by.isnot(None),
            Comic.locked_at.isnot(None),
            Comic.locked_at < lock_timeout
        )
    ).all()
    
    for comic in old_locks:
        try:
            logger.warning(f"🔓 Unlocking Comic #{comic.id} - lock expired at {comic.locked_at}")
            comic.locked_by = None
            comic.locked_at = None
            db.commit()
            results["auto_unlocked"] += 1
        except Exception as e:
            logger.error(f"Failed to unlock comic #{comic.id}: {e}")
            results["errors"] += 1
    
    return results


async def monitor_stuck_comics_loop(db: Session, run_once: bool = False):
    """
    Background task - continuously monitor for stuck comics
    
    Args:
        db: Database session
        run_once: If True, run once and exit. If False, run in loop.
    """
    import asyncio
    
    logger.info("🔍 Timeout monitor started")
    
    while True:
        try:
            stuck = get_stuck_comics(db)
            
            # Log summary
            total_stuck = (
                len(stuck["stuck_rendering"]) +
                len(stuck["stuck_processing"]) +
                len(stuck["stuck_scripts"]) +
                len(stuck["critical"])
            )
            
            if total_stuck > 0:
                logger.info(
                    f"📊 Timeout monitor summary: "
                    f"{len(stuck['stuck_rendering'])} rendering, "
                    f"{len(stuck['stuck_processing'])} processing, "
                    f"{len(stuck['stuck_scripts'])} script, "
                    f"{len(stuck['critical'])} CRITICAL"
                )
            
            # Alert and auto-fail
            results = alert_stuck_comics(db, stuck)
            
            if results["alerted"] > 0 or results["auto_failed"] > 0:
                logger.info(
                    f"✅ Timeout monitor actions: "
                    f"alerted={results['alerted']}, "
                    f"auto_failed={results['auto_failed']}, "
                    f"auto_unlocked={results['auto_unlocked']}"
                )
            
            if run_once:
                break
            
            # Wait before next check
            await asyncio.sleep(TIMEOUT_CONFIG["check_interval_seconds"])
            
        except Exception as e:
            logger.error(f"❌ Timeout monitor error: {e}", exc_info=True)
            
            if run_once:
                break
            
            await asyncio.sleep(TIMEOUT_CONFIG["check_interval_seconds"])


def get_timeout_status_report(db: Session) -> Dict[str, Any]:
    """
    Get a detailed report of current timeout status
    Useful for dashboards/monitoring
    """
    stuck = get_stuck_comics(db)
    
    report = {
        "timestamp": datetime.now().isoformat(),
        "status": {
            "rendering_timeout_minutes": TIMEOUT_CONFIG["rendering_timeout_seconds"] / 60,
            "video_timeout_minutes": TIMEOUT_CONFIG["processing_timeout_seconds"] / 60,
            "script_timeout_minutes": TIMEOUT_CONFIG["script_timeout_seconds"] / 60,
            "auto_fail_minutes": TIMEOUT_CONFIG["auto_fail_minutes"]
        },
        "stuck_comics": {
            "rendering": [
                {
                    "comic_id": item["comic"].id,
                    "elapsed_minutes": round(item["elapsed_seconds"] / 60, 1),
                    "started_at": item["comic"].render_started_at.isoformat(),
                    "severity": item.get("severity", "MEDIUM")
                }
                for item in stuck["stuck_rendering"]
            ],
            "processing": [
                {
                    "comic_id": item["comic"].id,
                    "elapsed_minutes": round(item["elapsed_seconds"] / 60, 1),
                    "started_at": item["comic"].video_started_at.isoformat()
                }
                for item in stuck["stuck_processing"]
            ],
            "scripts": [
                {
                    "comic_id": item["comic"].id,
                    "elapsed_minutes": round(item["elapsed_seconds"] / 60, 1),
                    "started_at": item["comic"].script_started_at.isoformat()
                }
                for item in stuck["stuck_scripts"]
            ],
            "critical": [
                {
                    "comic_id": item["comic"].id,
                    "stage": item["stage"],
                    "elapsed_minutes": round(item["elapsed_seconds"] / 60, 1)
                }
                for item in stuck["critical"]
            ]
        },
        "summary": {
            "total_stuck": len(stuck["stuck_rendering"]) + len(stuck["stuck_processing"]) + len(stuck["stuck_scripts"]),
            "total_critical": len(stuck["critical"])
        }
    }
    
    return report