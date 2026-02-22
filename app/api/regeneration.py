
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.orm import Session
from app.core.dependencies import get_db, get_current_user
from app.models.user import User
from app.services import panel_regenerator
import logging

router = APIRouter()
logger = logging.getLogger(__name__)

class RegeneratePanelRequest(BaseModel):
    comic_id: int
    page_number: int
    panel_number: int
    prompt_override: Optional[str] = Field(None, description="Optional custom prompt to refine the image")

@router.post("/api/v1/regenerate-panel")
def regenerate_single_panel(
    req: RegeneratePanelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Regenerate a specific panel's image.
    
    - **comic_id**: ID of the comic
    - **page_number**: Page number (1 or 2)
    - **panel_number**: Panel number (1-9)
    - **prompt_override**: (Optional) New description for the panel
    """
    
    # Authorization: Ensure user owns the comic or is admin
    # We should fetch comic to check ownership, but service does fetching too.
    # Let's check ownership here for security layers.
    from app.models.comic import Comic
    comic = db.query(Comic).filter(Comic.id == req.comic_id).first()
    
    if not comic:
        raise HTTPException(status_code=404, detail="Comic not found")
        
    # Check ownership
    # Assuming 'role' attribute exists on User, or we check ID
    is_admin = str(current_user.role).lower() == "admin" if hasattr(current_user, 'role') else False
    if comic.user_id != current_user.id_users and not is_admin:
        raise HTTPException(status_code=403, detail="Not authorized to edit this comic")

    try:
        result = panel_regenerator.regenerate_panel(
            db=db,
            comic_id=req.comic_id,
            page_number=req.page_number,
            panel_number=req.panel_number,
            prompt_override=req.prompt_override
        )
        return result
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        logger.exception("Regeneration failed")
        raise HTTPException(status_code=500, detail=str(e))
