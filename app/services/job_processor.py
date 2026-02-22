"""
Job Processor Service
Database-driven job queue for reliable comic generation

This service ensures ALL comics are generated successfully by:
1. Polling database for pending jobs
2. Processing jobs in order (by ID ascending)
3. Automatic retry on failure
4. Locking to prevent race conditions
"""

import logging
import os
import time
import uuid
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, text
from concurrent.futures import ThreadPoolExecutor, as_completed

from app.models.comic import Comic
from app.models.comic_panel import ComicPanel

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

# Add verbose logging handler if not already added
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    formatter = logging.Formatter('[%(asctime)s] %(name)s - %(levelname)s - %(message)s')
    handler.setFormatter(formatter)
    logger.addHandler(handler)

# Configuration
JOB_CONFIG = {
    "script": {
        "max_parallel": 4,
        "lock_timeout_minutes": 10,
    },
    "image": {
        "max_parallel": 2,  # Reduced from 4 to 2 to avoid Vertex quota exhaustion
        "lock_timeout_minutes": 20,
        "part_start_delay_seconds": float(os.getenv("IMAGE_PART_START_DELAY_SECONDS", "3")),
    },
    "video": {
        "max_parallel": 1,  # Only 1 video at a time for stability
        "lock_timeout_minutes": 30,
    }
}


def generate_worker_id(prefix: str) -> str:
    """Generate unique worker ID"""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def is_lock_expired(locked_at: datetime, timeout_minutes: int) -> bool:
    """Check if a lock has expired"""
    if not locked_at:
        return True
    expiry = locked_at + timedelta(minutes=timeout_minutes)
    return datetime.now() > expiry


# =============================================================================
# SCRIPT JOBS PROCESSOR
# =============================================================================

def get_pending_script_jobs(db: Session, limit: int = 4) -> List[Comic]:
    """
    Get comics that need script generation/retry
    
    Conditions:
    - Status = PENDING or SCRIPT_FAILED or SCRIPT_READY with 0 panels
    - Not locked OR lock expired
    
    IMPORTANT: Include SCRIPT_READY with 0 panels for auto-retry
    This handles cases where script generated but panels never created
    """
    timeout = JOB_CONFIG["script"]["lock_timeout_minutes"]
    lock_expiry = datetime.now() - timedelta(minutes=timeout)
    
    # Get PENDING, SCRIPT_FAILED, and NULL status
    jobs = db.query(Comic).filter(
        and_(
            or_(
                Comic.draft_job_status == 'PENDING',
                Comic.draft_job_status == 'SCRIPT_FAILED',
                Comic.draft_job_status.is_(None)
            ),
            or_(
                Comic.locked_by.is_(None),
                Comic.locked_at < lock_expiry
            )
        )
    ).order_by(Comic.id.asc()).limit(limit).with_for_update().all()
    
    # ADDITIONAL: Get SCRIPT_READY comics with 0 panels (incomplete generation)
    # These were stuck because panels weren't created despite script being ready
    from app.models.comic_panel import ComicPanel
    script_ready_no_panels = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'SCRIPT_READY',
            ~db.query(ComicPanel).filter(ComicPanel.comic_id == Comic.id).exists(),
            or_(
                Comic.locked_by.is_(None),
                Comic.locked_at < lock_expiry
            )
        )
    ).order_by(Comic.id.asc()).limit(limit).with_for_update().all()
    
    if script_ready_no_panels:
        logger.info(f"[script-jobs] Found {len(script_ready_no_panels)} SCRIPT_READY comics with 0 panels - will retry")
        for comic in script_ready_no_panels:
            logger.info(f"[script-jobs]   Comic #{comic.id}: will reset to PENDING for panel regeneration")
            # Reset to PENDING to regenerate script + panels
            comic.draft_job_status = 'PENDING'
            comic.script_retry_count = (comic.script_retry_count or 0) + 1
            comic.last_error_message = "Auto-retry: SCRIPT_READY but 0 panels detected"
            comic.locked_by = None
            comic.locked_at = None
        db.commit()
    
    # Combine all jobs (PENDING + SCRIPT_FAILED + NULL + newly-reset SCRIPT_READY)
    all_jobs = jobs + [c for c in script_ready_no_panels if c not in jobs]
    
    return all_jobs[:limit]


