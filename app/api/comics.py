"""
Comics API endpoints
Comic CRUD operations, draft generation, publishing
"""
import os
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, BackgroundTasks, Response
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, cast
from sqlalchemy.dialects.postgresql import JSONB
import logging
from typing import Optional, List, Dict
from pydantic import BaseModel, Field
from datetime import datetime, timedelta

from app.core.database import get_db
from app.core.dependencies import get_current_user, get_optional_user
from app.models.user import User
from app.models.comic import Comic, ComicRegenerateHistory
from app.models.master_data import Genre
from decimal import Decimal
from app.schemas.comic import (
    CreateStoryIdea,
    UpdateSummary,
    UpdateCharacter,
    UpdateBackgrounds,
    PublishComic,
    ComicListItem,
    ComicDetail,
    ComicWithPanels,
    DraftStatus,
    UpdateStatus
)
from app.services.comic_service import ComicService
from app.utils.pagination import paginate, get_pagination_params
from app.utils.responses import paginated_response
from app.utils.language_detector import detect_language_with_explanation

# Constants
VIDEO_REGENERATION_COST = Decimal("5.00")
ALLOWED_VIDEO_LANGUAGES = {"en", "id"}

router = APIRouter()
logger = logging.getLogger(__name__)


# Pydantic schemas for regenerate endpoint
class RegenerateVideoRequest(BaseModel):
    """Request schema for video regeneration"""
    narrator_language: str = Field(..., description="Target narrator language: 'en' or 'id'")


@router.get("/comics", response_model=dict)
async def list_comics(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    genre: Optional[str] = None,
    style: Optional[str] = None,
    q: Optional[str] = None,  # Changed from 'search' to 'q'
    user_id: Optional[int] = None,
    creator: Optional[str] = None,  # Search by creator name or username
    sort_by: Optional[str] = Query(None, regex="^(newest|popularity)$"),
    db: Session = Depends(get_db)
):
    """
    List all published comics with pagination
    
    - **page**: Page number (default: 1)
    - **per_page**: Items per page (default: 20, max: 100)
    - **genre**: Filter by genre name
    - **style**: Filter by style name
    - **q**: Search query in title, synopsis, and tags
    - **user_id**: Filter by creator user ID (published comics only)
    - **creator**: Search by creator name or username
    - **sort_by**: Sort order - 'newest' (default) or 'popularity' (by total_likes + total_views)
    """
    from app.models.user import User
    
    # Base query - only published comics (exclude soft-deleted)
    query = db.query(Comic).filter(
        Comic.title.isnot(None),
        Comic.cover_url.isnot(None),
        Comic.is_private == False, # Only public comics
        Comic.deleted_at.is_(None)  # Exclude soft-deleted
    )
    
    # Apply filters
    if genre:
        raw_genres = [item.strip() for item in genre.split(",") if item.strip()]
        genre_names = []
        genre_ids = [int(item) for item in raw_genres if item.isdigit()]
        genre_id_strings = [str(item) for item in genre_ids]

        if genre_ids:
            genre_rows = db.query(Genre).filter(Genre.id.in_(genre_ids)).all()
            genre_names.extend([row.name for row in genre_rows])

        for item in raw_genres:
            if not item.isdigit():
                genre_names.append(item)

        genre_filters = []
        if genre_names:
            genre_filters.extend(
                [cast(Comic.genre, JSONB).contains([name]) for name in genre_names]
            )
        if genre_id_strings:
            genre_filters.extend(
                [cast(Comic.genre, JSONB).contains([gid]) for gid in genre_id_strings]
            )

        if genre_filters:
            query = query.filter(or_(*genre_filters))
    
    if style:
        query = query.filter(Comic.style == style)

    if user_id:
        query = query.filter(Comic.user_id == user_id)
    
    # Search by creator name or username
    if creator:
        search_creator = f"%{creator}%"
        query = query.join(User, Comic.user_id == User.id_users).filter(
            or_(
                User.full_name.ilike(search_creator),
                User.username.ilike(search_creator),
                User.email.ilike(search_creator)
            )
        )

    if q:
        search_term = f"%{q}%"
        query = query.filter(
            (Comic.title.ilike(search_term)) | 
            (Comic.synopsis.ilike(search_term)) |
            (Comic.tags.ilike(search_term))  # Added tags search
        )
    
    # Apply sorting
    if sort_by == "popularity":
        # Sort primarily by created_at desc as requested, then by popularity
        query = query.order_by(
            Comic.created_at.desc(),
            (Comic.total_likes + Comic.total_views + Comic.total_comments + Comic.total_shares).desc()
        )
    else:
        # Default: sort by newest (created_at desc)
        query = query.order_by(Comic.created_at.desc())
    
    # Paginate
    page, per_page = get_pagination_params(page, per_page)
    items, total = paginate(query, page, per_page)
    
    # Convert to schema
    comics_data = [ComicListItem.model_validate(comic).model_dump() for comic in items]
    
    return paginated_response(comics_data, page, per_page, total)


