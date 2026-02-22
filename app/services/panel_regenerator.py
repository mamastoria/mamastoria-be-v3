
import logging
import time
import uuid
from datetime import datetime
from io import BytesIO
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session
from app.models.comic import Comic
from app.models.comic_panel import ComicPanel
from app.core.database import get_db
import core
from PIL import Image

logger = logging.getLogger(__name__)

# Re-use core constants or define new ones for single panel
SINGLE_PANEL_WIDTH = 360 # 1080 / 3
SINGLE_PANEL_HEIGHT = 540 # 1620 / 3

def regenerate_panel(
    db: Session, 
    comic_id: int, 
    page_number: int, 
    panel_number: int, 
    prompt_override: Optional[str] = None
) -> Dict[str, Any]:
    """
    Regenerate a single panel image.
    1. Fetch comic & panel data.
    2. Load job metadata (for consistency/style).
    3. Build prompt for single image.
    4. Call AI.
    5. Upload to GCS.
    6. Update DB.
    """
    logger.info(f"Regenerating panel: Comic {comic_id}, Page {page_number}, Panel {panel_number}")

    # 1. Fetch Data
    comic = db.query(Comic).filter(Comic.id == comic_id).first()
    if not comic:
        raise ValueError(f"Comic {comic_id} not found")

    panel = db.query(ComicPanel).filter(
        ComicPanel.comic_id == comic_id,
        ComicPanel.page_number == page_number,
        ComicPanel.panel_number == panel_number
    ).first()

    if not panel:
        raise ValueError(f"Panel {page_number}-{panel_number} not found for comic {comic_id}")

    # 2. Try to load job context for consistency (style, characters)
    job_data = core.get_job(str(comic_id))
    global_data = {}
    if job_data:
        # Depending on structure, global might be at top level or inside script
        # core.make_two_part_script returns a structure with 'global'. 
        # When saved as job, it might differ. Let's inspect core.py logic or just be safe.
        # Usually job.json is the script itself + status.
        global_data = job_data.get("global") or {}
    
    # If global_data is empty, try to reconstruction from DB
    if not global_data:
        # Minimal reconstruction
        sid, st = core.get_style(comic.style)
        global_data = {
            "comic_title": comic.title,
            "style": {
               "style_id": sid,
               "style_label": st["label"],
               "art_style": st["art_style"],
               "color_mood": st["color_mood"],
               "line_style": st["line_style"],
               "camera": st["camera"]
            }
        }

    # 3. Build Prompt
    # We want a single image prompt. We can reuse parts of core.build_image_prompt_3x3 
    # but strictly for one panel.
    
    # Extract Character Bible
    characters = global_data.get("characters", [])
    char_bible_lines = []
    for c in characters:
        if isinstance(c, dict):
            char_bible_lines.append(
                f"- {c.get('name')}: {c.get('appearance')}; {c.get('outfit')}"
            )
    char_bible = "\n".join(char_bible_lines)

    # Style
    style_data = global_data.get("style", {})
    
    # Panel Content
    # Use prompt_override if provided, else build from DB
    context = prompt_override or panel.description or panel.page_description or ""
    narration = panel.narration or ""
    dialogues = panel.dialogues or []
    if isinstance(dialogues, list):
        dialogue_text = " ".join([str(d) for d in dialogues])
    else:
        dialogue_text = str(dialogues)

    prompt = f"""
Create a SINGLE COMIC PANEL image (Portrait 2:3 ratio).

STORY CONTEXT:
Comic Title: {comic.title}
Current Scene: Page {page_number}, Panel {panel_number}

STYLE (MUST FOLLOW):
- Art Style: {style_data.get('art_style')}
- Color/Mood: {style_data.get('color_mood')}
- Line Style: {style_data.get('line_style')}

CHARACTER BIBLE (CONSISTENCY IS KEY):
{char_bible}

PANEL VISUAL INSTRUCTION:
{context}

DIALOGUE/TEXT CONTEXT (Do not render text unless asked, just for expression/mood):
"{dialogue_text}"
Narration: "{narration}"

TECHNICAL RULES:
- Aspect Ratio: 2:3 (Vertical Portrait)
- Resolution: High Quality
- FULL BLEED: No white borders, image fills the canvas.
- COMPOSITION: Focus on the action/subject described in 'Page Context'. 
- This is ONE panel of a comic page.

OUTPUT: Single image file.
"""
    logger.info(f"Regeneration Prompt: {prompt[:200]}...")

    # 4. Call AI
    # We use the same model as core (Gemini Image)
    # We can reuse vertex_generate_content from core
    try:
        data = core.vertex_generate_content(
            model=core.IMAGE_MODEL,
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
            generation_config={
                "temperature": 0.4, # Slightly higher for variation? Or 0 for adherence? 0 is safer.
                "candidateCount": 1,
                "responseModalities": ["IMAGE"],
            },
            safety_settings=core.DEFAULT_SAFETY_SETTINGS,
            timeout_s=120,
        )
    except Exception as e:
        logger.error(f"AI Generation failed: {e}")
        raise RuntimeError(f"AI Generation failed: {e}")

    # Extract Image
    imgs = core.extract_inline_images_from_response(data)
    if not imgs:
        raise RuntimeError("No image returned from AI")
    
    mime, img_bytes = imgs[0]
    
    # 5. Upload to GCS
    # We need a unique path for this new panel to avoid browser caching issues with old URL
    # or overwriting if we want versioning. But overwriting is cleaner for DB.
    # Check if we should append timestamp
    timestamp = int(time.time())
    gcs_path = f"comics/panels/{comic_id}/regen_p{page_number}_PN{panel_number}_{timestamp}.png"
    
    public_url = core.upload_image_to_gcs(img_bytes, gcs_path, content_type=mime)
    if not public_url:
        raise RuntimeError("Failed to upload regenerated image to GCS")

    # 6. Update DB
    old_url = panel.image_url
    panel.image_url = public_url
    # Update description if override was used? Maybe not, keep original intent unless explicit.
    if prompt_override:
        # Optional: update description to match the prompt used? 
        # User might be refining the prompt.
        panel.description = prompt_override
    
    panel.updated_at = datetime.now()
    db.commit()

    logger.info(f"Panel regenerated successfully. New URL: {public_url}")

    return {
        "success": True,
        "new_image_url": public_url,
        "old_image_url": old_url,
        "prompt_used": prompt
    }