def process_script_jobs(db: Session) -> Dict[str, Any]:
    """
    Process pending script generation jobs
    
    Returns:
        Dict with processed, success, failed counts
    """
    worker_id = generate_worker_id("script")
    limit = JOB_CONFIG["script"]["max_parallel"]
    
    logger.info(f"[{worker_id}] ========== STARTING SCRIPT JOB PROCESSING ==========")
    logger.info(f"[{worker_id}] Max parallel jobs: {limit}")
    
    # Get pending jobs
    logger.debug(f"[{worker_id}] Querying database for pending jobs...")
    jobs = get_pending_script_jobs(db, limit)
    logger.info(f"[{worker_id}] Found {len(jobs) if jobs else 0} pending jobs")
    
    if not jobs:
        logger.info(f"[{worker_id}] No pending script jobs found - exiting")
        return {"processed": 0, "success": 0, "failed": 0}

    # Pre-lock jobs to prevent race conditions
    logger.debug(f"[{worker_id}] Pre-locking {len(jobs)} jobs...")
    for comic in jobs:
        comic.locked_by = worker_id
        comic.locked_at = datetime.now()
    db.commit()
    logger.debug(f"[{worker_id}] Jobs locked successfully")
    
    results = {"processed": 0, "success": 0, "failed": 0, "jobs": []}
    
    for comic in jobs:
        job_result = {"comic_id": comic.id, "status": "pending"}
        
        try:
            logger.info(f"[{worker_id}] *** Processing comic #{comic.id} ***")
            logger.debug(f"[{worker_id}] Story idea: {comic.story_idea[:50]}...")
            logger.debug(f"[{worker_id}] Style: {comic.style}, Genres: {comic.genre}")
            
            # Update status to processing (already locked in pre-lock)
            comic.draft_job_status = 'GENERATING_SCRIPT'
            comic.script_started_at = datetime.now()
            db.commit()
            logger.debug(f"[{worker_id}] Comic #{comic.id} status set to GENERATING_SCRIPT")
            
            logger.info(f"[{worker_id}] Starting script generation for comic #{comic.id}...")
            
            # Import core and generate script
            import sys
            from pathlib import Path
            ROOT_DIR = Path(__file__).resolve().parent.parent.parent
            if str(ROOT_DIR) not in sys.path:
                sys.path.append(str(ROOT_DIR))
            
            import core
            
            # Get style and genre info
            logger.debug(f"[{worker_id}] Loading style and genre information...")
            from app.models.master_data import Style
            style = db.query(Style).filter(Style.id == int(comic.style or 1)).first()
            style_id_str = comic.style or "1"
            genre_ids = comic.genre if isinstance(comic.genre, list) else ["1"]
            logger.debug(f"[{worker_id}] Style ID: {style_id_str}, Genre IDs: {genre_ids}")

            # Map DB values to core style/nuance keys for consistency
            try:
                from app.models.master_data import Style, Genre
                logger.debug(f"[{worker_id}] Mapping style and genres...")

                style_name = None
                if str(style_id_str).isdigit() and str(style_id_str) not in core.COMIC_STYLES:
                    style_row = db.query(Style).filter(Style.id == int(style_id_str)).first()
                    style_name = style_row.name if style_row else None
                else:
                    style_name = str(style_id_str)

                genre_names: List[str] = []
                numeric_genres = [int(g) for g in genre_ids if str(g).isdigit()]
                if numeric_genres:
                    genre_rows = db.query(Genre).filter(Genre.id.in_(numeric_genres)).all()
                    genre_names = [g.name for g in genre_rows]
                else:
                    genre_names = [str(g) for g in genre_ids]

                mapped_style_id = core.map_style_id(style_id_str, style_name)
                mapped_genres = core.map_nuance_ids(
                    nuance_ids=[str(g) for g in genre_ids],
                    nuance_names=genre_names,
                )
                logger.debug(f"[{worker_id}] Mapped style: {mapped_style_id}, genres: {mapped_genres}")
            except Exception as e:
                logger.error(f"[{worker_id}] Error mapping style/genre: {e}")
                mapped_style_id = str(style_id_str or "1")
                mapped_genres = [str(g) for g in genre_ids]
            
            # Generate script
            logger.info(f"[{worker_id}] === CALLING core.make_two_part_script() ===")
            logger.info(f"[{worker_id}] Story: {comic.story_idea}")
            logger.info(f"[{worker_id}] Style: {mapped_style_id}")
            logger.info(f"[{worker_id}] Genres: {mapped_genres}")
            logger.info(f"[{worker_id}] Language: {comic.language}")
            
            logger.info(f"[{worker_id}] Calling core.make_two_part_script()...")
            try:
                script = core.make_two_part_script(
                    comic.story_idea or "A short comic story",
                    mapped_style_id,
                    mapped_genres,
                    language=comic.language or 'en'
                )
                logger.info(f"[{worker_id}] Script generation completed!")
                logger.debug(f"[{worker_id}] Script keys: {script.keys() if isinstance(script, dict) else 'not a dict'}")
            except ValueError as ve:
                # Validation error from core (panel count, structure issues)
                logger.error(f"[{worker_id}] Validation error during script generation: {ve}")
                raise ValueError(f"Script validation failed: {ve}") from ve
            except Exception as gen_error:
                # Other generation errors (API errors, timeouts, etc)
                logger.error(f"[{worker_id}] Script generation error: {gen_error}")
                raise
            
            # Clear existing panels
            logger.debug(f"[{worker_id}] Clearing existing panels...")
            db.query(ComicPanel).filter(ComicPanel.comic_id == comic.id).delete()
            
            # Save script as draft panels
            panel_counter = 0
            parts = script.get("parts", [])
            logger.info(f"[{worker_id}] Found {len(parts)} parts in script")
            
            for part_idx, part in enumerate(parts):
                if not part or not isinstance(part, dict):
                    logger.debug(f"[{worker_id}] Skipping invalid part {part_idx}")
                    continue
                part_no = int(part.get("part_no", 0))
                if part_no not in (1, 2):
                    logger.debug(f"[{worker_id}] Skipping part with invalid part_no: {part_no}")
                    continue
                    
                panels_script = part.get("panels", [])
                logger.debug(f"[{worker_id}] Part {part_no} has {len(panels_script)} panels")
                
                for i, panel_data in enumerate(panels_script):
                    # CRITICAL FIX: Ensure panel data is never empty
                    panel_context = panel_data.get("panel_context") or panel_data.get("description") or ""
                    narration = panel_data.get("narration") or ""
                    dialogues = panel_data.get("dialogues", [])
                    
                    # Validate: At least ONE field must have content
                    if not panel_context and not narration and not dialogues:
                        logger.warning(f"[{worker_id}] Panel {part_no}-{i+1} has NO CONTENT! Using fallback...")
                        # FIX: Use language-appropriate fallback (default to English)
                        if comic.language == 'id':
                            panel_context = f"Panel {i+1} dari bagian {part_no}"
                            narration = "Cerita berlanjut..."
                        else:  # Default to English for all other cases
                            panel_context = f"Panel {i+1} from part {part_no}"
                            narration = "Story continues..."
                    
                    # Log what we're saving for debugging
                    logger.debug(f"[{worker_id}] Saving Panel {part_no}-{i+1}:")
                    logger.debug(f"  - panel_context: {panel_context[:50]}...")
                    logger.debug(f"  - narration: {narration[:50]}...")
                    logger.debug(f"  - dialogues: {dialogues}")
                    
                    panel = ComicPanel(
                        comic_id=comic.id,
                        page_number=part_no,
                        panel_number=i + 1,
                        image_url=None,
                        description=panel_context,
                        page_description=panel_context,
                        narration=narration,
                        page_narration=narration,
                        dialogues=dialogues,
                        instruksi_visual=panel_data.get("instruksi_visual"),
                        instruksi_render_teks=panel_data.get("instruksi_render_teks"),
                    )
                    db.add(panel)
                    panel_counter += 1
            
            logger.info(f"[{worker_id}] Created {panel_counter} panels total")

            if panel_counter == 0:
                raise ValueError("Script generation produced 0 panels. The AI response might be empty or malformed.")
            
            # Extract metadata
            global_data = script.get("global", {})
            ai_title = (global_data.get("comic_title") or script.get("suggested_title") or "").strip()
            ai_synopsis = (global_data.get("synopsis") or global_data.get("summary") or "").strip()
            
            # Map additional metadata
            comic.theme = global_data.get("theme")
            comic.mood = global_data.get("mood")
            
            # Handle keywords (ensure list)
            raw_keywords = global_data.get("keywords")
            if isinstance(raw_keywords, str):
                comic.keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()]
            elif isinstance(raw_keywords, list):
                comic.keywords = raw_keywords
            else:
                comic.keywords = []
            
            # Update comic
            comic.draft_job_status = 'SCRIPT_READY'
            comic.script_completed_at = datetime.now()
            comic.script_retry_count = 0  # Reset on success
            comic.last_error_message = None  # Clear previous errors
            comic.last_error_at = None
            comic.locked_by = None
            comic.locked_at = None
            comic.title = ai_title or (comic.story_idea[:100] if comic.story_idea else "Untitled")
            
            # Ensure synopsis/summary is populated
            if ai_synopsis:
                comic.synopsis = ai_synopsis
                comic.summary = ai_synopsis
            else:
                # Fallback: Use story idea if AI didn't generate a synopsis
                preview_text = (comic.story_idea or "")[:500]
                if not comic.synopsis:
                    comic.synopsis = preview_text
                if not comic.summary:
                    comic.summary = preview_text

            
            db.commit()
            logger.info(f"[{worker_id}] Database committed for comic #{comic.id}")
            
            results["success"] += 1
            job_result["status"] = "success"
            job_result["panels"] = panel_counter
            
            logger.info(f"[{worker_id}] ✓ Comic #{comic.id} script generated successfully ({panel_counter} panels)")
            logger.info(f"[{worker_id}] Status: {comic.draft_job_status}")
            
        except Exception as e:
            logger.error(f"[{worker_id}] ✗ Script generation FAILED for comic #{comic.id}")
            logger.exception(f"[{worker_id}] Exception details: {e}")
            
            # CRITICAL FIX: Set fallback title even on failure to prevent NULL title errors
            # This ensures frontend always has a title to display
            if not comic.title:
                fallback_title = (comic.story_idea[:80] if comic.story_idea else "Untitled Comic").strip()
                comic.title = fallback_title
                logger.info(f"[{worker_id}] Set fallback title for comic #{comic.id}: '{fallback_title}'")
            
            # Set fallback synopsis/summary if missing
            if not comic.synopsis and comic.story_idea:
                comic.synopsis = comic.story_idea[:500]
            if not comic.summary and comic.story_idea:
                comic.summary = comic.story_idea[:500]
            
            # Update failure status
            comic.draft_job_status = 'SCRIPT_FAILED'
            comic.script_retry_count = (comic.script_retry_count or 0) + 1
            
            detailed_error = str(e)
            # If it's a traceback, we might want even more detail, but for now str(e) from core is good
            comic.last_error_message = detailed_error[:1000]
            comic.last_error_at = datetime.now()
            comic.locked_by = None
            comic.locked_at = None
            
            # GenerateLog disabled
            # try:
            #     gen_log = GenerateLog(
            #         id_comic=comic.id,
            #         eror_log=detailed_error
            #     )
            #     db.add(gen_log)
            # except Exception as log_err:
            #     logger.error(f"[{worker_id}] Failed to save generate_log: {log_err}")
                
            db.commit()
            
            results["failed"] += 1
            job_result["status"] = "failed"
            job_result["error"] = str(e)[:200]

        
        results["processed"] += 1
        results["jobs"].append(job_result)
    
    logger.info(f"[{worker_id}] ========== SCRIPT PROCESSING COMPLETE ==========")
    logger.info(f"[{worker_id}] Results: {results['processed']} processed, {results['success']} success, {results['failed']} failed")
    return results