@router.get("/comics/my-published", response_model=dict)
async def list_my_published_comics(
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List public published comics owned by the current user

    - **page**: Page number (default: 1)
    - **per_page**: Items per page (default: 20, max: 100)
    """
    query = db.query(Comic).filter(
        Comic.user_id == current_user.id_users,
        Comic.title.isnot(None),
        Comic.cover_url.isnot(None),
        Comic.is_private == False,
        Comic.deleted_at.is_(None)
    ).order_by(Comic.created_at.desc())

    page, per_page = get_pagination_params(page, per_page)
    
    # 1. Count ALL records matching the filter
    total = query.count()
    
    # 2. Get items for the current page
    items = query.limit(per_page).offset((page - 1) * per_page).all()
    
    comics_data = [ComicListItem.model_validate(comic).model_dump() for comic in items]
    
    return paginated_response(comics_data, page, per_page, total)



@router.get("/comics/my-private", response_model=dict)
async def list_my_private_comics(
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List private published comics owned by the current user

    - **page**: Page number (default: 1)
    - **per_page**: Items per page (default: 20, max: 100)
    """
    query = db.query(Comic).filter(
        Comic.user_id == current_user.id_users,
        Comic.title.isnot(None),
        Comic.cover_url.isnot(None),
        Comic.is_private == True,
        Comic.deleted_at.is_(None)
    ).order_by(Comic.created_at.desc())

    page, per_page = get_pagination_params(page, per_page)
    
    # 1. Count ALL records matching the filter
    total = query.count()
    
    # 2. Get items for the current page
    items = query.limit(per_page).offset((page - 1) * per_page).all()
    
    comics_data = [ComicListItem.model_validate(comic).model_dump() for comic in items]
    
    return paginated_response(comics_data, page, per_page, total)



@router.get("/comics/show/{comic_id}", response_model=dict)
async def get_comic_detail(
    comic_id: int,
    response: Response,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Get comic detail by ID
    
    - **comic_id**: Comic ID
    
    Returns complete comic information including panels
    ⚠️ IMPORTANT: Data is always fresh from database (no caching)
    """
    comic = db.query(Comic).options(
        joinedload(Comic.user),
        joinedload(Comic.panels)
    ).filter(Comic.id == comic_id, Comic.deleted_at.is_(None)).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # CRITICAL: Force refresh to ensure latest status and panel data
    db.refresh(comic)
    if comic.panels:
        for panel in comic.panels:
            db.refresh(panel)
    
    # CRITICAL: Disable caching for status endpoints - always get fresh data from database
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    
    # Track view
    ComicService.track_comic_read(db, comic, current_user)
    
    return {
        "ok": True,
        "data": ComicWithPanels.model_validate(comic).model_dump()
    }


@router.post("/comics/story-idea", response_model=dict, status_code=status.HTTP_201_CREATED)
async def create_story_and_attributes(
    story_data: CreateStoryIdea,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create new comic from story idea (Step 1) - ASYNC
    
    - **story_idea**: Story idea text or transcribed audio
    - **page_count**: Number of pages (1-25)
    - **genre_ids**: List of genre IDs
    - **style_id**: Style ID
    
    Language is automatically detected from story_idea text (English or Indonesian).
    Returns immediately with comic ID. Script generation happens in background via job processor.
    User can navigate to /comics/{id}/edit to watch progress and see panels as they are generated.
    
    Status progression: PENDING → GENERATING_SCRIPT → SCRIPT_READY
    """
    try:
        # AUTO-DETECT LANGUAGE from story_idea (PURE auto-detect, no user override)
        detection_result = detect_language_with_explanation(story_data.story_idea)
        language = detection_result['detected_language']
        confidence = detection_result['confidence']
        detection_info = f"AUTO-DETECTED: {detection_result['language_name']} (confidence: {confidence:.1%})"
        logger.info(
            f"🔍 Language auto-detected: {detection_result['language_name']} "
            f"(confidence: {confidence:.1%}, english_words: {detection_result['english_stop_words']}, "
            f"indonesian_words: {detection_result['indonesian_stop_words']})"
        )
        
        logger.info(f"🌐 Comic narrator language: {language.upper()} - {detection_info}")
        
        comic = ComicService.create_comic_from_story_idea(
            db=db,
            user=current_user,
            story_idea=story_data.story_idea,
            page_count=story_data.page_count,
            genre_ids=story_data.genre_ids,
            style_id=story_data.style_id,
            language=language
        )
        
        # Get style name for logging
        from app.models.master_data import Style
        style = db.query(Style).filter(Style.id == story_data.style_id).first()
        style_name = style.name if style else "Cartoon"
        
        # ASYNC: Set to PENDING status - job processor will handle script generation
        from datetime import datetime
        comic.draft_job_status = "PENDING"
        comic.script_started_at = datetime.now()
        db.commit()
        db.refresh(comic)
        
        # Log and return immediately
        logger.info(
            "📖 Comic %s created (narrator_lang=%s, style=%s, user=%s)",
            comic.id,
            language.upper(),
            style_name,
            current_user.id_users,
        )
        
        response_data = ComicDetail.model_validate(comic).model_dump()
        
        # Return immediately without waiting for script generation
        return {
            "status": "success",
            "ok": True,
            "message": "Draft created! Script generation queued.",
            "data": response_data,
            "meta": {
                "comic_id": comic.id,
                "generation_status": "PENDING",
                "estimated_time_seconds": 120
            }
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.put("/{comic}/summary", response_model=dict)
async def update_comic_summary(
    comic: int,
    summary_data: UpdateSummary,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic summary
    
    - **comic**: Comic ID
    - **summary**: New summary text
    """
    comic_obj = db.query(Comic).filter(
        Comic.id == comic,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )
    
    updated_comic = ComicService.update_comic_summary(
        db=db,
        comic=comic_obj,
        summary=summary_data.summary
    )
    
    return {
        "ok": True,
        "message": "Summary updated successfully",
        "data": ComicDetail.model_validate(updated_comic).model_dump()
    }


@router.put("/comics/{comic}/characters", response_model=dict)
async def update_comic_character(
    comic: int,
    character_data: UpdateCharacter,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic character selection (Step 2)
    
    - **comic**: Comic ID
    - **character_key**: Selected character key/ID
    """
    comic_obj = db.query(Comic).filter(
        Comic.id == comic,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )
    
    updated_comic = ComicService.update_comic_character(
        db=db,
        comic=comic_obj,
        character_key=character_data.character_key
    )
    
    return {
        "ok": True,
        "message": "Character updated successfully",
        "data": ComicDetail.model_validate(updated_comic).model_dump()
    }


@router.put("/comics/{comic}/backgrounds", response_model=dict)
async def update_comic_backgrounds(
    comic: int,
    backgrounds_data: UpdateBackgrounds,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic background selection (Step 3)
    
    - **comic**: Comic ID
    - **background_ids**: List of background IDs
    """
    comic_obj = db.query(Comic).filter(
        Comic.id == comic,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )
    
    try:
        updated_comic = ComicService.update_comic_backgrounds(
            db=db,
            comic=comic_obj,
            background_ids=backgrounds_data.background_ids
        )
        
        return {
            "ok": True,
            "message": "Backgrounds updated successfully",
            "data": ComicDetail.model_validate(updated_comic).model_dump()
        }
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.get("/comics/drafts", response_model=dict)
async def list_drafts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List user's draft comics
    
    - **page**: Page number
    - **per_page**: Items per page
    
    Returns list of user's unpublished comics
    """
    query = db.query(Comic).filter(
        Comic.user_id == current_user.id_users,
        or_(Comic.title.is_(None), Comic.cover_url.is_(None)),
        Comic.deleted_at.is_(None)
    ).order_by(Comic.created_at.desc())
    
    page, per_page = get_pagination_params(page, per_page)
    
    # 1. Count ALL records matching the filter
    total = query.count()
    
    # 2. Get items for the current page
    items = query.limit(per_page).offset((page - 1) * per_page).all()
    
    # Build comics data with status field for frontend filtering
    comics_data = []
    for comic in items:
        data = ComicDetail.model_validate(comic).model_dump()
        status_value = getattr(comic, "draft_job_status", None) or 'QUEUED'
        data['status'] = status_value.upper()
        data['coverUrl'] = comic.cover_url
        comics_data.append(data)
    
    return paginated_response(comics_data, page, per_page, total)


@router.post("/comics/{comic}/publish", response_model=dict)
async def publish_comic(
    comic: int,
    publish_data: PublishComic,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Publish comic (make it public)
    
    - **comic**: Comic ID
    - **title**: Optional custom title
    - **synopsis**: Optional custom synopsis
    """
    comic_obj = db.query(Comic).filter(
        Comic.id == comic,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )

    effective_title = publish_data.title or comic_obj.title
    if not effective_title or not effective_title.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Judul komik wajib diisi sebelum publish"
        )

    if not comic_obj.cover_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover komik belum tersedia. Selesaikan render cover terlebih dahulu."
        )
    
    published_comic = ComicService.publish_comic(
        db=db,
        comic=comic_obj,
        title=publish_data.title,
        synopsis=publish_data.synopsis
    )
    
    return {
        "ok": True,
        "message": "Comic published successfully",
        "data": ComicDetail.model_validate(published_comic).model_dump()
    }


@router.patch("/comics/{comic}/status", response_model=dict)
async def update_comic_status(
    comic: int,
    status_data: UpdateStatus,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic status and privacy
    
    - **comic**: Comic ID
    - **status**: New status (true/false)
    - **is_private**: Privacy setting (optional, true/false)
    """
    comic_obj = db.query(Comic).filter(
        Comic.id == comic,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )
    
    # Update status (obsolete, keeping for schema compatibility in payload)
    # comic_obj.status = status_data.status
    
    # Update is_private if provided
    if status_data.is_private is not None:
        comic_obj.is_private = status_data.is_private
    
    db.commit()
    db.refresh(comic_obj)
    
    return {
        "ok": True,
        "message": "Comic status updated successfully",
        "data": ComicDetail.model_validate(comic_obj).model_dump()
    }


@router.post("/comics/{id}/track-read", response_model=dict)
async def track_read(
    id: int,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Track comic read/view
    
    - **id**: Comic ID
    
    Increments view count and adds to user's read history if logged in
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    ComicService.track_comic_read(db, comic, current_user)
    
    return {
        "ok": True,
        "message": "Read tracked successfully"
    }


@router.post("/comics/{id}/share", response_model=dict)
async def track_share(
    id: int,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Track comic share
    
    - **id**: Comic ID
    
    Increments share count and adds to user's share history if logged in
    Returns updated total shares
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    new_total = ComicService.track_comic_share(db, comic, current_user)
    
    return {
        "ok": True,
        "message": "Share tracked successfully",
        "data": {
            "total_shares": new_total
        }
    }


@router.get("/comics/{id}/share-count", response_model=dict)
async def get_share_count(
    id: int,
    db: Session = Depends(get_db)
):
    """
    Get share count (and other stats)
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
        
    return {
        "ok": True,
        "data": {
            "total_shares": comic.total_shares,
            "total_views": comic.total_views,
            "total_likes": comic.total_likes
        }
    }


@router.get("/comics/{comic}/similar", response_model=dict)
async def get_similar_comics(
    comic: int,
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db)
):
    """
    Get similar comics based on genre and style
    
    - **comic**: Comic ID
    - **limit**: Number of similar comics (max: 50)
    """
    comic_obj = db.query(Comic).filter(Comic.id == comic, Comic.deleted_at.is_(None)).first()
    
    if not comic_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    similar = ComicService.get_similar_comics(db, comic_obj, limit)
    similar_data = [ComicListItem.model_validate(c).model_dump() for c in similar]
    
    return {
        "ok": True,
        "data": similar_data
    }


# ============================================================
# Additional endpoints for frontend compatibility
# ============================================================

@router.get("/comics/{id}", response_model=dict)
async def get_comic_by_id(
    id: int,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Get comic detail by ID (alternative endpoint)
    """
    comic = db.query(Comic).options(
        joinedload(Comic.user),
        joinedload(Comic.panels)
    ).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    try:
        data = ComicWithPanels.model_validate(comic).model_dump()
        return {
            "status": "success",
            "ok": True,
            "message": "Comic retrieved successfully",
            "data": data
        }
    except Exception as e:
        logger.error(f"Error validating comic {id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error processing comic data: {str(e)}"
        )


@router.get("/comics/{id}/draft/status", response_model=dict)
async def get_draft_status(
    id: int,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get comic draft status with full draft data
    
    Returns current generation status AND full draft content for editing
    ⚠️ IMPORTANT: Data is always fresh from database (no caching)
    """
    comic = db.query(Comic).options(
        joinedload(Comic.panels)
    ).filter(
        Comic.id == id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # CRITICAL: Force refresh of all fields from database to ensure latest status
    # This prevents Android from seeing stale status due to SQLAlchemy session caching
    db.refresh(comic)
    
    # Also refresh panels to get latest image URLs and statuses
    if comic.panels:
        for panel in comic.panels:
            db.refresh(panel)
    
    # Map draft_job_status to frontend JobStatus enum
    status_map = {
        "QUEUED": "queued",
        "PENDING": "pending",  # Initial status - will trigger progress dialog
        "GENERATING_SCRIPT": "processing",
        "SCRIPT_READY": "script_ready",  # Script done, waiting for user to approve
        "PROCESSING": "processing",
        "RENDERING": "rendering",
        "COMPLETED": "completed",
        "FAILED": "failed",
        "SCRIPT_FAILED": "script_failed",
    }
    raw_status = comic.draft_job_status or "pending"
    frontend_status = status_map.get(raw_status.upper(), raw_status.lower())
    
    # Build panels list for frontend
    panels_data = []
    if comic.panels:
        for i, p in enumerate(comic.panels):
            # Use page_narration if narration is not available (AI output)
            narration_text = p.narration or p.page_narration or p.description or ""
            panels_data.append({
                "panel_id": p.id,
                "page_number": p.page_number,
                "panel_number": p.panel_number or (i + 1),
                "image_url": p.image_url,
                "description": p.description or p.page_description,
                "narration": narration_text,
                "dialogue": p.dialogues,
                "page_narration": p.page_narration,  # AI output
                "dialogues": p.dialogues,  # Explicit dialogues field
                "main_characters": p.main_characters_on_page,
            })
    
    # Build detailed summary from panels (title + all narrations + dialogues)
    summary_parts = []
    if comic.title:
        summary_parts.append(f"**{comic.title}**\n")
    if comic.synopsis:
        summary_parts.append(comic.synopsis + "\n")
    
    # Add narration/dialogue from each panel
    if comic.panels:
        for p in comic.panels:
            panel_text = []
            if p.narration:
                panel_text.append(f"[Panel {p.page_number}-{p.panel_number}] {p.narration}")
            if p.dialogues:
                for dlg in p.dialogues:
                    if isinstance(dlg, str):
                        panel_text.append(f"  💬 {dlg}")
                    elif isinstance(dlg, dict):
                        char = dlg.get("character", dlg.get("name", ""))
                        text = dlg.get("text", dlg.get("dialog", ""))
                        panel_text.append(f"  💬 {char}: {text}")
            if panel_text:
                summary_parts.append("\n".join(panel_text))
    
    detailed_summary = "\n\n".join(summary_parts) if summary_parts else (comic.story_idea[:500] if comic.story_idea else "")
    
    # IMPORTANT: Ensure summary always has content for UI rendering
    # If empty, use title or placeholder
    if not detailed_summary or detailed_summary.strip() == "":
        # Fallback: create summary from available fields
        summary_parts_fallback = []
        if comic.title:
            summary_parts_fallback.append(f"Comic: {comic.title}")
        if comic.synopsis:
            summary_parts_fallback.append(comic.synopsis)
        if len(panels_data) > 0:
            summary_parts_fallback.append(f"Panels: {len(panels_data)} panels ready")
        else:
            summary_parts_fallback.append(comic.story_idea[:200] if comic.story_idea else "Draft comic")
        detailed_summary = "\n".join(summary_parts_fallback)
    
    # DEBUG: Log summary generation and response structure
    logger.info(f"📝 Comic #{comic.id} - Status endpoint response:")
    logger.info(f"   status={raw_status}, isReadyToGenerate={raw_status.upper() == 'SCRIPT_READY'}")
    logger.info(f"   panels={len(panels_data)}, summary_len={len(detailed_summary)}, title='{comic.title}'")
    logger.info(f"   title_empty={not comic.title}, summary_empty={not detailed_summary}, panels_empty={len(panels_data) == 0}")
    
    if not detailed_summary:
        logger.warning(f"WARNING: Comic #{comic.id} - NO SUMMARY! status={raw_status}, panels={len(comic.panels or [])}")
    if not comic.title:
        logger.warning(f"WARNING: Comic #{comic.id} - NO TITLE! Might cause blank screen in Android")
    if len(panels_data) == 0 and raw_status.upper() == "SCRIPT_READY":
        logger.warning(f"WARNING: Comic #{comic.id} - SCRIPT_READY but NO PANELS! This will cause blank screen")
    
    # Build genre list with proper structure
    genres_data = []
    if comic.genre and isinstance(comic.genre, list):
        for i, g in enumerate(comic.genre):
            if isinstance(g, str):
                genres_data.append({"id": i + 1, "name": g})
            elif isinstance(g, dict):
                genres_data.append({"id": g.get("id", i + 1), "name": g.get("name", str(g))})
    
    # Build response matching frontend ComicDraft model
    result = {
        "status": "success",
        "ok": True,
        "message": "Draft retrieved successfully",
        "data": {
            "id": comic.id,
            "status": frontend_status,  # Return enum like "pending", "script_ready"
            "summary": detailed_summary or "Comic draft",  # ENSURE NOT EMPTY
            "title": comic.title or "Untitled Comic",  # ENSURE NOT EMPTY
            "pageCount": comic.page_count or len(panels_data),  # Fallback to panel count
            "draftJobId": comic.draft_job_id,  # camelCase for Dart
            "isReadyToGenerate": raw_status.upper() == "SCRIPT_READY",  # camelCase - CRITICAL for Android
            "isDone": raw_status.upper() == "SCRIPT_READY",  # NEW: Explicit signal that draft generation is done
            "panels": panels_data,  # Can be empty during generation
            "style": {"id": 1, "name": comic.style} if comic.style else None,
            "character": None,  # TODO: Add character data
            "genres": genres_data,
            "backgrounds": [],  # TODO: Add backgrounds data
        },
        "meta": {
            "progress": 100 if raw_status.upper() == "SCRIPT_READY" else (25 if raw_status.upper() in ["PENDING", "GENERATING_SCRIPT"] else 0),
            "stage": raw_status,
            "stageDescription": "Draft generation complete - ready to generate comic" if raw_status.upper() == "SCRIPT_READY" else "Generating story draft...",
            "error": comic.last_error_message if comic.last_error_message else None,
            "created_at": comic.created_at.isoformat() if comic.created_at else None,
            "updated_at": comic.updated_at.isoformat() if comic.updated_at else None
        }
    }
    
    # CRITICAL: Disable caching - always return fresh status from database
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    
    return result


@router.get("/comics/{id}/panels", response_model=dict)
async def get_comic_panels(
    id: int,
    response: Response,
    db: Session = Depends(get_db),
    current_user: Optional[User] = Depends(get_optional_user)
):
    """
    Get all panels for a comic
    
    ⚠️ IMPORTANT: Data is always fresh from database (no caching)
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # CRITICAL: Force refresh to get latest panel data
    db.refresh(comic)
    
    # Get panels from relationship or generate from stored data
    panels = []
    if hasattr(comic, 'panels') and comic.panels:
        panels = [{
            "panel_id": p.id,
            "page_number": p.page_number,
            "panel_number": p.panel_number or (i+1),
            "image_url": p.image_url,
            "description": p.description,
            "narration": p.narration,
            "dialogue": p.dialogues
        } for i, p in enumerate(comic.panels)]
        
        # Ensure proper order: page_number first, then panel_number
        panels = sorted(panels, key=lambda x: (x.get('page_number', 0) or 0, x.get('panel_number', 0) or 0))
    elif hasattr(comic, 'panel_images') and comic.panel_images:
        # panel_images is a JSON list of URLs
        panels = [{
            "panel_id": i+1,
            "page_number": 1,
            "panel_number": i+1,
            "image_url": url,
            "description": None,
            "narration": None,
            "dialogue": None
        } for i, url in enumerate(comic.panel_images)]
    
    # Determine status based on draft_job_status - must be UPPERCASE for Flutter
    status_str = (comic.draft_job_status or "PENDING").upper()
    # Map to standard statuses
    status_mapping = {
        "COMPLETED": "COMPLETED",
        "PROCESSING": "PROCESSING",
        "RENDERING": "RENDERING",
        "FAILED": "FAILED",
        "SCRIPT_READY": "SCRIPT_READY",
        "GENERATING_SCRIPT": "GENERATING_SCRIPT",
    }
    status_str = status_mapping.get(status_str, status_str)
    
    # CRITICAL: Disable caching - always return fresh panel data from database
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    
    return {
        "ok": True,
        "data": {
            "comic_id": comic.id,
            "title": comic.title or comic.story_idea[:50] if comic.story_idea else "Untitled",
            "preview_video_url": comic.preview_video_url,
            "publisher": comic.publisher,
            "status": status_str,
            "status_publish": comic.status,  # Taken from comic.status as requested
            "total_panels": len(panels),
            "panels": panels
        }
    }



@router.get("/comics/{id}/likes/status", response_model=dict)
async def get_like_status(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Check if current user has liked this comic
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Check if user has liked
    from app.models.comic import ComicUser
    like = db.query(ComicUser).filter(
        ComicUser.comic_id == id,
        ComicUser.user_id == current_user.id_users
    ).first()
    
    return {
        "ok": True,
        "data": {
            "comic_id": id,
            "is_liked": like is not None,
            "total_likes": comic.total_likes or 0
        }
    }


@router.post("/comics/{id}/likes", response_model=dict)
async def like_comic(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Like a comic
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    from app.models.comic import ComicUser
    
    # Check if already liked
    existing = db.query(ComicUser).filter(
        ComicUser.comic_id == id,
        ComicUser.user_id == current_user.id_users
    ).first()
    
    if existing:
        return {"ok": True, "message": "Already liked"}
    
    # Create like
    like = ComicUser(comic_id=id, user_id=current_user.id_users)
    db.add(like)
    
    # Increment counter
    comic.total_likes = (comic.total_likes or 0) + 1
    db.commit()
    
    return {"ok": True, "message": "Comic liked successfully"}


@router.delete("/comics/{id}/likes", response_model=dict)
async def unlike_comic(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Unlike a comic
    """
    from app.models.comic import ComicUser
    
    like = db.query(ComicUser).filter(
        ComicUser.comic_id == id,
        ComicUser.user_id == current_user.id_users
    ).first()
    
    if not like:
        return {"ok": True, "message": "Not liked"}
    
    db.delete(like)
    
    # Decrement counter
    comic = db.query(Comic).filter(Comic.id == id).first()
    if comic:
        comic.total_likes = max(0, (comic.total_likes or 0) - 1)
    
    db.commit()
    
    return {"ok": True, "message": "Comic unliked successfully"}


@router.get("/comics/{id}/preview-video", response_model=dict)
async def get_preview_video(
    id: int,
    db: Session = Depends(get_db)
):
    """
    Get preview video URL for a comic
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    return {
        "ok": True,
        "data": {
            "comic_id": id,
            "video_url": comic.preview_video_url or None,
            "thumbnail_url": comic.cover_url or None
        }
    }


@router.get("/comics/{id}/exported-media", response_model=dict)
async def get_exported_media(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get exported media (PDF, video) for a comic
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    return {
        "ok": True,
        "data": {
            "comic_id": id,
            "title": comic.title or "Untitled",
            "pdf_url": comic.pdf_url or None,
            "video_url": comic.preview_video_url or None,
            "cover_url": comic.cover_url or None
        }
    }


@router.post("/comics/{id}/generate", response_model=dict)
async def generate_comic(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Start comic IMAGE generation from approved draft
    
    This takes the user-edited draft panels and renders actual images.
    Should only be called after user has reviewed and approved the draft.
    
    Now uses dedicated worker via Cloud Tasks for isolated processing (1 part = 1 job).
    Falls back to in-process rendering if queue fails.
    """
    from app.models.comic_panel import ComicPanel
    
    comic = db.query(Comic).filter(
        Comic.id == id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Check if already processing
    if comic.draft_job_status in ["PROCESSING", "RENDERING"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Comic is already being processed"
        )
    
    # Get draft panels from DB
    panels = db.query(ComicPanel).filter(
        ComicPanel.comic_id == id
    ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
    
    if not panels:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No draft panels found. Create a story idea first."
        )
    
    # Reconstruct script from DB panels for rendering
    # Group panels by page_number (part)
    from collections import defaultdict
    parts_dict = defaultdict(list)
    for panel in panels:
        parts_dict[panel.page_number].append({
            "panel_no": panel.panel_number,
            "panel_idx": panel.panel_number - 1,
            "panel_title": f"Panel {panel.page_number}-{panel.panel_number}",
            "panel_context": panel.description or panel.page_description or "",
            "description": panel.description or panel.page_description,
            "narration": panel.narration or panel.page_narration or "",
            "dialogues": panel.dialogues or [],
            "instruksi_visual": panel.instruksi_visual,
            "instruksi_render_teks": panel.instruksi_render_teks,
            "main_characters_in_panel": panel.main_characters_on_page
        })
    
    # Get style info - comic.style stores either style name or ID
    # We need to pass style_id to core for proper rendering
    style_value = comic.style or "2"  # Default to "2" (Cartoon)
    
    # Check if style_value is a name or ID
    # If it's a name like "Ghibli", we need to find the ID
    from app.models.master_data import Style
    if style_value.isdigit():
        style_id_str = style_value
    else:
        # It's a name, find the ID from database
        style_record = db.query(Style).filter(Style.name == style_value).first()
        style_id_str = str(style_record.id) if style_record else "2"
    
    # Get genre IDs from comic.genre field
    genre_ids_str = []
    if comic.genre and isinstance(comic.genre, list):
        for g in comic.genre:
            if isinstance(g, str):
                genre_ids_str.append(g)
            elif isinstance(g, dict):
                gid = g.get("id") or g.get("key") or g.get("name")
                if gid:
                    genre_ids_str.append(str(gid))

    # Map to core style/nuance keys for rendering
    try:
        import core
        from app.models.master_data import Genre

        style_name = style_value
        if str(style_id_str).isdigit() and str(style_id_str) not in core.COMIC_STYLES:
            style_row = db.query(Style).filter(Style.id == int(style_id_str)).first()
            style_name = style_row.name if style_row else style_value

        numeric_genres = [int(g) for g in genre_ids_str if str(g).isdigit()]
        if numeric_genres:
            genre_rows = db.query(Genre).filter(Genre.id.in_(numeric_genres)).all()
            genre_names = [g.name for g in genre_rows]
        else:
            genre_names = [str(g) for g in genre_ids_str]

        style_id_str = core.map_style_id(style_id_str, style_name)
        genre_ids_str = core.map_nuance_ids(
            nuance_ids=genre_ids_str,
            nuance_names=genre_names,
        )
    except Exception:
        pass
    
    logger.info(f"Generating images with style_id={style_id_str}, genres={genre_ids_str}")
    
    # Build script structure expected by core.start_render_all_job
    # Include style and nuances in global for build_image_prompt_3x3
    script = {
        "parts": [],
        "global": {
            "comic_title": comic.title or "Untitled",
            "style": {
                "style_id": style_id_str  # This is what build_image_prompt_3x3 reads
            },
            "nuances": {
                "selected_ids": genre_ids_str if genre_ids_str else ["4"]  # Default to Petualangan
            }
        }
    }
    
    for part_no in sorted(parts_dict.keys()):
        script["parts"].append({
            "part_no": part_no,
            "panels": parts_dict[part_no]
        })
    
    # CRITICAL: Update status IMMEDIATELY to RENDERING before queueing
    # This ensures Android sees the status change immediately when polling
    comic.draft_job_status = "RENDERING"
    comic.render_started_at = datetime.utcnow()
    db.commit()  # CRITICAL: Commit immediately so status is visible to Android
    logger.info(f"Status updated to RENDERING for comic {id}, committed to DB")
    
    # Use queue_render_to_worker for dedicated worker processing
    # This queues each part to Cloud Tasks for isolated processing (1 job = 1 part)
    # Falls back to in-process rendering if queue fails
    from app.services.comic_renderer import queue_render_to_worker
    
    queue_result = queue_render_to_worker(
        comic_id=comic.id,
        script_data=script,
        style=style_id_str
    )
    
    logger.info(f"Comic {id} generation queued: queued={queue_result.get('queued')}, tasks={queue_result.get('tasks')}")
    
    return {
        "ok": True,
        "message": "Comic image generation queued" if queue_result.get("queued") else "Comic image generation started (fallback)",
        "data": {
            "comic_id": id,
            "status": "RENDERING",
            "panels_count": len(panels),
            "queued": queue_result.get("queued", False),
            "tasks": queue_result.get("tasks") if queue_result.get("queued") else None
        }
    }


@router.post("/comics/{id}/generate-video", response_model=dict)
async def generate_comic_video(
    id: int,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Generate cinematic video from comic panels with narration.
    
    This endpoint queues the video generation to a dedicated worker service
    via Cloud Tasks for isolated processing with dedicated resources (8GB RAM).
    
    Cost: 5 credits per video generation
    
    Features:
    - Ken Burns effect (zoom/pan animation)
    - Fade transitions between panels
    - TTS narration in SAME LANGUAGE as comic (English/Indonesian - auto-detected)
    - 9:16 vertical format for mobile
    
    The video URL will be stored in comic.preview_video_url when complete.
    """
    from app.models.comic_panel import ComicPanel
    
    # VIDEO GENERATION COST
    VIDEO_GENERATION_COST = Decimal("5.00")
    
    # 1. Check if user has enough credits
    if current_user.kredit < VIDEO_GENERATION_COST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient credits for video generation. Cost: {VIDEO_GENERATION_COST}, Available: {current_user.kredit}"
        )
    
    comic = db.query(Comic).filter(
        Comic.id == id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Get panels
    panels = db.query(ComicPanel).filter(
        ComicPanel.comic_id == id
    ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
    
    if not panels:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No panels found. Generate comic images first."
        )
    
    # Check if panels have images
    panels_with_images = [p for p in panels if p.image_url]
    if not panels_with_images:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Panels don't have images yet. Wait for image generation to complete."
        )
    
    # Prepare panel data for video generator
    panel_data = []
    for p in panels_with_images:
        panel_data.append({
            "image_url": p.image_url,
            "narration": p.narration or p.page_narration or "",
            "dialogue": p.dialogues or [],
            "description": p.description or p.page_description or ""
        })
    
    # 3. Commit validation (credit deduction happens after video completes)
    try:
        db.commit()
        db.refresh(current_user)
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to commit video request: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process video request: {str(e)}"
        )
    
    # 4. Set status to PROCESSING (for manual trigger feedback)
    comic.draft_job_status = 'PROCESSING'
    db.commit()

    # Try to queue to Cloud Tasks (dedicated video worker)
    try:
        from app.services.video_queue import queue_video_generation
        
        narrator_language = comic.language if hasattr(comic, 'language') else 'id'
        logger.info(f"🎬 Queuing video generation for comic {id} with narrator language: {narrator_language.upper()}")
        
        task_name = queue_video_generation(comic.id, panel_data, user_id=current_user.id_users, language=narrator_language)
        
        if task_name:
            logger.info(f"✓ Video generation queued to Cloud Tasks: {task_name}")
            
            narrator_lang_display = "ENGLISH" if narrator_language == 'en' else "INDONESIAN"
            
            return {
                "ok": True,
                "message": "Video generation queued to dedicated worker",
                "data": {
                    "comic_id": id,
                    "user_id": current_user.id_users,
                    "status": "QUEUED",
                    "task_id": task_name.split("/")[-1] if "/" in task_name else task_name,
                    "panels_count": len(panel_data),
                    "processing_mode": "dedicated_worker",
                    "estimated_time": "60-120 seconds",
                    "narrator_language": narrator_lang_display,
                    "subtitle_url": None, # Will be generated with video
                    "features": [
                        "Ken Burns effect (zoom/pan)",
                        "Fade transitions",
                        f"TTS narration ({narrator_lang_display})",
                        "9:16 vertical format",
                        "Auto-generated subtitles" 
                    ]
                },
                "remaining_credits": float(current_user.kredit)
            }
    except Exception as queue_error:
        logger.warning(f"Cloud Tasks queueing failed, falling back to background task: {queue_error}")
    
    # Fallback: Run in background task (same container)
    def generate_video_task(comic_id: int, panels_data: list, language: str = 'en'):
        """Background task to generate video (fallback)"""
        try:
            import sys
            import traceback
            from pathlib import Path
            
            ROOT_DIR = Path(__file__).resolve().parent.parent.parent
            if str(ROOT_DIR) not in sys.path:
                sys.path.append(str(ROOT_DIR))
            
            from app.core.database import get_session_local
            import video_generator
            
            SessionLocal = get_session_local()
            thread_db = SessionLocal()
            
            try:
                logger.info(f"Starting video generation for comic {comic_id} (fallback mode, language={language})...")
                logger.info(f"Panels data count: {len(panels_data)}")
                
                video_url = video_generator.generate_video_for_comic(
                    comic_id=comic_id,
                    panels=panels_data,
                    language=language
                )
                
                if video_url:
                    logger.info(f"Video generation returned URL: {video_url}")
                    
                    comic_record = thread_db.query(Comic).filter(Comic.id == comic_id).first()
                    if comic_record:
                        comic_record.preview_video_url = video_url
                        thread_db.commit()
                        logger.info(f"Comic {comic_id}: Video URL saved to database")
                else:
                    logger.error(f"Video generation returned None for comic {comic_id}")
                    
            except Exception as e:
                logger.exception(f"Video generation task failed for comic {comic_id}: {e}")
                logger.error(f"Traceback: {traceback.format_exc()}")
            finally:
                thread_db.close()
                
        except Exception as outer_e:
            logger.exception(f"Video generation outer error for comic {comic_id}: {outer_e}")
    
    background.add_task(generate_video_task, comic.id, panel_data, comic.language if hasattr(comic, 'language') else 'en')
    
    return {
        "ok": True,
        "message": "Video generation started (fallback mode)",
        "data": {
            "comic_id": id,
            "status": "VIDEO_GENERATING",
            "panels_count": len(panel_data),
            "processing_mode": "background_task",
            "features": [
                "Ken Burns effect (zoom/pan)",
                "Fade transitions",
                "TTS narration (auto-detected language)",
                "9:16 vertical format",
                "Auto-generated subtitles"
            ]
        },
        "remaining_credits": float(current_user.kredit)
    }


@router.put("/comics/{comic}/character", response_model=dict)
async def update_comic_character_singular(
    comic: int,
    character_data: UpdateCharacter,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic character selection (singular endpoint)
    Alias for /comics/{comic}/characters
    """
    return await update_comic_character(comic, character_data, current_user, db)


@router.put("/comics/{comic}/summary", response_model=dict)
async def update_comic_summary_v2(
    comic: int,
    summary_data: UpdateSummary,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update comic summary (v2 endpoint path)
    """
    return await update_comic_summary(comic, summary_data, current_user, db)


@router.post("/comics/story-idea/transcribe", response_model=dict)
async def transcribe_story_idea(
    audio: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    """
    Transcribe audio file to text for story idea
    
    - **audio**: Audio file (ogg, wav, mp3, webm, or m4a format)
    
    Returns transcribed text
    """
    import tempfile
    import os
    
    # Validate file type
    allowed_types = ["audio/ogg", "audio/wav", "audio/mpeg", "audio/mp3", "audio/webm", "audio/m4a", "audio/x-m4a", "audio/mp4"]
    content_type = audio.content_type or ""
    
    # Also check by extension for flexibility
    filename = audio.filename or ""
    allowed_extensions = [".ogg", ".wav", ".mp3", ".webm", ".m4a", ".opus"]
    file_ext = os.path.splitext(filename)[1].lower() if filename else ""
    
    if content_type not in allowed_types and file_ext not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported audio format: {content_type or file_ext}. Allowed: ogg, wav, mp3, webm, m4a"
        )
    
    try:
        from google.cloud import speech
        
        # Read file content
        audio_content = await audio.read()
        
        if len(audio_content) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Audio file is empty"
            )
        
        # Determine encoding based on file type
        encoding = speech.RecognitionConfig.AudioEncoding.OGG_OPUS
        if file_ext in [".wav"]:
            encoding = speech.RecognitionConfig.AudioEncoding.LINEAR16
        elif file_ext in [".mp3", ".mpeg"]:
            encoding = speech.RecognitionConfig.AudioEncoding.MP3
        elif file_ext in [".webm"]:
            encoding = speech.RecognitionConfig.AudioEncoding.WEBM_OPUS
        elif file_ext in [".m4a"]:
            encoding = speech.RecognitionConfig.AudioEncoding.ENCODING_UNSPECIFIED
        
        # Create Speech-to-Text client
        client = speech.SpeechClient()
        
        # Configure recognition
        config = speech.RecognitionConfig(
            encoding=encoding,
            sample_rate_hertz=48000,  # Common for mobile recordings
            language_code="id-ID",  # Indonesian
            alternative_language_codes=["en-US"],  # Also detect English
            enable_automatic_punctuation=True,
            model="default",
        )
        
        audio_data = speech.RecognitionAudio(content=audio_content)
        
        # Perform recognition
        response = client.recognize(config=config, audio=audio_data)
        
        # Extract transcription
        transcript = ""
        for result in response.results:
            transcript += result.alternatives[0].transcript + " "
        
        transcript = transcript.strip()
        
        if not transcript:
            # Fallback: try with different sample rate
            config = speech.RecognitionConfig(
                encoding=speech.RecognitionConfig.AudioEncoding.ENCODING_UNSPECIFIED,
                language_code="id-ID",
                enable_automatic_punctuation=True,
            )
            response = client.recognize(config=config, audio=audio_data)
            for result in response.results:
                transcript += result.alternatives[0].transcript + " "
            transcript = transcript.strip()
        
        if not transcript:
            transcript = "(Tidak dapat mendeteksi suara. Silakan coba lagi dengan rekaman yang lebih jelas.)"
        
        logger.info(f"Transcribed audio for user {current_user.id_users}: {transcript[:50]}...")
        
        return {
            "ok": True,
            "data": {
                "storyIdeaText": transcript
            }
        }
        
    except Exception as e:
        logger.exception(f"Audio transcription failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Transcription failed: {str(e)}"
        )


@router.delete("/comics/drafts/{id}", response_model=dict)
@router.delete("/comics/{id}", response_model=dict)
async def delete_draft(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete a comic (draft, in-progress, or published) and all its associated data.
    
    - Soft delete: Sets deleted_at timestamp instead of hard delete
    - Removes related data: panels, stories
    - Only allows users to delete their own comics
    - Logs the deletion
    """
    comic = db.query(Comic).filter(
        Comic.id == id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    try:
        from app.models.comic_panel import ComicPanel
        
        # Get related data before deletion
        panels = db.query(ComicPanel).filter(ComicPanel.comic_id == id).all()
        
        # Delete panels (this will cascade to panel revisions, etc)
        for panel in panels:
            db.delete(panel)
        
        # Soft delete comic (set deleted_at instead of hard delete)
        comic.deleted_at = datetime.utcnow()
        db.commit()
        db.refresh(comic)
        
        logger.info(f"User #{current_user.id_users} ({current_user.email}) deleted comic #{id} ({comic.title}) at {datetime.utcnow()}")
        
        return {
            "ok": True,
            "message": "Comic deleted successfully",
            "data": {
                "comic_id": comic.id,
                "title": comic.title,
                "deleted_at": comic.deleted_at.isoformat() if comic.deleted_at else None,
                "panels_removed": len(panels)
            }
        }
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to delete comic #{id} for user #{current_user.id_users}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete comic: {str(e)}"
        )


class UpdatePanelContent(BaseModel):
    """Schema for updating panel content"""
    narration: Optional[str] = None
    description: Optional[str] = None
    dialogues: Optional[List[Dict[str, str]]] = None
    

@router.put("/comics/{comic_id}/panels/{panel_id}", response_model=dict)
async def update_panel_content(
    comic_id: int,
    panel_id: int,
    panel_data: UpdatePanelContent,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update individual panel content (dialog, narration, description)
    
    - **comic_id**: Comic ID
    - **panel_id**: Panel ID
    - **narration**: Updated narration text
    - **description**: Updated description text
    - **dialogues**: Updated dialogues array [{character: "...", text: "..."}]
    """
    from app.models.comic_panel import ComicPanel
    
    # Verify comic ownership
    comic = db.query(Comic).filter(
        Comic.id == comic_id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found or you don't have permission"
        )
    
    # Get the panel
    panel = db.query(ComicPanel).filter(
        ComicPanel.id == panel_id,
        ComicPanel.comic_id == comic_id
    ).first()
    
    if not panel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Panel not found"
        )
    
    # Update fields if provided
    if panel_data.narration is not None:
        panel.narration = panel_data.narration
        panel.page_narration = panel_data.narration
    
    if panel_data.description is not None:
        panel.description = panel_data.description
        panel.page_description = panel_data.description
    
    if panel_data.dialogues is not None:
        panel.dialogues = panel_data.dialogues
    
    db.commit()
    db.refresh(panel)
    
    return {
        "ok": True,
        "message": "Panel updated successfully",
        "data": {
            "panel_id": panel.id,
            "comic_id": comic_id,
            "page_number": panel.page_number,
            "panel_number": panel.panel_number,
            "narration": panel.narration,
            "description": panel.description,
            "dialogues": panel.dialogues
        }
    }


@router.post("/comics/{id}/regenerate-panel/{panel_id}", response_model=dict)
async def regenerate_panel(
    id: int,
    panel_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Regenerate a specific panel with AI
    
    - **id**: Comic ID
    - **panel_id**: Panel ID to regenerate
    """
    from app.models.comic_panel import ComicPanel
    
    # Verify ownership
    comic = db.query(Comic).filter(
        Comic.id == id,
        Comic.user_id == current_user.id_users
    ).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    panel = db.query(ComicPanel).filter(
        ComicPanel.id == panel_id,
        ComicPanel.comic_id == id
    ).first()
    
    if not panel:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Panel not found"
        )
    
    # TODO: Implement panel regeneration via Cloud Tasks
    # For now, return a placeholder response
    return {
        "ok": True,
        "message": "Panel regeneration queued",
        "data": {
            "comic_id": id,
            "panel_id": panel_id,
            "status": "queued"
        }
    }


# ===================== DEBUG ENDPOINTS (REMOVE IN PRODUCTION) =====================

@router.post("/debug/generate-video/{comic_id}", response_model=dict)
async def debug_generate_video(
    comic_id: int,
    background: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    DEBUG ONLY: Generate video without authentication.
    This endpoint should be removed in production.
    """
    from app.models.comic_panel import ComicPanel
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Get panels with images
    panels = db.query(ComicPanel).filter(
        ComicPanel.comic_id == comic_id,
        ComicPanel.image_url.isnot(None)
    ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
    
    if not panels:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No panels with images found"
        )
    
    panel_data = [{
        "image_url": p.image_url,
        "narration": p.narration or p.page_narration or "",
        "dialogue": p.dialogues or [],
        "description": p.description or p.page_description or ""
    } for p in panels]
    
    # Background task for video generation
    def debug_video_task(cid: int, pdata: list, lang: str = 'id'):
        try:
            import sys
            import traceback
            from pathlib import Path
            
            ROOT_DIR = Path(__file__).resolve().parent.parent.parent
            if str(ROOT_DIR) not in sys.path:
                sys.path.append(str(ROOT_DIR))
            
            from app.core.database import get_session_local
            import video_generator
            
            SessionLocal = get_session_local()
            thread_db = SessionLocal()
            
            try:
                logger.info(f"[DEBUG] Starting video generation for comic {cid} (language={lang})...")
                logger.info(f"[DEBUG] Panel count: {len(pdata)}")
                
                video_url = video_generator.generate_video_for_comic(
                    comic_id=cid,
                    panels=pdata,
                    language=lang
                )
                
                logger.info(f"[DEBUG] Video generation returned: {video_url}")
                
                if video_url:
                    comic_rec = thread_db.query(Comic).filter(Comic.id == cid).first()
                    if comic_rec:
                        comic_rec.preview_video_url = video_url
                        thread_db.commit()
                        logger.info(f"[DEBUG] Video URL saved: {video_url}")
                else:
                    logger.error(f"[DEBUG] Video generation returned None!")
                    
            except Exception as e:
                logger.exception(f"[DEBUG] Video generation failed: {e}")
                logger.error(f"[DEBUG] Traceback: {traceback.format_exc()}")
            finally:
                thread_db.close()
        except Exception as outer:
            logger.exception(f"[DEBUG] Outer error: {outer}")
    
    background.add_task(debug_video_task, comic_id, panel_data, comic.language if hasattr(comic, 'language') else 'id')
    
    return {
        "ok": True,
        "message": "[DEBUG] Video generation started",
        "data": {
            "comic_id": comic_id,
            "panels_count": len(panel_data),
            "first_panel_image": panel_data[0].get("image_url") if panel_data else None
        }
    }

@router.get("/debug/ffmpeg", response_model=dict)
async def debug_ffmpeg():
    """Check FFmpeg installation and codecs"""
    import subprocess
    import shutil
    
    ffmpeg_path = shutil.which("ffmpeg")
    version_out = ""
    encoders_out = ""
    
    if ffmpeg_path:
        try:
            version_out = subprocess.check_output([ffmpeg_path, "-version"], text=True, stderr=subprocess.STDOUT)
            encoders_out = subprocess.check_output([ffmpeg_path, "-encoders"], text=True, stderr=subprocess.STDOUT)
            
            # Check specifically for libx264
            has_libx264 = "libx264" in encoders_out
        except Exception as e:
            version_out = f"Error running ffmpeg: {e}"
    else:
        version_out = "FFmpeg binary not found in PATH"
        has_libx264 = False

    return {
        "path": ffmpeg_path,
        "has_libx264": has_libx264,
        "version_head": version_out[:500],
        "encoders_head": encoders_out[:1000] if encoders_out else ""
    }

@router.get("/debug/check-video/{comic_id}", response_model=dict)
async def debug_check_video(
    comic_id: int,
    db: Session = Depends(get_db)
):
    """Check comic video status"""
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        return {"error": "Comic not found"}
    
    return {
        "id": comic.id,
        "title": comic.title,
        "preview_video_url": comic.preview_video_url
    }


@router.post("/admin/comics/{id}/retry-video", response_model=dict)
async def admin_retry_comic_video(
    id: int,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Admin-only: Retry video generation without charging the user again.

    - Validates comic status and prevents duplicate retries if already processing
    - Increments retry counter and re-queues the video generation task
    """
    if (current_user.role or "").lower() != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required"
        )

    from app.models.comic_panel import ComicPanel
    from app.services.video_queue import queue_video_generation

    comic = db.query(Comic).filter(Comic.id == id).first()
    if not comic:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comic not found")

    if comic.preview_video_url or comic.video_completed_at:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Video already generated")
    if comic.video_started_at and not comic.video_completed_at:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Video generation already in progress")

    # Ensure panels exist and have images
    panels = db.query(ComicPanel).filter(ComicPanel.comic_id == id).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
    if not panels:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No panels found. Generate comic images first.")
    panels_with_images = [p for p in panels if p.image_url]
    if not panels_with_images:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Panels don't have images yet.")

    # Prepare payload
    panel_data = [{
        "image_url": p.image_url,
        "narration": p.narration or p.page_narration or "",
        "dialogue": p.dialogues or [],
        "description": p.description or p.page_description or ""
    } for p in panels_with_images]

    # Mark retry and started
    comic.video_retry_count = (comic.video_retry_count or 0) + 1
    comic.video_started_at = datetime.utcnow()
    comic.last_error_message = None
    comic.last_error_at = None

    try:
        db.commit()
        db.refresh(comic)
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to mark retry: {str(e)}")

    # Queue task with the original comic owner
    queue_result = {}
    try:
        task_name = queue_video_generation(comic.id, panel_data, user_id=comic.user_id, language=comic.language if hasattr(comic, 'language') else 'id')
        queue_result = {"queued": True, "tasks": [task_name]}
    except Exception as e:
        logger.error(f"Admin retry failed to queue task: {e}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to queue retry: {str(e)}")

    return {
        "ok": True,
        "message": "Video generation retry queued",
        "data": {
            "comic_id": comic.id,
            "status": "VIDEO_PROCESSING",
            "queued": queue_result.get("queued", False),
            "tasks": queue_result.get("tasks")
        }
    }


@router.delete("/admin/comics/{id}", response_model=dict)
async def admin_delete_comic(
    id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Admin-only: Delete a comic and all its associated data (panels, stories, etc).
    
    - Soft delete: Sets deleted_at timestamp instead of hard delete
    - Removes related data: panels, images, videos from storage
    - Returns confirmation with comic details
    """
    if (current_user.role or "").lower() != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required"
        )

    comic = db.query(Comic).filter(Comic.id == id).first()
    if not comic:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comic not found")

    try:
        from app.models.comic_panel import ComicPanel
        
        # Get related data before deletion
        panels = db.query(ComicPanel).filter(ComicPanel.comic_id == id).all()
        
        # Delete panels (this will cascade to panel revisions, etc)
        for panel in panels:
            db.delete(panel)
        
        # Soft delete comic (set deleted_at)
        comic.deleted_at = datetime.utcnow()
        db.commit()
        db.refresh(comic)
        
        logger.info(f"[ADMIN] Comic #{id} ({comic.title}) deleted by {current_user.email} at {datetime.utcnow()}")
        
        return {
            "ok": True,
            "message": "Comic deleted successfully",
            "data": {
                "comic_id": comic.id,
                "title": comic.title,
                "deleted_at": comic.deleted_at.isoformat() if comic.deleted_at else None,
                "panels_removed": len(panels),
                "stories_removed": len(stories)
            }
        }
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to delete comic #{id}: {str(e)}")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Failed to delete comic: {str(e)}")


@router.post("/comics/{comic_id}/regenerate-video", response_model=dict)
async def regenerate_video(
    comic_id: int,
    req: RegenerateVideoRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Regenerate video for a comic with a different narrator language.
    
    **Features:**
    - User can regenerate their own comics
    - Admin can regenerate any comic (no cost)
    - Regular users: Costs 5 credits per regeneration
    - Supports 'en' (English) and 'id' (Indonesian)
    
    **Parameters:**
    - comic_id: ID of the comic to regenerate
    - narrator_language: Target language ('en' or 'id')
    
    **Returns:**
    - Queued video generation task details
    - regenerate_history_id for tracking
    - Cost information
    """
    
    from app.models.comic_panel import ComicPanel
    from app.services.video_queue import queue_video_generation
    
    # 1. Validate narrator language
    target_lang = (req.narrator_language or "").strip().lower()
    if target_lang not in ALLOWED_VIDEO_LANGUAGES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid narrator language. Allowed: {sorted(ALLOWED_VIDEO_LANGUAGES)}"
        )
    
    # 2. Get comic
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # 3. Check permissions (user owns comic or is admin)
    is_admin = (current_user.role or "").lower() == "admin" if hasattr(current_user, 'role') else False
    
    if comic.user_id != current_user.id_users and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to regenerate this comic"
        )
    
    # 4. Check credits (only deduct for non-admin users)
    if not is_admin and current_user.kredit < VIDEO_REGENERATION_COST:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Insufficient credits. Cost: {VIDEO_REGENERATION_COST}, Available: {current_user.kredit}"
        )
    
    # 5. Create regenerate history entry
    history = ComicRegenerateHistory(
        comic_id=comic.id,
        triggered_by=current_user.id_users,
        old_language=comic.language,
        new_language=target_lang,
        status="QUEUED"
    )
    db.add(history)
    db.flush()  # Get history.id without committing
    history_id = history.id
    
    # 6. Deduct credits (only for non-admin)
    if not is_admin:
        current_user.kredit -= VIDEO_REGENERATION_COST
        db.add(current_user)
    
    # 7. Update comic
    comic.preview_video_url = None
    comic.language = target_lang
    comic.draft_job_status = "PROCESSING"
    comic.video_started_at = datetime.utcnow()
    comic.video_retry_count = (comic.video_retry_count or 0) + 1
    
    # 8. Get comic panels
    panels = db.query(ComicPanel).filter(
        ComicPanel.comic_id == comic_id
    ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
    
    if not panels:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Comic has no panels to regenerate"
        )
    
    # 9. Build panel data
    panel_data = []
    for panel in panels:
        if panel.image_url:
            panel_data.append({
                "image_url": panel.image_url,
                "narration": panel.narration or panel.page_narration or "",
                "dialogue": panel.dialogues or [],
                "description": panel.description or panel.page_description or ""
            })
    
    if not panel_data:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Comic panels don't have images yet"
        )
    
    # 10. Queue video generation
    try:
        task_name = queue_video_generation(
            comic.id,
            panel_data,
            user_id=comic.user_id,
            language=target_lang
        )
        
        # Update history with task ID and status
        history.status = "PROCESSING"
        history.task_id = task_name
        db.add(history)
        
    except Exception as queue_error:
        db.rollback()
        logger.error(f"Failed to queue video for comic {comic_id}: {queue_error}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to queue video generation: {str(queue_error)}"
        )
    
    # 11. Commit all changes
    try:
        db.commit()
        db.refresh(comic)
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to commit regenerate changes: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process regenerate request: {str(e)}"
        )
    
    # 12. Build response
    language_names = {"en": "ENGLISH", "id": "INDONESIAN"}
    
    logger.info(
        f"[REGENERATE] Comic #{comic_id} video regenerated by user {current_user.id_users} "
        f"from language {history.old_language} to {target_lang}"
    )
    
    return {
        "ok": True,
        "message": "Video regeneration queued successfully",
        "data": {
            "comic_id": comic.id,
            "regenerate_history_id": history_id,
            "old_language": history.old_language,
            "new_language": target_lang,
            "narrator_language": language_names.get(target_lang, target_lang.upper()),
            "status": "PROCESSING",
            "task_id": history.task_id,
            "panels_count": len(panel_data),
            "video_cleared": True,
            "estimated_time": "60-120 seconds"
        },
        "cost": {
            "credit_cost": float(VIDEO_REGENERATION_COST) if not is_admin else 0.0,
            "remaining_credits": float(current_user.kredit)
        } if not is_admin else None
    }


@router.get("/comics/{comic_id}/regenerate-history", response_model=dict)
async def get_regenerate_history(
    comic_id: int,
    limit: int = Query(10, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get all regeneration attempts for a comic.
    
    **Parameters:**
    - comic_id: ID of the comic
    - limit: Maximum number of records (default: 10, max: 100)
    
    **Returns:**
    - List of regeneration history entries with status and timing
    """
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Check permission
    is_admin = (current_user.role or "").lower() == "admin"
    if comic.user_id != current_user.id_users and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view this comic"
        )
    
    # Get history
    history_list = db.query(ComicRegenerateHistory).filter(
        ComicRegenerateHistory.comic_id == comic_id
    ).order_by(ComicRegenerateHistory.created_at.desc()).limit(limit).all()
    
    return {
        "ok": True,
        "data": [
            {
                "id": h.id,
                "old_language": h.old_language,
                "new_language": h.new_language,
                "status": h.status,
                "success": h.success,
                "duration_seconds": h.duration_seconds,
                "created_at": h.created_at.isoformat() if h.created_at else None,
                "video_started_at": h.video_started_at.isoformat() if h.video_started_at else None,
                "video_completed_at": h.video_completed_at.isoformat() if h.video_completed_at else None,
                "error_message": h.error_message
            }
            for h in history_list
        ]
    }


@router.get("/comics/{comic_id}/regenerate-history/latest", response_model=dict)
async def get_latest_regenerate_history(
    comic_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get the latest regeneration attempt for a comic.
    
    Useful for UI polling to show real-time status.
    
    **Parameters:**
    - comic_id: ID of the comic
    
    **Returns:**
    - Latest regeneration attempt with is_processing flag
    """
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Check permission
    is_admin = (current_user.role or "").lower() == "admin"
    if comic.user_id != current_user.id_users and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view this comic"
        )
    
    # Get latest
    history = db.query(ComicRegenerateHistory).filter(
        ComicRegenerateHistory.comic_id == comic_id
    ).order_by(ComicRegenerateHistory.created_at.desc()).first()
    
    if not history:
        return {
            "ok": True,
            "data": None
        }
    
    return {
        "ok": True,
        "data": {
            "id": history.id,
            "old_language": history.old_language,
            "new_language": history.new_language,
            "status": history.status,
            "success": history.success,
            "is_processing": history.is_processing,
            "duration_seconds": history.duration_seconds,
            "retry_count": history.retry_count,
            "created_at": history.created_at.isoformat() if history.created_at else None,
            "video_started_at": history.video_started_at.isoformat() if history.video_started_at else None,
            "video_completed_at": history.video_completed_at.isoformat() if history.video_completed_at else None,
            "error_message": history.error_message
        }
    }


@router.get("/comics/{comic_id}/regenerate-stats", response_model=dict)
async def get_regenerate_stats(
    comic_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get regeneration statistics for a comic.
    
    Shows success rate, duration averages, and total attempts.
    
    **Parameters:**
    - comic_id: ID of the comic
    
    **Returns:**
    - Statistics about all regeneration attempts
    """
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Check permission
    is_admin = (current_user.role or "").lower() == "admin"
    if comic.user_id != current_user.id_users and not is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You don't have permission to view this comic"
        )
    
    # Get all history
    history_list = db.query(ComicRegenerateHistory).filter(
        ComicRegenerateHistory.comic_id == comic_id
    ).all()
    
    total = len(history_list)
    success_count = len([h for h in history_list if h.success])
    failed_count = len([h for h in history_list if h.success is False])
    
    # Calculate average duration
    durations = [h.duration_seconds for h in history_list if h.duration_seconds and h.is_completed]
    avg_duration = sum(durations) / len(durations) if durations else 0
    
    success_rate = (success_count / total * 100) if total > 0 else 0
    
    return {
        "ok": True,
        "data": {
            "comic_id": comic_id,
            "total_attempts": total,
            "success_count": success_count,
            "failed_count": failed_count,
            "success_rate_percent": round(success_rate, 2),
            "avg_duration_seconds": round(avg_duration, 2) if avg_duration > 0 else 0,
            "min_duration_seconds": min(durations) if durations else None,
            "max_duration_seconds": max(durations) if durations else None
        }
    }


@router.put("/comics/{comic_id}/toggle-private", response_model=dict)
async def toggle_comic_private(
    comic_id: int,
    is_private: bool = Query(..., description="Set comic to private (true) or public (false)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Toggle comic privacy status.
    
    Sets a comic as private (only visible to owner) or public (visible to all).
    Only the comic owner can toggle this.
    
    **Parameters:**
    - comic_id: ID of the comic
    - is_private: boolean - True to make private, False to make public
    
    **Returns:**
    - Updated comic with new privacy status
    """
    
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comic not found"
        )
    
    # Only owner can toggle privacy
    if comic.user_id != current_user.id_users:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the comic owner can change privacy settings"
        )
    
    # Update privacy status
    old_status = comic.is_private
    comic.is_private = is_private
    comic.updated_at = datetime.utcnow()
    
    try:
        db.commit()
        db.refresh(comic)
        
        status_label = "Private" if is_private else "Public"
        logger.info(f"Comic #{comic_id} ({comic.title}) toggled to {status_label} by user {current_user.id_users}")
        
        return {
            "ok": True,
            "message": f"Comic is now {status_label.lower()}",
            "data": {
                "comic_id": comic.id,
                "title": comic.title,
                "is_private": comic.is_private,
                "status": "PRIVATE" if is_private else "PUBLIC",
                "updated_at": comic.updated_at.isoformat() if comic.updated_at else None
            }
        }
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to toggle private status for comic #{comic_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update privacy settings: {str(e)}"
        )


@router.post("/debug/process-jobs", response_model=dict)
async def debug_process_jobs(
    db: Session = Depends(get_db)
):
    """
    DEBUG ONLY: Manually trigger job processor for script generation.
    This endpoint should be removed in production.
    Normally this runs in background, but this is for testing.
    """
    try:
        from app.services.job_processor import process_script_jobs
        
        logger.info("[DEBUG] Manually triggering script job processor...")
        result = process_script_jobs(db)
        
        return {
            "status": "success",
            "message": "Job processor executed",
            "result": result
        }
    except Exception as e:
        logger.exception(f"[DEBUG] Job processor error: {e}")
        return {
            "status": "error",
            "message": str(e),
            "error": str(e)
        }
        return {
            "status": "error",
            "message": str(e),
            "error": str(e)
        }


@router.post("/comics/{id}/subtitle", response_model=dict)
async def generate_subtitle_post(
    id: int,
    lang: Optional[str] = None,
    force: bool = Query(True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Explicitly trigger subtitle generation for a comic.
    Default force=True to regenerate content.
    """
    # Verify ownership
    comic = db.query(Comic).filter(Comic.id == id, Comic.user_id == current_user.id_users).first()
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found or you don't have permission")
        
    return await get_subtitle_status(id=id, lang=lang, force=force, generate_if_missing=True, db=db)


@router.get("/comics/{id}/subtitles-list", response_model=dict)
async def list_available_subtitles(id: int, db: Session = Depends(get_db)):
    """
    Returns a simple list of available subtitle languages for a comic.
    Robustly handles JSON parsing if stored as string.
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
    
    # Robustly handle subtitles data type
    import json
    subtitles_dict = {}
    if comic.subtitles:
        if isinstance(comic.subtitles, dict):
            subtitles_dict = comic.subtitles
        elif isinstance(comic.subtitles, str):
            try:
                parsed = json.loads(comic.subtitles)
                if isinstance(parsed, dict):
                    subtitles_dict = parsed
                else:
                    logger.warning(f"Subtitles JSON for comic {id} is not a dict: {type(parsed)}")
            except:
                logger.error(f"Failed to parse subtitles JSON string for comic {id}")
    
    return {
        "ok": True,
        "comic_id": id,
        "primary_language": comic.language,
        "available_languages": list(subtitles_dict.keys())
    }


@router.get("/comics/{id}/subtitle", response_model=dict)
async def get_subtitle_status(
    id: int,
    lang: Optional[str] = None,
    force: bool = Query(False),
    generate_if_missing: bool = True,
    db: Session = Depends(get_db)
):
    """
    Get subtitle URL for a comic video.
    Maintains a JSON list of all generated subtitle languages.
    force=True will ignore cached/existing files and regenerate.
    """
    comic = db.query(Comic).filter(Comic.id == id).first()
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
        
    # Determine target language
    comic_lang = (comic.language or 'id').strip().lower()
    target_lang = (lang or comic_lang).strip().lower()
    
    # Standardize common language input
    if target_lang in ['malaysia', 'melayu']: target_lang = 'ms'
    if target_lang in ['arab', 'arabic']: target_lang = 'ar'
    
    if not comic.preview_video_url:
        return {
            "ok": True,
            "has_subtitle": False,
            "message": "Video not generated yet",
            "subtitle_url": None
        }
        
    # Robustly handle subtitles data type from DB
    import json
    current_subtitles = {}
    db_val = comic.subtitles
    logger.info(f"DEBUG: Comic {id} subtitles raw type: {type(db_val)}")
    
    if db_val:
        if isinstance(db_val, dict):
            current_subtitles = db_val
        elif isinstance(db_val, str):
            try:
                parsed = json.loads(db_val)
                if isinstance(parsed, dict):
                    current_subtitles = parsed
                else:
                    logger.warning(f"DEBUG: Parsed JSON for comic {id} is {type(parsed)}, not dict")
            except Exception as e:
                logger.error(f"DEBUG: Failed to parse subtitles JSON string for comic {id}: {e}")
                
    if not isinstance(current_subtitles, dict):
        logger.warning(f"DEBUG: current_subtitles ended up as {type(current_subtitles)}, forcing to dict")
        current_subtitles = {}
    
    logger.info(f"DEBUG: current_subtitles keys: {list(current_subtitles.keys())}")
    
    # Determine subtitle filename (needed for both cache check and generation)
    video_url = comic.preview_video_url
    if target_lang == comic_lang:
        subtitle_filename = "cinematic.vtt"
    else:
        subtitle_filename = f"cinematic_{target_lang}.vtt"
        
    subtitle_url = video_url.rsplit("/", 1)[0] + "/" + subtitle_filename
                
    # SKIP CACHE IF FORCE IS TRUE
    if not force:
        # 1. Check current JSON record in DB
        if target_lang in current_subtitles:
            return {
                "ok": True,
                "has_subtitle": True,
                "subtitle_url": current_subtitles[target_lang],
                "language": target_lang,
                "generated_now": False,
                "source": "db_record"
            }


        # 2. Check if file exists in GCS (for files generated before JSON tracking)
        import requests
        try:
            head_resp = requests.head(subtitle_url, timeout=2)
            if head_resp.status_code == 200:
                 # Sync back to DB
                 new_subs = current_subtitles.copy()
                 new_subs[target_lang] = subtitle_url
                 
                 # Also update primary pointer if it's the comic's original language
                 if target_lang == comic_lang:
                     comic.subtitle_url = subtitle_url
                     
                 from sqlalchemy.orm.attributes import flag_modified
                 comic.subtitles = new_subs
                 flag_modified(comic, "subtitles")
                 db.commit()
                     
                 return {
                    "ok": True,
                    "has_subtitle": True,
                    "subtitle_url": subtitle_url,
                    "language": target_lang,
                    "generated_now": False,
                    "source": "gcs_sync"
                }
        except Exception:
            pass 
        
    if not generate_if_missing:
        return {
            "ok": True,
            "has_subtitle": False,
            "subtitle_url": None,
            "message": "Subtitle not found"
        }
        
    # 4. GENERATE ON-THE-FLY
    try:
        logger.info(f"Generating subtitle for comic {id} (target: {target_lang}, original: {comic_lang}, force={force})...")
        from app.models.comic_panel import ComicPanel
        panels = db.query(ComicPanel).filter(
            ComicPanel.comic_id == id
        ).order_by(ComicPanel.page_number, ComicPanel.panel_number).all()
        
        if not panels:
            raise HTTPException(status_code=400, detail="No panels found")
            
        import video_generator
        from app.utils.translator import translate_batch
        
        # Prepare content for generation
        panels_for_vtt = []
        panel_durations = []
        
        # Collect text to translate if needed
        texts_to_translate = []
        
        # DETECT ACTUAL LANGUAGE OF CONTENT (don't trust DB metadata blindly)
        # Sample first few panels to detect actual language
        sample_text = ""
        for p in panels[:3]:  # Check first 3 panels
            narr = p.narration or p.page_narration or ""
            sample_text += " " + narr
            if len(sample_text) > 100:
                break
        
        detected_lang = comic_lang  # Default to DB value
        if len(sample_text.strip()) > 30:
            try:
                from langdetect import detect
                detected_lang = detect(sample_text)
                logger.info(f"🔍 Language Detection: DB says '{comic_lang}', but content detected as '{detected_lang}'")
                
                # If mismatch, use detected language as source
                if detected_lang != comic_lang:
                    logger.warning(f"⚠️ Language mismatch! DB='{comic_lang}' but detected='{detected_lang}'. Using detected language.")
                    comic_lang = detected_lang  # Override with detected
            except Exception as e:
                logger.warning(f"Language detection failed: {e}, using DB value '{comic_lang}'")
        
        needs_translation = (target_lang != comic_lang)
        logger.info(f"📝 Subtitle generation: source='{comic_lang}', target='{target_lang}', needs_translation={needs_translation}")
        
        for p in panels:
            narration = p.narration or p.page_narration or ""
            # Ensure p.dialogues is a list/dict if possible
            dialogues = p.dialogues or []
            if isinstance(dialogues, str):
                import json
                try: dialogues = json.loads(dialogues)
                except: pass
            
            panels_for_vtt.append({
                "narration": narration,
                "dialogue": dialogues
            })
            
            if needs_translation:
                # Add narration
                texts_to_translate.append(narration)
                
                # Add dialogue combined
                if isinstance(dialogues, list):
                    dial_text_list = []
                    for d in dialogues:
                        if isinstance(d, dict):
                            dial_text_list.append(str(d.get('text', d)))
                        else:
                            dial_text_list.append(str(d))
                    texts_to_translate.append(" || ".join(dial_text_list))
                else:
                    texts_to_translate.append(str(dialogues))
            
            if p.audio_duration:
                panel_durations.append(float(p.audio_duration) + 1.0)
            else:
                text_len = len(narration) + len(str(dialogues))
                est = 1.0 + (text_len * 0.07)
                panel_durations.append(max(est, 3.0))
                
        if needs_translation:
            logger.info(f"🌐 Translating {len(texts_to_translate)} items from '{comic_lang}' to '{target_lang}'")
            logger.info(f"📝 Sample text to translate: {texts_to_translate[0][:100] if texts_to_translate else 'NONE'}...")
            
            try:
                # USE STRICT MODE to ensure we don't save broken/untranslated files
                translated_texts = translate_batch(texts_to_translate, target_lang, source_lang=comic_lang, strict=True)
                
                # VERIFY TRANSLATION ACTUALLY HAPPENED
                if translated_texts and len(translated_texts) > 0:
                    sample_original = texts_to_translate[0][:100]
                    sample_translated = translated_texts[0][:100]
                    logger.info(f"✅ Translation result sample:")
                    logger.info(f"   Original: {sample_original}")
                    logger.info(f"   Translated: {sample_translated}")
                    
                    # Check if translation actually changed the text
                    if sample_original == sample_translated:
                        logger.warning(f"⚠️ WARNING: Translation returned same text! Google Translate might have failed.")
                else:
                    logger.error(f"❌ Translation returned empty result!")
                    
            except Exception as e:
                logger.error(f"Subtitle translation failed: {e}")
                # Don't save bad file, return error or fallback
                raise HTTPException(status_code=500, detail=f"Translation failed: {str(e)}")
            
            if len(translated_texts) == len(texts_to_translate):
                logger.info(f"📋 Applying {len(translated_texts)} translated texts to {len(panels_for_vtt)} panels...")
                idx = 0
                for panel_idx, p_vtt in enumerate(panels_for_vtt):
                    original_narr = p_vtt["narration"]
                    p_vtt["narration"] = translated_texts[idx]
                    logger.debug(f"  Panel {panel_idx} narration: '{original_narr[:50]}...' -> '{translated_texts[idx][:50]}...'")
                    idx += 1
                    
                    dial_trans = translated_texts[idx]
                    split_dialogue = dial_trans.split(" || ")
                    p_vtt["dialogue"] = split_dialogue
                    
                    # Debug logging for first panel
                    if panel_idx == 0:
                        logger.info(f"DEBUG Panel 0 dialogue:")
                        logger.info(f"   Translated string: '{dial_trans}'")
                        logger.info(f"   After split: {split_dialogue}")
                    
                    idx += 1
                    
                logger.info(f"Successfully applied all translations to panels_for_vtt")
            else:
                logger.warning(f"Translation count mismatch: expected {len(texts_to_translate)}, got {len(translated_texts)}")
                
        import tempfile
        import os
        
        # VERIFY: Log first panel to confirm translation was applied
        if panels_for_vtt:
            logger.info(f"VERIFICATION: First panel before VTT generation:")
            logger.info(f"   Narration: {panels_for_vtt[0].get('narration', '')[:100]}...")
            logger.info(f"   Dialogue: {panels_for_vtt[0].get('dialogue', [])}")
        
        with tempfile.NamedTemporaryFile(suffix=".vtt", delete=False) as tmp:
            tmp_path = tmp.name
        success = video_generator.generate_vtt_subtitle(panels_for_vtt, panel_durations, tmp_path)
        if not success: raise Exception("Failed to write VTT file")
        with open(tmp_path, "rb") as f: vtt_content = f.read()
        try: os.remove(tmp_path)
        except: pass
        
        from app.services.google_storage_service import GoogleStorageService
        gcs = GoogleStorageService()
        gcs_path = f"comics/videos/{id}/{subtitle_filename}"
        public_url = gcs.upload_file(file_content=vtt_content, destination_path=gcs_path, content_type="text/vtt; charset=utf-8", make_public=True)
            
        # Update DB Record
        new_subs = current_subtitles.copy()
        new_subs[target_lang] = public_url
        
        from sqlalchemy.orm.attributes import flag_modified
        comic.subtitles = new_subs
        flag_modified(comic, "subtitles")
        
        if target_lang == comic_lang:
            comic.subtitle_url = public_url
            
        db.commit()
        
        return {
            "ok": True,
            "has_subtitle": True,
            "subtitle_url": public_url,
            "language": target_lang,
            "generated_now": True,
            "translated": needs_translation
        }
        
    except Exception as e:
        logger.exception(f"Failed to generate subtitle for comic {id}: {e}")
        return {"ok": False, "has_subtitle": False, "error": str(e)}