# =============================================================================
# IMAGE JOBS PROCESSOR
# =============================================================================

def get_pending_image_jobs(db: Session, limit: int = 4) -> List[Comic]:
    """
    Get comics that need image generation
    
    Conditions:
    - Status = SCRIPT_READY (normal flow) OR PENDING with panels but no images (retry case)
    - No cover image yet (cover_url is NULL)
    - Not locked OR lock expired
    
    **IMPORTANT FIX**: Also handles PENDING from admin retry (analyze_failure_point returns PENDING now)
    """
    timeout = JOB_CONFIG["image"]["lock_timeout_minutes"]
    lock_expiry = datetime.now() - timedelta(minutes=timeout)
    
    # Get SCRIPT_READY comics (normal flow)
    script_ready_jobs = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'SCRIPT_READY',
            Comic.cover_url.is_(None),
            or_(
                Comic.locked_by.is_(None),
                Comic.locked_at < lock_expiry
            )
        )
    ).order_by(Comic.id.asc()).limit(limit).with_for_update().all()
    
    # Get PENDING comics (retry case - will filter manually below)
    pending_jobs = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'PENDING',
            Comic.cover_url.is_(None),
            or_(
                Comic.locked_by.is_(None),
                Comic.locked_at < lock_expiry
            )
        )
    ).order_by(Comic.id.asc()).limit(limit).with_for_update().all()
    
    # Filter PENDING to only those with panels (admin retry for image failure)
    pending_with_panels = []
    for comic in pending_jobs:
        panel_count = db.query(ComicPanel).filter(ComicPanel.comic_id == comic.id).count()
        if panel_count > 0:
            pending_with_panels.append(comic)
    
    # Combine both lists, ensuring we don't exceed limit
    jobs = (script_ready_jobs + pending_with_panels)[:limit]
    
    return jobs


def process_image_jobs(db: Session) -> Dict[str, Any]:
    """
    Process pending image generation jobs
    """
    worker_id = generate_worker_id("image")
    limit = JOB_CONFIG["image"]["max_parallel"]
    
    logger.info(f"[{worker_id}] Starting image job processing (max {limit})...")
    
    jobs = get_pending_image_jobs(db, limit)
    
    if not jobs:
        logger.info(f"[{worker_id}] No pending image jobs found")
        return {"processed": 0, "success": 0, "failed": 0}

    # Pre-lock jobs
    for comic in jobs:
        comic.locked_by = worker_id
        comic.locked_at = datetime.now()
    db.commit()
    
    results = {"processed": 0, "success": 0, "failed": 0, "jobs": []}
    
    for comic in jobs:
        job_result = {"comic_id": comic.id, "status": "pending"}
        
        try:
            # Update status (already locked)
            comic.draft_job_status = 'RENDERING'
            comic.render_started_at = datetime.now()
            db.commit()
            
            logger.info(f"[{worker_id}] Rendering images for comic #{comic.id}")
            
            # Import core
            import sys
            from pathlib import Path
            ROOT_DIR = Path(__file__).resolve().parent.parent.parent
            if str(ROOT_DIR) not in sys.path:
                sys.path.append(str(ROOT_DIR))
            
            import core
            
            # Get panels from DB to build script
            panels = db.query(ComicPanel).filter(
                ComicPanel.comic_id == comic.id
            ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
            
            # Validate panels - check for invalid data (including negative numbers)
            valid_panels = []
            has_invalid = False
            for p in panels:
                if not p.panel_number or p.panel_number < 1 or p.panel_number > 9:
                    has_invalid = True
                    logger.warning(f"[{worker_id}] Comic #{comic.id} has invalid panel_number: {p.panel_number}")
                elif p.page_number not in (1, 2):
                    has_invalid = True
                    logger.warning(f"[{worker_id}] Comic #{comic.id} has invalid page_number: {p.page_number}")
                else:
                    valid_panels.append(p)
            
            if has_invalid or len(valid_panels) < 9:  # Need at least 9 panels (minimum 1 part)
                logger.warning(f"[{worker_id}] Comic #{comic.id} has invalid panels ({len(valid_panels)} valid, has_invalid={has_invalid}). Deleting and regenerating script...")
                
                # Delete all corrupt panels
                db.query(ComicPanel).filter(ComicPanel.comic_id == comic.id).delete()
                
                # Reset to PENDING to regenerate script
                comic.draft_job_status = 'PENDING'
                comic.locked_by = None
                comic.locked_at = None
                db.commit()
                
                results["failed"] += 1
                job_result["status"] = "reset"
                job_result["error"] = f"Invalid panels deleted, reset to PENDING for script regen"
                results["processed"] += 1
                results["jobs"].append(job_result)
                continue
            
            panels = valid_panels
            
            # Load style and genre info for prompt construction
            style_id_str = comic.style or "1"
            genre_ids = comic.genre if isinstance(comic.genre, list) else ["1"]
            
            # Map DB values to core style/nuance keys
            try:
                from app.models.master_data import Style, Genre
                
                style_name = None
                if str(style_id_str).isdigit() and str(style_id_str) not in core.COMIC_STYLES:
                    style_row = db.query(Style).filter(Style.id == int(style_id_str)).first()
                    style_name = style_row.name if style_row else None
                else:
                    style_name = str(style_id_str)

                genre_names: List[str] = []
                numeric_genres = [int(g) for g in genre_ids if str(g).isdigit()]
                if numeric_genres:
                    genre_rows = db.query(Genre).filter(Genre.id.in_(numeric_genres)).all()
                    genre_names = [g.name for g in genre_rows]
                else:
                    genre_names = [str(g) for g in genre_ids]

                mapped_style_id = core.map_style_id(style_id_str, style_name)
                mapped_genres = core.map_nuance_ids(
                    nuance_ids=[str(g) for g in genre_ids],
                    nuance_names=genre_names,
                )
            except Exception as e:
                logger.warning(f"[{worker_id}] Error mapping style/genre in image job: {e}")
                mapped_style_id = str(style_id_str or "1")
                mapped_genres = [str(g) for g in genre_ids]

            # Build script structure for core.render_part_payload
            script = {
                "global": {
                    "comic_title": comic.title or "Untitled Comic",
                    "style": { "style_id": mapped_style_id },
                    "nuances": { "selected_ids": mapped_genres },
                    "story_idea_context": comic.story_idea
                },
                "parts": []
            }
            
            # Group panels by page/part
            part1_panels = [p for p in panels if p.page_number == 1]
            part2_panels = [p for p in panels if p.page_number == 2]
            
            for part_no, part_panels in [(1, part1_panels), (2, part2_panels)]:
                part_data = {
                    "part_no": part_no,
                    "panels": []
                }
                for p in part_panels:
                    part_data["panels"].append({
                        "panel_no": p.panel_number,
                        "panel_title": "",
                        "panel_context": p.description or p.page_description,
                        "narration": p.narration or p.page_narration,
                        "dialogues": p.dialogues or [],
                        "instruksi_visual": p.instruksi_visual,
                        "instruksi_render_teks": p.instruksi_render_teks,
                    })
                script["parts"].append(part_data)
            
            # Render both parts SEQUENTIALLY
            all_panel_urls = []
            
            logger.info(f"[{worker_id}] Starting sequential rendering for comic #{comic.id}")
            
            # Render Part 1
            logger.info(f"[{worker_id}] Rendering Part 1 for comic #{comic.id}")
            part1_result = core.render_part_payload(
                script=script,
                part_no=1,
                job_id=str(comic.id),
                style=comic.style
            )
            logger.info(f"[{worker_id}] Part 1 completed for comic #{comic.id}")
            
            # Save Part 1 panels
            panel_urls_1 = part1_result.get("panel_urls", [])
            for i, url in enumerate(panel_urls_1):
                if url and i < len(part1_panels):
                    part1_panels[i].image_url = url
                    all_panel_urls.append(url)
            
            # Render Part 2
            logger.info(f"[{worker_id}] Rendering Part 2 for comic #{comic.id}")
            part2_result = core.render_part_payload(
                script=script,
                part_no=2,
                job_id=str(comic.id),
                style=comic.style
            )
            logger.info(f"[{worker_id}] Part 2 completed for comic #{comic.id}")
            
            # Save Part 2 panels
            panel_urls_2 = part2_result.get("panel_urls", [])
            for i, url in enumerate(panel_urls_2):
                if url and i < len(part2_panels):
                    part2_panels[i].image_url = url
                    all_panel_urls.append(url)
            
            logger.info(f"[{worker_id}] Sequential rendering complete for comic #{comic.id}")
            
            db.commit()
            
            # Update comic
            comic.render_completed_at = datetime.now()
            comic.clipping_started_at = datetime.now()
            comic.clipping_completed_at = datetime.now()
            # MANUAL MODE: Set to COMPLETED immediately (skip auto-video)
            comic.draft_job_status = 'COMPLETED' 
            comic.image_retry_count = 0  # Reset on success
            comic.last_error_message = None  # Clear previous errors
            comic.last_error_at = None
            comic.locked_by = None
            comic.locked_at = None
            
            # Set cover from first panel
            if all_panel_urls:
                comic.cover_url = all_panel_urls[0]

            # DISABLE AUTO-QUEUE for video (Manual Trigger Only)
            # if len(all_panel_urls) >= 18 and comic.preview_video_url is None:
            #     try:
            #         from app.services.video_queue import queue_video_generation
            #
            #         panels_for_video = db.query(ComicPanel).filter(
            #             ComicPanel.comic_id == comic.id,
            #             ComicPanel.image_url.isnot(None)
            #         ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
            #
            #         panels_data = [{
            #             "image_url": p.image_url,
            #             "narration": p.narration or p.page_narration or "",
            #             "dialogue": p.dialogues or [],
            #             "description": p.description or p.page_description or ""
            #         } for p in panels_for_video]
            #
            #         task_name = queue_video_generation(
            #             comic.id,
            #             panels_data,
            #             user_id=comic.user_id
            #         )

            #         if task_name:
            #             logger.info(
            #                 f"[{worker_id}] Auto-queued video for comic #{comic.id}: {task_name}"
            #             )
            #         else:
            #             logger.warning(
            #                 f"[{worker_id}] Auto-queue video failed for comic #{comic.id}"
            #             )
            #     except Exception as e:
            #         logger.warning(f"[{worker_id}] Auto-queue video error for comic #{comic.id}: {e}")

            db.commit()
            
            results["success"] += 1
            job_result["status"] = "success"
            job_result["panels"] = len(all_panel_urls)
            
            logger.info(f"[{worker_id}] Comic #{comic.id} images rendered ({len(all_panel_urls)} panels)")
            
        except Exception as e:
            logger.error(f"[{worker_id}] Image generation failed for comic #{comic.id}: {e}")
            import traceback
            traceback.print_exc()
            
            # Update failure status - go back to SCRIPT_READY for retry
            comic.draft_job_status = 'SCRIPT_READY'
            comic.image_retry_count = (comic.image_retry_count or 0) + 1
            
            detailed_error = str(e)
            comic.last_error_message = detailed_error[:1000]
            comic.last_error_at = datetime.now()
            comic.locked_by = None
            comic.locked_at = None
            
            # GenerateLog disabled
            # try:
            #     gen_log = GenerateLog(
            #         id_comic=comic.id,
            #         eror_log=detailed_error
            #     )
            #     db.add(gen_log)
            # except Exception as log_err:
            #     logger.error(f"[{worker_id}] Failed to save generate_log: {log_err}")

            db.commit()
            
            results["failed"] += 1
            job_result["status"] = "failed"
            job_result["error"] = str(e)[:200]
        
        results["processed"] += 1
        results["jobs"].append(job_result)
    
    logger.info(f"[{worker_id}] Image processing complete: {results['success']} success, {results['failed']} failed")
    return results


# =============================================================================
# VIDEO JOBS PROCESSOR
# =============================================================================

def get_pending_video_jobs(db: Session, limit: int = 1) -> List[Comic]:
    """
    Get comics that need video generation
    
    Conditions:
    - Status = PROCESSING (images done, waiting for video)
    - cover_url is NOT NULL (images exist)
    - preview_video_url is NULL (video not generated)
    - Not locked OR lock expired
    """
    timeout = JOB_CONFIG["video"]["lock_timeout_minutes"]
    lock_expiry = datetime.now() - timedelta(minutes=timeout)
    
    # Enforce global concurrency limit for videos (async tasks)
    busy_count = db.query(Comic).filter(
        Comic.draft_job_status == 'PROCESSING',
        Comic.locked_by.isnot(None),
        Comic.locked_at >= lock_expiry
    ).count()
    
    if busy_count >= limit:
        logger.info(f"Video queue full ({busy_count} active >= limit {limit}), skipping pickup")
        return []
    
    jobs = db.query(Comic).filter(
        and_(
            Comic.draft_job_status == 'PROCESSING',
            Comic.cover_url.isnot(None),
            Comic.preview_video_url.is_(None),
            or_(
                Comic.locked_by.is_(None),
                Comic.locked_at < lock_expiry
            )
        )
    ).order_by(Comic.id.asc()).limit(limit).with_for_update().all()
    
    return jobs


def process_video_jobs(db: Session) -> Dict[str, Any]:
    """
    Process pending video generation jobs
    Only 1 at a time for stability
    """
    worker_id = generate_worker_id("video")
    limit = JOB_CONFIG["video"]["max_parallel"]  # Always 1
    
    logger.info(f"[{worker_id}] Starting video job processing (max {limit})...")
    
    jobs = get_pending_video_jobs(db, limit)
    
    if not jobs:
        logger.info(f"[{worker_id}] No pending video jobs found")
        return {"processed": 0, "success": 0, "failed": 0}

    # Pre-lock jobs
    for comic in jobs:
        comic.locked_by = worker_id
        comic.locked_at = datetime.now()
    db.commit()
    
    results = {"processed": 0, "success": 0, "failed": 0, "jobs": []}
    
    for comic in jobs:
        job_result = {"comic_id": comic.id, "status": "pending"}
        
        try:
            # Update status
            comic.video_started_at = datetime.now()
            db.commit()
            
            logger.info(f"[{worker_id}] Generating video for comic #{comic.id}")
            
            # Get all panels
            panels = db.query(ComicPanel).filter(
                ComicPanel.comic_id == comic.id,
                ComicPanel.image_url.isnot(None)
            ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
            
            if not panels:
                raise Exception("No panels with images found")
            
            # Build panels data for video generation
            panels_data = [{
                "image_url": p.image_url,
                "narration": p.narration or p.page_narration or "",
                "dialogue": p.dialogues or [],
                "description": p.description or p.page_description or ""
            } for p in panels]
            
            # Import video generation
            import sys
            from pathlib import Path
            ROOT_DIR = Path(__file__).resolve().parent.parent.parent
            if str(ROOT_DIR) not in sys.path:
                sys.path.append(str(ROOT_DIR))
            
            # Try to use video generation module
            try:
                from app.services.video_generation import generate_video_from_panels
                video_url = generate_video_from_panels(comic.id, panels_data)
            except ImportError:
                # Fallback: queue to video worker
                from app.services.video_queue import queue_video_generation
                
                # Determine language - use comic.language if available and non-empty, otherwise default to English
                video_language = comic.language if (hasattr(comic, 'language') and comic.language) else 'en'
                task_name = queue_video_generation(comic.id, panels_data, comic.user_id, language=video_language)
                
                if task_name:
                    logger.info(f"[{worker_id}] Video queued to worker for comic #{comic.id} (language={video_language})")
                    # Keep status as PROCESSING and KEEP LOCKED to enforce concurrency limit
                    # It will be unlocked by timeout (30m) or when worker updates status to COMPLETED
                    db.commit()
                    
                    results["processed"] += 1
                    job_result["status"] = "queued"
                    job_result["task"] = task_name
                    results["jobs"].append(job_result)
                    continue
                else:
                    raise Exception("Failed to queue video generation")
            
            # If we got video_url directly
            comic.preview_video_url = video_url
            comic.video_completed_at = datetime.now()
            comic.draft_job_status = 'COMPLETED'
            comic.render_completed_at = datetime.now()
            comic.image_retry_count = 0  # Reset on success
            comic.last_error_message = None  # Clear previous errors on success
            comic.last_error_at = None
            comic.locked_by = None
            comic.locked_at = None
            db.commit()
            
            results["success"] += 1
            job_result["status"] = "success"
            job_result["video_url"] = video_url[:100] if video_url else None
            
            logger.info(f"[{worker_id}] Comic #{comic.id} video generated successfully")
            
        except Exception as e:
            logger.error(f"[{worker_id}] Video generation failed for comic #{comic.id}: {e}")
            import traceback
            traceback.print_exc()
            
            # Update failure status
            comic.draft_job_status = 'PROCESSING'  # Keep it in processing to allow retry
            comic.video_retry_count = (comic.video_retry_count or 0) + 1
            
            detailed_error = str(e)
            comic.last_error_message = detailed_error[:1000]
            comic.last_error_at = datetime.now()
            comic.locked_by = None
            comic.locked_at = None
            
            # GenerateLog disabled
            # try:
            #     gen_log = GenerateLog(
            #         id_comic=comic.id,
            #         eror_log=detailed_error
            #     )
            #     db.add(gen_log)
            # except Exception as log_err:
            #     logger.error(f"[{worker_id}] Failed to save generate_log: {log_err}")

            db.commit()
            
            results["failed"] += 1
            job_result["status"] = "failed"
            job_result["error"] = str(e)[:200]
        
        results["processed"] += 1
        results["jobs"].append(job_result)
    
    logger.info(f"[{worker_id}] Video processing complete: {results['success']} success, {results['failed']} failed")
    return results


# =============================================================================
# COMBINED PROCESSOR (for single endpoint trigger)
# =============================================================================

def process_all_jobs(db: Session) -> Dict[str, Any]:
    """
    Process all types of jobs in one call
    Includes automatic recovery of failed jobs and timeout detection
    """
    # First, detect timeout stuck videos
    timeout_results = detect_timeout_stuck_videos(db, timeout_minutes=30)
    
    # Then recover any failed jobs
    from app.services.failed_job_recovery import process_failed_job_recovery
    
    results = {
        "timeout_detection": timeout_results,  # NEW: Detect stuck video tasks
        "recovery": process_failed_job_recovery(db),  # Auto-recover FAILED comics
        "script": process_script_jobs(db),
        "image": process_image_jobs(db),
        "video": process_video_jobs(db),
    }
    
    return results


def detect_timeout_stuck_videos(db: Session, timeout_minutes: int = 30) -> Dict[str, Any]:
    """
    Detect and mark video generation tasks stuck for longer than timeout_minutes
    
    Returns:
        Dict with list of stuck comics and count
    """
    timeout_threshold = datetime.now() - timedelta(minutes=timeout_minutes)
    
    # Find comics with video_started_at but no video_completed_at AND started > 30 minutes ago
    stuck_comics = db.query(Comic).filter(
        and_(
            Comic.video_started_at.isnot(None),
            Comic.video_completed_at.is_(None),
            Comic.video_started_at < timeout_threshold
        )
    ).all()
    
    results = {
        "stuck_count": len(stuck_comics),
        "timeout_minutes": timeout_minutes,
        "stuck_comics": []
    }
    
    for comic in stuck_comics:
        elapsed_seconds = (datetime.now() - comic.video_started_at).total_seconds()
        
        # Only mark as timeout if no error message already set
        if not comic.last_error_message:
            comic.last_error_message = f"Video generation timeout: stuck for {int(elapsed_seconds/60)} minutes"
            comic.last_error_at = datetime.now()
            
            logger.warning(
                f"[TIMEOUT DETECTION] Comic #{comic.id} stuck for {int(elapsed_seconds/60)} minutes. "
                f"Started at {comic.video_started_at}, now {datetime.now()}"
            )
            
            results["stuck_comics"].append({
                "comic_id": comic.id,
                "user_id": comic.user_id,
                "started_at": comic.video_started_at.isoformat(),
                "elapsed_seconds": elapsed_seconds,
                "error_message": comic.last_error_message
            })
    
    if stuck_comics:
        db.commit()
        logger.error(f"[TIMEOUT DETECTION] Detected {len(stuck_comics)} stuck video generation tasks")
    
    return results


def get_job_queue_status(db: Session) -> Dict[str, Any]:
    """
    Get overall job queue status for monitoring
    """
    # Count by status
    pending_scripts = db.query(Comic).filter(
        or_(
            Comic.draft_job_status == 'PENDING',
            Comic.draft_job_status == 'SCRIPT_FAILED',
            Comic.draft_job_status.is_(None)
        )
    ).count()
    
    pending_images = db.query(Comic).filter(
        Comic.draft_job_status == 'SCRIPT_READY',
        Comic.cover_url.is_(None)
    ).count()
    
    pending_videos = db.query(Comic).filter(
        Comic.draft_job_status == 'PROCESSING',
        Comic.cover_url.isnot(None),
        Comic.preview_video_url.is_(None)
    ).count()
    
    completed = db.query(Comic).filter(
        Comic.draft_job_status == 'COMPLETED'
    ).count()
    
    # Count locked (in progress)
    locked = db.query(Comic).filter(
        Comic.locked_by.isnot(None)
    ).count()
    
    return {
        "queue": {
            "pending_scripts": pending_scripts,
            "pending_images": pending_images,
            "pending_videos": pending_videos,
            "in_progress": locked,
            "completed": completed,
        },
        "total_pending": pending_scripts + pending_images + pending_videos,
    }
