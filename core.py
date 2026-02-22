# core.py
from __future__ import annotations

import os
import re
import json
import base64
import logging
import threading
import time
import uuid
import asyncio
import random
from io import BytesIO
import json_repair  # Robust JSON parser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest

from PIL import Image
import cv2
import numpy as np

# PDF
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

import requests # For calling microservices




# ============================================================
# LOGGING
# ============================================================
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("nanobanana_core")


# ============================================================
# ENV
# ============================================================
def _env(name: str, default: str) -> str:
    return (os.getenv(name, default) or default).strip()


def _project_id() -> str:
    """
    Resolve project id safely.
    Priority:
    - GOOGLE_CLOUD_PROJECT (recommended)
    - GCLOUD_PROJECT
    - GOOGLE_PROJECT
    - PROJECT_ID (legacy support)
    """
    pid = (
        os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        or os.getenv("GCLOUD_PROJECT", "").strip()
        or os.getenv("GOOGLE_PROJECT", "").strip()
        or os.getenv("PROJECT_ID", "").strip()
        or "nanobananacomic-482111"  # Fallback
    )
    if not pid:
        # Should not happen with fallback
        print("WARNING: Project ID not found in env, using default.")
        return "nanobananacomic-482111"
    # For local development, skip placeholder validation
    # if "NAMA_PROJECT" in pid.upper():
    #     raise RuntimeError(f"Invalid placeholder project id detected: {pid}")
    return pid


PROJECT_ID = _project_id()

# ✅ Vertex should be regional (us-central1 is primary; global is slower/prone to 429)
VERTEX_LOCATION = _env("VERTEX_LOCATION", "us-central1")

# Gemini 2.5 Pro (Verified from user screenshot) + Imagen 3
TEXT_MODEL = _env("TEXT_MODEL", "gemini-2.5-pro")
IMAGE_MODEL = _env("IMAGE_MODEL", "gemini-3-pro-image-preview")  # Switched to Imagen 3 for stable image generation (Gemini 3 Pro Image Preview was unstable)
#img old gemini-3-pro-image-preview
PARTS = 2
PANELS_PER_PART = 9
TOTAL_PANELS = PARTS * PANELS_PER_PART

TARGET_CANVAS = _env("TARGET_CANVAS", "portrait")
TARGET_AR = _env("TARGET_AR", "2:3")
CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1620
PANEL_WIDTH = CANVAS_WIDTH // 3  # 360px
PANEL_HEIGHT = CANVAS_HEIGHT // 3  # 540px
GUTTER_WIDTH = 0

# Option B requires text-in-image (caption + speech bubble inside the image)
NO_TEXT_IN_IMAGE = _env("NO_TEXT_IN_IMAGE", "0") == "1"
if NO_TEXT_IN_IMAGE:
    logger.warning("NO_TEXT_IN_IMAGE=1 detected, but Option B requires text in image. Set NO_TEXT_IN_IMAGE=0.")

TEXT_MAX_TOKENS = int(_env("TEXT_MAX_TOKENS", "4096"))
AIP_BASE = "https://aiplatform.googleapis.com/v1"

logger.info(
    "BOOT >> project=%s location=%s text_model=%s image_model=%s",
    PROJECT_ID,
    VERTEX_LOCATION,
    TEXT_MODEL,
    IMAGE_MODEL,
)

# GCS Storage Configuration
GCS_BUCKET_NAME = _env("GOOGLE_BUCKET_NAME", "nanobanana-storage")
GCS_PANEL_PREFIX = "comics/panels"  # panels stored at: comics/panels/{job_id}/...
GCS_PDF_PREFIX = "comics/pdfs"
GCS_GRID_PREFIX = "comics/grids"

BASE_DIR = Path(__file__).resolve().parent
EXPORT_DIR = BASE_DIR / "exports"
EXPORT_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# GCS UPLOAD HELPERS
# ============================================================
def _get_gcs_client():
    """Get GCS client using ADC or service account."""
    try:
        from google.cloud import storage as gcs_storage
        return gcs_storage.Client(project=PROJECT_ID)
    except Exception as e:
        logger.warning(f"Failed to create GCS client: {e}")
        return None


def upload_image_to_gcs(
    image_bytes: bytes,
    gcs_path: str,
    content_type: str = "image/png"
) -> Optional[str]:
    """
    Upload image bytes to GCS bucket.
    Returns public URL or None if failed.
    
    Path format: comics/panels/{job_id}/part{part_no}_panel{panel_idx}.png
    """
    client = _get_gcs_client()
    if not client:
        logger.warning("GCS client not available, skipping upload")
        return None
    
    try:
        bucket = client.bucket(GCS_BUCKET_NAME)
        blob = bucket.blob(gcs_path)
        blob.upload_from_string(image_bytes, content_type=content_type)
        blob.make_public()
        
        public_url = f"https://storage.googleapis.com/{GCS_BUCKET_NAME}/{gcs_path}"
        logger.info(f"Uploaded to GCS: {public_url}")
        return public_url
    except Exception as e:
        logger.warning(f"GCS upload failed for {gcs_path}: {e}")
        return None


def upload_panel_to_gcs(
    job_id: str,
    part_no: int,
    panel_idx: int,
    panel_img: Image.Image
) -> Optional[str]:
    """
    Upload a single panel image to GCS.
    Returns the public URL.
    
    Storage path: comics/panels/{job_id}/part{part_no}_panel{panel_idx}.png
    """
    buf = BytesIO()
    panel_img.save(buf, format="PNG")
    img_bytes = buf.getvalue()
    
    gcs_path = f"{GCS_PANEL_PREFIX}/{job_id}/part{part_no}_panel{panel_idx:02d}.png"
    return upload_image_to_gcs(img_bytes, gcs_path)


def upload_grid_to_gcs(
    job_id: str,
    part_no: int,
    grid_img: Image.Image
) -> Optional[str]:
    """
    Upload full grid page image to GCS.
    Returns the public URL.
    
    Storage path: comics/grids/{job_id}/part{part_no}_grid.png
    """
    buf = BytesIO()
    grid_img.save(buf, format="PNG")
    img_bytes = buf.getvalue()
    
    gcs_path = f"{GCS_GRID_PREFIX}/{job_id}/part{part_no}_grid.png"
    return upload_image_to_gcs(img_bytes, gcs_path)


def get_panel_gcs_url(job_id: str, part_no: int, panel_idx: int) -> str:
    """Get the expected GCS URL for a panel (for database storage)."""
    return f"https://storage.googleapis.com/{GCS_BUCKET_NAME}/{GCS_PANEL_PREFIX}/{job_id}/part{part_no}_panel{panel_idx}.png"


def get_cover_url(job_id: str) -> str:
    """Get the cover URL (Panel 1 from Part 1)."""
    return get_panel_gcs_url(job_id, 1, 0)


def upload_panels_parallel(
    job_id: str,
    part_no: int,
    panel_images: List[Image.Image],
    max_workers: int = 9  # OPTIMIZED: Increased from 4 to 9 (one per panel)
) -> List[Optional[str]]:
    """
    Upload multiple panels in PARALLEL for faster processing.
    
    Args:
        job_id: Job ID
        part_no: Part number (1 or 2)
        panel_images: List of PIL Image objects
        max_workers: Number of parallel upload threads
        
    Returns:
        List of GCS URLs (or None for failed uploads)
    """
    import concurrent.futures
    
    def upload_single(args):
        panel_idx, panel_img = args
        return upload_panel_to_gcs(job_id, part_no, panel_idx, panel_img)
    
    # Create list of (index, image) tuples
    indexed_panels = list(enumerate(panel_images))
    
    # Upload in parallel
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        urls = list(executor.map(upload_single, indexed_panels))
    
    successful = len([u for u in urls if u])
    logger.info(f"Parallel upload: {successful}/{len(panel_images)} panels uploaded for part {part_no}")
    
    return urls


# ============================================================
# JOB PERSISTENCE (disk) — survive reload/restart
# ============================================================
def _job_file(job_id: str) -> Path:
    return EXPORT_DIR / f"job_{job_id}.json"


def _save_job_to_disk(job: Dict[str, Any]) -> None:
    """
    Persist job state so /api/job, /api/read, /api/pdf survive reload.
    """
    try:
        _job_file(job["job_id"]).write_text(
            json.dumps(job, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        logger.exception("Failed to save job to disk")


def _load_job_from_disk(job_id: str) -> Optional[Dict[str, Any]]:
    try:
        p = _job_file(job_id)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("Failed to load job from disk")
        return None


# ============================================================
# FILE HELPERS for full-page preview
# ============================================================
def _grid_png_path(job_id: str, part_no: int) -> Path:
    # konsisten & mudah ditebak
    return EXPORT_DIR / f"nanobanana_grid_{job_id}_part{int(part_no)}.png"


def _safe_unlink(path_str: Optional[str]) -> None:
    if not path_str:
        return
    try:
        Path(path_str).unlink(missing_ok=True)
    except Exception:
        pass


def _cleanup_preview_files_from_job(job: Dict[str, Any]) -> None:
    """
    Hapus file preview full-page (grid png) yang disimpan per part.
    """
    try:
        for k in ("part1", "part2"):
            part = job.get(k)
            if isinstance(part, dict):
                _safe_unlink(part.get("grid_path"))
    except Exception:
        pass


# ============================================================
# COMIC STYLES - Synced with production database
# ============================================================
# Style keys can be either string ID (e.g., "1", "2") or legacy keys (e.g., "modern_clean")
# Frontend sends numeric IDs from database, we map them to visual descriptors
COMIC_STYLES: Dict[str, Dict[str, str]] = {
    # === Database ID-based styles (from production) ===
    "1": {
        "label": "Realistic",
        "art_style": "photorealistic comic illustration, detailed faces, lifelike proportions, realistic lighting and shadows",
        "color_mood": "natural colors, realistic skin tones, subtle gradients, cinematic lighting",
        "line_style": "fine detailed lines, realistic textures, minimal outlines",
        "camera": "realistic perspective, natural composition, portrait-like framing",
        "notes": "Best for realistic storytelling, drama, and mature themes.",
    },
    "2": {
        "label": "Cartoon",
        "art_style": "classic 2D cartoon style, simple expressive characters, flat cel-shading, clean digital illustration",
        "color_mood": "bright vibrant colors, cheerful palette, even lighting",
        "line_style": "bold clean outlines, thick strokes, smooth curves",
        "camera": "clear character-focused angles, fun and bouncy poses",
        "notes": "Classic 2D comic look, very readable on mobile.",
    },
    "3": {
        "label": "Semi-Realistic",
        "art_style": "semi-realistic illustration, stylized faces with realistic proportions, detailed backgrounds",
        "color_mood": "balanced colors, realistic lighting with artistic flair, soft shadows",
        "line_style": "medium weight lines, blend of realistic and stylized",
        "camera": "cinematic framing, balanced compositions, clear focal points",
        "notes": "Great balance between realism and stylization.",
    },
    "4": {
        "label": "Manga",
        "art_style": "Japanese manga style, expressive big eyes, dynamic speed lines, halftone shading",
        "color_mood": "black and white with screentones, high contrast, dramatic shadows",
        "line_style": "fine manga inking, varied line weight, detailed hair",
        "camera": "dramatic angles, action-ready panels, emotional close-ups",
        "notes": "Authentic manga look; great for action, romance, and drama.",
    },
    "5": {
        "label": "American Style",
        "art_style": "American comic book style, heroic proportions, dynamic poses, detailed musculature",
        "color_mood": "bold saturated colors, dramatic lighting, high contrast",
        "line_style": "bold ink outlines, classic crosshatching, strong shadows",
        "camera": "hero shots, dramatic low angles, action compositions",
        "notes": "Classic superhero comic aesthetic.",
    },
    "6": {
        "label": "Ghibli",
        "art_style": "Studio Ghibli inspired, soft watercolor feel, detailed backgrounds, warm nostalgic atmosphere",
        "color_mood": "soft pastel palette, warm golden lighting, dreamy atmosphere",
        "line_style": "gentle pencil-like lines, organic shapes, flowing hair",
        "camera": "wide scenic shots, peaceful compositions, nature-focused framing",
        "notes": "Perfect for magical, heartwarming family stories.",
    },
    "7": {
        "label": "Disney Style",
        "art_style": "Disney animation style, expressive characters, appealing design, magical feel",
        "color_mood": "vibrant rich colors, magical lighting, sparkle effects",
        "line_style": "smooth flowing lines, elegant curves, clean shapes",
        "camera": "cinematic framing, character-focused, emotional moments",
        "notes": "Magical fairy tale aesthetic, great for princess and adventure stories.",
    },
    "8": {
        "label": "Chibi Style",
        "art_style": "chibi/super-deformed style, oversized heads, tiny bodies, extremely cute expressions",
        "color_mood": "bright kawaii colors, pink and pastel palette, sparkles",
        "line_style": "simple clean lines, minimal details, rounded shapes",
        "camera": "cute poses, comedic angles, expressive reactions",
        "notes": "Super cute style for comedy and slice of life.",
    },
    "9": {
        "label": "Noir Style",
        "art_style": "film noir style, dramatic shadows, moody atmosphere, detective aesthetic",
        "color_mood": "black and white or sepia, heavy shadows, high contrast, dramatic lighting",
        "line_style": "bold shadows, stark contrasts, minimal mid-tones",
        "camera": "dutch angles, dramatic lighting, mysterious compositions",
        "notes": "Perfect for mystery and thriller stories.",
    },
    "10": {
        "label": "Watercolor Style",
        "art_style": "watercolor storybook illustration, soft washes, hand-painted feel, artistic textures",
        "color_mood": "pastel warm colors, soft gradients, paper texture visible",
        "line_style": "gentle sketch lines, painterly edges, flowing washes",
        "camera": "storybook framing, calm peaceful compositions",
        "notes": "Soft and emotional, perfect for family and bedtime stories.",
    },
    "11": {
        "label": "Pixel Art",
        "art_style": "retro pixel art style, 16-bit aesthetic, blocky shapes, nostalgic gaming look",
        "color_mood": "limited color palette, retro game colors, dithering patterns",
        "line_style": "pixelated edges, no anti-aliasing, sharp pixels",
        "camera": "side-scrolling game view, classic game compositions",
        "notes": "Nostalgic gaming aesthetic, great for adventure stories.",
    },
    "12": {
        "label": "Graffiti Style",
        "art_style": "urban graffiti art style, street art aesthetic, bold tags, spray paint effects",
        "color_mood": "vibrant neon colors, urban palette, spray paint gradients",
        "line_style": "bold graffiti outlines, dripping paint, raw edges",
        "camera": "street-level perspective, urban compositions, dynamic angles",
        "notes": "Edgy urban style, great for teen and street stories.",
    },
    "13": {
        "label": "Minimalist Style",
        "art_style": "minimalist illustration, simple shapes, clean design, essential elements only",
        "color_mood": "limited color palette, flat colors, lots of white space",
        "line_style": "simple thin lines, geometric shapes, clean edges",
        "camera": "clean compositions, focused framing, simple backgrounds",
        "notes": "Clean modern aesthetic, easy to read on mobile.",
    },
    "14": {
        "label": "Fantasy Style",
        "art_style": "epic fantasy illustration, magical atmosphere, detailed environments, mythical creatures",
        "color_mood": "rich jewel tones, magical glows, ethereal lighting",
        "line_style": "detailed linework, ornate patterns, flowing designs",
        "camera": "epic wide shots, dramatic landscapes, mystical framing",
        "notes": "Perfect for fantasy adventure and magical stories.",
    },
    "15": {
        "label": "Romance Style",
        "art_style": "shoujo manga romance style, beautiful characters, sparkly atmosphere, dreamy feel",
        "color_mood": "soft pink and pastel palette, rose petals, glowing lighting",
        "line_style": "delicate fine lines, flowing hair, soft features",
        "camera": "romantic close-ups, emotional moments, soft focus",
        "notes": "Perfect for love stories and romantic drama.",
    },
    "16": {
        "label": "Cartoon 3D",
        "art_style": "3D cartoon animation style, Pixar-like characters, rounded shapes, appealing design",
        "color_mood": "vibrant 3D lighting, soft subsurface scattering, cheerful colors",
        "line_style": "no outlines, 3D render with clean edges, smooth surfaces",
        "camera": "3D camera angles, cinematic depth of field, character focus",
        "notes": "Modern 3D animation look, family-friendly.",
    },
    # === Legacy keys for backward compatibility ===
    "modern_clean": {
        "label": "Modern Clean (default)",
        "art_style": "clean modern comic, crisp shapes, readable facial expressions",
        "color_mood": "bright balanced, cinematic warm highlights",
        "line_style": "clean ink lines, sharp edges",
        "camera": "simple cinematic framing, clear focal points",
        "notes": "Best all-around, safe for phone readability.",
    },
    "manga_bw": {
        "label": "Manga B&W",
        "art_style": "Japanese manga style, expressive faces, dynamic speed lines, halftone shading",
        "color_mood": "black and white, high contrast, halftone dots",
        "line_style": "fine manga inking, varied line weight",
        "camera": "dramatic angles, action-ready panels",
        "notes": "Monochrome look; strong emotion/action.",
    },
    "pixar_3d": {
        "label": "3D Animated",
        "art_style": "high-quality 3D animated film still, soft materials, appealing characters",
        "color_mood": "vibrant cinematic lighting, soft glow",
        "line_style": "no ink outlines; 3D render edges",
        "camera": "cinematic depth of field, friendly close-ups",
        "notes": "Feels like movie frames; cute & family-friendly.",
    },
    "watercolor_storybook": {
        "label": "Watercolor Storybook",
        "art_style": "storybook illustration, watercolor wash, hand-painted feel",
        "color_mood": "pastel warm, soft gradients, paper texture",
        "line_style": "gentle sketch lines, painterly edges",
        "camera": "storybook framing, calm compositions",
        "notes": "Soft, emotional, cocok buat kisah keluarga.",
    },
    "retro_american": {
        "label": "Retro American (Golden Age)",
        "art_style": "retro American comic, bold shapes, vintage printing vibe",
        "color_mood": "limited palette, slightly desaturated, print texture",
        "line_style": "bold ink outlines, classic crosshatching",
        "camera": "classic hero shots, strong silhouettes",
        "notes": "Keren buat poster panel #1 yang 'buku cerita klasik'.",
    },
}
DEFAULT_STYLE_ID = "2"  # Cartoon as default (most versatile for family stories)


def get_style(style_id: Optional[str]) -> Tuple[str, Dict[str, str]]:
    """
    Get style configuration by ID or key.
    
    Args:
        style_id: Can be numeric ID from database (e.g., "1", "2", 1, 2) 
                  or legacy key (e.g., "modern_clean", "manga_bw")
    
    Returns:
        Tuple of (style_id, style_config_dict)
    """
    # Convert to string and strip whitespace
    sid = str(style_id or "").strip() or DEFAULT_STYLE_ID
    
    # Check if style exists
    if sid not in COMIC_STYLES:
        logger.warning(f"Style '{sid}' not found, falling back to default '{DEFAULT_STYLE_ID}'")
        sid = DEFAULT_STYLE_ID
    
    return sid, COMIC_STYLES[sid]


# ============================================================
# COMIC NUANCES / GENRES - Synced with production database
# ============================================================
# Genre keys can be either string ID (e.g., "1", "2") or legacy keys (e.g., "comedy")
# Frontend sends numeric IDs from database, we map them to labels and rules
COMIC_NUANCES: Dict[str, Dict[str, str]] = {
    # === Database ID-based genres (from production) ===
    "1": {
        "label": "Fiksi Keluarga",
        "description": "Cerita tentang keluarga, hubungan orangtua-anak, nilai-nilai keluarga",
    },
    "2": {
        "label": "Slice of Life",
        "description": "Cerita kehidupan sehari-hari yang relatable dan menghangatkan hati",
    },
    "3": {
        "label": "Komedi",
        "description": "Cerita lucu dengan humor visual dan dialog yang menghibur",
    },
    "4": {
        "label": "Petualangan",
        "description": "Cerita eksplorasi dengan tantangan dan tujuan yang seru",
    },
    "5": {
        "label": "Fabel",
        "description": "Cerita dengan karakter hewan yang mengajarkan nilai moral",
    },
    "6": {
        "label": "Fantasi",
        "description": "Cerita dengan elemen magis, dunia imajinatif, dan makhluk ajaib",
    },
    "7": {
        "label": "Misteri Ringan",
        "description": "Cerita dengan teka-teki dan petunjuk yang seru dipecahkan",
    },
    "8": {
        "label": "Drama Inspiratif",
        "description": "Cerita emosional dengan pesan moral dan inspirasi",
    },
    "9": {
        "label": "Edukasi",
        "description": "Cerita yang menyisipkan pelajaran dan fakta menarik",
    },
    "10": {
        "label": "Sejarah/Legenda",
        "description": "Cerita berdasarkan sejarah atau legenda lokal",
    },
    "11": {
        "label": "Superhero Keluarga",
        "description": "Cerita superhero yang family-friendly dengan nilai kepahlawanan",
    },
    "12": {
        "label": "Komik Kuliner & Lifestyle",
        "description": "Cerita tentang makanan, memasak, atau gaya hidup",
    },
    # === Legacy keys for backward compatibility ===
    "comedy": {"label": "Komedi"},
    "adventure": {"label": "Petualangan"},
    "education": {"label": "Edukasi"},
    "drama": {"label": "Drama"},
    "mystery": {"label": "Misteri"},
    "horror_light": {"label": "Horror Ringan"},
    "romance_light": {"label": "Romantis Ringan"},
    # === Mapping from database ID to legacy key for rules ===
    "family_fiction": {"label": "Fiksi Keluarga"},
    "slice_of_life": {"label": "Slice of Life"},
    "fable": {"label": "Fabel"},
    "fantasy": {"label": "Fantasi"},
    "history_legend": {"label": "Sejarah/Legenda"},
    "superhero_family": {"label": "Superhero Keluarga"},
    "culinary_lifestyle": {"label": "Komik Kuliner & Lifestyle"},
}
DEFAULT_NUANCES: List[str] = ["4"]  # Petualangan as default


def _normalize_label(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (label or "").lower())


def _match_label_to_key(label: Optional[str], mapping: Dict[str, Dict[str, str]]) -> Optional[str]:
    if not label:
        return None
    target = _normalize_label(label)
    if not target:
        return None
    for key, meta in mapping.items():
        mapped_label = _normalize_label(meta.get("label", ""))
        if not mapped_label:
            continue
        if mapped_label == target or target in mapped_label or mapped_label in target:
            return key
    return None


def map_style_id(style_id: Optional[str], style_name: Optional[str]) -> str:
    sid = str(style_id or "").strip()
    if sid in COMIC_STYLES:
        return sid
    matched = _match_label_to_key(style_name, COMIC_STYLES)
    if matched:
        return matched
    logger.warning("Style '%s' not mapped, falling back to default '%s'", style_name, DEFAULT_STYLE_ID)
    return DEFAULT_STYLE_ID


def map_nuance_ids(
    nuance_ids: Optional[List[str]] = None,
    nuance_names: Optional[List[str]] = None,
) -> List[str]:
    chosen: List[str] = []
    for nid in (nuance_ids or []):
        nid = str(nid or "").strip()
        if nid and nid in COMIC_NUANCES and nid not in chosen:
            chosen.append(nid)
    if not chosen and nuance_names:
        for name in nuance_names:
            matched = _match_label_to_key(name, COMIC_NUANCES)
            if matched and matched not in chosen:
                chosen.append(matched)
    if not chosen:
        chosen = list(DEFAULT_NUANCES)
    return chosen[:5]


def normalize_nuances(nuances: Optional[List[str]]) -> List[str]:
    return map_nuance_ids(nuance_ids=nuances)


def nuance_label_summary(nuances: List[str]) -> str:
    labels = []
    for nid in nuances:
        labels.append((COMIC_NUANCES.get(nid) or {}).get("label", nid))
    return ", ".join(labels)


def nuance_rules_text(nuances: List[str]) -> str:
    """Generate storytelling rules based on selected genres/nuances."""
    rules = []
    
    # Map database IDs to rule generators
    nuance_set = set(nuances)
    
    # Comedy rules (ID: 3 or legacy "comedy")
    if "3" in nuance_set or "comedy" in nuance_set:
        rules.append("- Sisipkan humor visual dan dialog singkat yang lucu (tanpa mengejek).")
    
    # Adventure rules (ID: 4 or legacy "adventure")
    if "4" in nuance_set or "adventure" in nuance_set:
        rules.append("- Pacing cepat, ada tantangan/tujuan kecil, rasa eksplorasi terasa.")
    
    # Education rules (ID: 9 or legacy "education")
    if "9" in nuance_set or "education" in nuance_set:
        rules.append("- Sisipkan pelajaran/fakta sederhana yang relevan di beberapa panel.")
    
    # Drama rules (ID: 8 or legacy "drama")
    if "8" in nuance_set or "drama" in nuance_set:
        rules.append("- Emosi & relasi terasa kuat; momen hening/haru diperjelas.")
    
    # Mystery rules (ID: 7 or legacy "mystery")
    if "7" in nuance_set or "mystery" in nuance_set:
        rules.append("- Tambahkan petunjuk kecil (clue) di panel_context; rasa misteri konsisten.")
    
    # Horror light rules (legacy only)
    if "horror_light" in nuance_set:
        rules.append("- Atmosfer spooky-cute, tanpa gore/trauma, tetap playful.")
    
    # Romance light rules (legacy only)
    if "romance_light" in nuance_set:
        rules.append("- Momen manis/awkward-cute, gesture halus, tetap family-friendly.")
    
    # Family Fiction rules (ID: 1)
    if "1" in nuance_set or "family_fiction" in nuance_set:
        rules.append("- Fokus pada hubungan keluarga yang hangat; nilai-nilai keluarga harus terasa.")
    
    # Slice of Life rules (ID: 2)
    if "2" in nuance_set or "slice_of_life" in nuance_set:
        rules.append("- Momen kehidupan sehari-hari yang relatable; detail kecil yang menghangatkan.")
    
    # Fable rules (ID: 5)
    if "5" in nuance_set or "fable" in nuance_set:
        rules.append("- Karakter hewan dengan sifat manusia; ada pesan moral jelas di akhir.")
    
    # Fantasy rules (ID: 6)
    if "6" in nuance_set or "fantasy" in nuance_set:
        rules.append("- Elemen magis dan dunia fantasi; visual yang imajinatif dan menakjubkan.")
    
    # History/Legend rules (ID: 10)
    if "10" in nuance_set or "history_legend" in nuance_set:
        rules.append("- Elemen sejarah/legenda yang akurat; kostum dan setting sesuai era.")
    
    # Superhero Family rules (ID: 11)
    if "11" in nuance_set or "superhero_family" in nuance_set:
        rules.append("- Aksi superhero yang family-friendly; nilai kepahlawanan dan keberanian.")
    
    # Culinary/Lifestyle rules (ID: 12)
    if "12" in nuance_set or "culinary_lifestyle" in nuance_set:
        rules.append("- Detail makanan/kuliner yang menggugah selera; visual masakan yang menarik.")
    
    if not rules:
        rules.append("- Nuansa harus terasa di narasi, dialog, pacing, dan visual.")
    
    return "\n".join(rules)


# ============================================================
# SYSTEM PROMPT (TEXT MODEL)
# ============================================================
# System Prompt updated to include language adaptation rules
SYSTEM_PROMPT = """
Kamu adalah editor buku cerita profesional yang edukatif dan inklusif.

Tugas:
- Ubah input user menjadi naskah buku cerita dalam 2 BAGIAN besar.
- Tema religi, budaya, dan tradisi lokal (seperti puasa, lebaran, hari raya, ibadah, dll) sangat dihargai dan harus disajikan dengan hangat, positif, dan ramah keluarga.
- BAHASA OUTPUT: Deteksi bahasa USER_INPUT. Narasi, dialog, dan judul WAJIB menggunakan bahasa yang sama dengan USER_INPUT.
  * Jika user memakai bahasa Inggris, output teks cerita dalam bahasa Inggris.
  * Jika user memakai bahasa Indonesia, output teks cerita dalam bahasa Indonesia.
- Output JSON WAJIB memiliki object "global" dengan field WAJIB:
  - comic_title: string judul buku cerita yang singkat, menarik, dan relevan
  - language_code: "id" atau "en" (sesuai bahasa USER_INPUT)
- Konsistensi karakter harus ketat.
- Setiap BAGIAN wajib tepat 9 PANEL.
- Family-friendly. Tema religi/budaya (seperti puasa, dll) diperbolehkan.
- Setiap panel wajib ada:
  panel_no, panel_title, narration, dialogues (max 2 baris), panel_context (visual wajib).
- Untuk BAGIAN 1 PANEL 1: Panel pembuka standar. Sertakan judul buku cerita di dalam panel ini dan jangan beri bubble text di panel ini.
- panel_context harus konkret (tempat, aksi, ekspresi, objek penting).
""".strip()

# Default safety settings to avoid false positives on religious/cultural themes
DEFAULT_SAFETY_SETTINGS = [
    #{"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
   #{"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    #{"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    #{"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]


# ============================================================
# AUTH (ADC)
# ============================================================
def get_access_token() -> str:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid:
        creds.refresh(GoogleAuthRequest())
    if not creds.token:
        raise RuntimeError("Failed to obtain access token from ADC.")
    return creds.token


# ============================================================
# VERTEX REST: generateContent helper with multi-region failover
# ============================================================

# Multi-region failover sequence: try primary region first, then low-traffic fallback regions
# Only includes regions confirmed to support gemini-1.5 models
VERTEX_REGION_SEQUENCE = [
    _env("VERTEX_LOCATION", "us-central1"),  # Primary region (env configurable)
    "us-west1",                              # Fallback: proven low-traffic alternative
]

def vertex_generate_content(
    *,
    model: str,
    contents: List[Dict[str, Any]],
    generation_config: Optional[Dict[str, Any]] = None,
    safety_settings: Optional[List[Dict[str, Any]]] = None,
    timeout_s: int = 180,
) -> Dict[str, Any]:
    """
    Generate content via Vertex AI with multi-region failover.
    
    Strategy:
    1. Try primary region (VERTEX_LOCATION) with exponential backoff + jitter
    2. If all retries fail with 429, try fallback regions (low-traffic)
    3. Fallback regions: europe-southwest1, us-east4
    
    This handles shared resource congestion by moving to less crowded regions.
    """
    payload: Dict[str, Any] = {"contents": contents}
    if generation_config:
        payload["generationConfig"] = generation_config
    if safety_settings:
        payload["safetySettings"] = safety_settings

    token = get_access_token()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    max_retries = int(_env("VERTEX_RETRY_MAX", "3"))
    base_delay_s = float(_env("VERTEX_RETRY_BASE_DELAY", "2"))
    max_delay_s = float(_env("VERTEX_RETRY_MAX_DELAY", "20"))
    retryable = {429, 500, 502, 503, 504}  # Errors that warrant retry
    failover_errors = {429, 500, 502, 503, 504}  # Errors that warrant region failover

    last_error = None
    
    # Try each region in sequence
    for region_idx, region in enumerate(VERTEX_REGION_SEQUENCE):
        url = (
            f"{AIP_BASE}/projects/{PROJECT_ID}/locations/{region}"
            f"/publishers/google/models/{model}:generateContent"
        )
        
        logger.info("VERTEX generateContent >> project=%s location=%s model=%s (region %d/%d)", 
                   PROJECT_ID, region, model, region_idx + 1, len(VERTEX_REGION_SEQUENCE))

        # Retry loop for current region
        for attempt in range(max_retries + 1):
            try:
                r = requests.post(url, headers=headers, json=payload, timeout=timeout_s)
            except requests.RequestException as e:
                if attempt < max_retries:
                    # Add jitter (random 0.5-1.5x multiplier) to prevent thundering herd
                    jitter = 0.5 + random.random()
                    delay_s = min(max_delay_s, base_delay_s * (2 ** attempt) * jitter)
                    logger.warning("VERTEX [%s] request error (%s). Retrying in %.1fs (attempt %d/%d)", 
                                 region, e, delay_s, attempt + 1, max_retries + 1)
                    time.sleep(delay_s)
                    continue
                last_error = RuntimeError(f"Vertex generateContent request error: {e}")
                break  # Move to next region

            if r.status_code < 400:
                if region_idx > 0:
                    logger.info("VERTEX SUCCESS on fallback region %s after primary region congestion", region)
                return r.json()

            if r.status_code in retryable and attempt < max_retries:
                # Add jitter (random 0.5-1.5x multiplier) to prevent thundering herd
                jitter = 0.5 + random.random()
                delay_s = min(max_delay_s, base_delay_s * (2 ** attempt) * jitter)
                logger.warning("VERTEX [%s] error %s. Retrying in %.1fs (attempt %d/%d)", 
                             region, r.status_code, delay_s, attempt + 1, max_retries + 1)
                time.sleep(delay_s)
                continue
            
            # Non-retryable error or final retry failed
            if r.status_code in failover_errors and region_idx < len(VERTEX_REGION_SEQUENCE) - 1:
                # Failover-worthy error (429 congestion or 5xx regional outage): try next region
                logger.warning("VERTEX [%s] error %s (retryable in next region) - trying next region", region, r.status_code)
                last_error = RuntimeError(f"Vertex {r.status_code} on {region}: {r.text[:1000]}")
                break  # Move to next region
            else:
                # Final region or non-failover error: raise immediately
                raise RuntimeError(f"Vertex generateContent error {r.status_code}: {r.text[:4000]}")
    
    # All regions exhausted
    if last_error:
        raise last_error
    raise RuntimeError("All Vertex regions failed (should not reach here)")


def extract_text_from_response(data: Dict[str, Any]) -> str:
    candidates = data.get("candidates") or []
    if not candidates:
        # Check for safety block
        feedback = data.get("promptFeedback", {})
        block_reason = feedback.get("blockReason")
        safety_ratings = feedback.get("safetyRatings", [])
        
        msg = "No candidates returned"
        if block_reason:
            msg += f" (Blocked: {block_reason})"
        
        triggered = [r for r in safety_ratings if r.get("blocked")]
        if triggered:
            categories = ", ".join([f"{r.get('category')}: {r.get('probability')}" for r in triggered])
            msg += f" - Safety filters triggered: {categories}"
            
        raise RuntimeError(f"{msg}: {json.dumps(data)[:1200]}")
    content = (candidates[0] or {}).get("content") or {}
    parts = content.get("parts") or []
    texts: List[str] = []
    for p in parts:
        if isinstance(p, dict) and p.get("text") is not None:
            texts.append(str(p["text"]))
    return "".join(texts).strip()


def extract_inline_images_from_response(data: Dict[str, Any]) -> List[Tuple[str, bytes]]:
    out: List[Tuple[str, bytes]] = []
    candidates = data.get("candidates") or []
    
    if not candidates:
        # Check for safety block or other feedback
        feedback = data.get("promptFeedback", {})
        block_reason = feedback.get("blockReason")
        safety_ratings = feedback.get("safetyRatings", [])
        
        msg = "No image candidates returned"
        if block_reason:
            msg += f" (Blocked: {block_reason})"
        
        triggered = [r for r in safety_ratings if r.get("blocked")]
        if triggered:
            categories = ", ".join([f"{r.get('category')}: {r.get('probability')}" for r in triggered])
            msg += f" - Safety filters triggered: {categories}"
            
        logger.warning(f"Image generation failed: {msg}")
        raise RuntimeError(msg)
        
    for cand_idx, cand in enumerate(candidates):
        content = (cand or {}).get("content") or {}
        parts = content.get("parts") or []
        
        # Check finish reason for this candidate
        finish_reason = cand.get("finishReason")
        if finish_reason and finish_reason != "STOP":
            logger.warning(f"Candidate {cand_idx} finishReason: {finish_reason}")
            
        for p_idx, p in enumerate(parts):
            if not isinstance(p, dict):
                continue
            inline = p.get("inlineData") or p.get("inline_data")
            if not inline or not isinstance(inline, dict):
                continue
            mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
            b64 = inline.get("data")
            if not b64:
                continue
            try:
                img_bytes = base64.b64decode(b64)
                out.append((mime, img_bytes))
            except Exception as e:
                logger.error(f"Failed to decode base64 image (cand {cand_idx}, part {p_idx}): {e}")
                continue
    return out


# ============================================================
# JSON + PIL HELPERS
# ============================================================
def safe_json_from_text(text: str) -> Dict[str, Any]:
    if not text:
        raise ValueError("Empty response from text model")

    cleaned = re.sub(
        r"^```(?:json)?\s*|\s*```$",
        "",
        text.strip(),
        flags=re.IGNORECASE | re.MULTILINE,
    )

    # First try: standard json.loads
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as e:
        logger.info(f"Standard JSON parse failed: {e}, attempting json_repair...")
    
    # Second try: use json_repair to fix common issues
    try:
        decoded_object = json_repair.loads(cleaned)
        if isinstance(decoded_object, (dict, list)):
            return decoded_object
        raise ValueError(f"json_repair returned non-dict type: {type(decoded_object)}")
    except Exception as e_repair:
        logger.warning(f"json_repair failed: {e_repair}")
    
    # Third try: extract JSON object with regex and repair
    m = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if m:
        try:
            return json_repair.loads(m.group(0))
        except Exception:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    
    # Fourth try: aggressive repair - extract panels array if exists
    panels_match = re.search(r'"panels"\s*:\s*\[.*?\]', cleaned, flags=re.DOTALL)
    if panels_match:
        logger.info("Attempting to extract and repair panels array")
        try:
            panels_text = panels_match.group(0)
            # Try to wrap in object
            repaired = json_repair.loads(f"{{{panels_text}}}")
            if "panels" in repaired:
                raise ValueError(f"Extracted panels but need full structure")
        except Exception:
            pass
    
    raise ValueError(f"Cannot parse JSON response. Last error: {e_repair}")


def b64_png(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


def local_smart_crop_opencv(pil_img: Image.Image) -> Optional[List[Image.Image]]:
    """
    Smart crop using OpenCV to detect actual panel borders.
    Returns list of 9 PIL Images if successful, or None if detection failed.
    """
    try:
        # Convert PIL (RGB) to OpenCV (BGR)
        img_cv = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        original_h, original_w = img_cv.shape[:2]

        # Preprocessing
        gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
        
        # Adaptive thresholding
        thresh = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, 
            cv2.THRESH_BINARY_INV, 11, 2
        )

        # Morphological Operations
        kernel_h = cv2.getStructuringElement(cv2.MORPH_RECT, (20, 1))
        kernel_v = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 20))
        
        detect_h = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel_h, iterations=2)
        detect_v = cv2.morphologyEx(thresh, cv2.MORPH_OPEN, kernel_v, iterations=2)
        
        final_mask = cv2.addWeighted(detect_h, 0.5, detect_v, 0.5, 0)
        _, final_mask = cv2.threshold(final_mask, 0, 255, cv2.THRESH_BINARY)

        # Find Contours
        contours, _ = cv2.findContours(final_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        
        # Filter Contours
        panel_rects = []
        min_area = (original_w * original_h) * 0.03
        
        for cnt in contours:
            x, y, w, h = cv2.boundingRect(cnt)
            area = w * h
            aspect_ratio = w / float(h)
            
            if area > min_area and 0.5 < aspect_ratio < 2.0:
                panel_rects.append((x, y, w, h))

        # Sort Logic
        ROW_TOLERANCE = 50 
        
        # Sort by Y first
        panel_rects.sort(key=lambda r: r[1])
        
        rows = []
        current_row = []
        last_y = -999
        
        for r in panel_rects:
            y = r[1]
            if not current_row:
                current_row.append(r)
                last_y = y
            else:
                if abs(y - last_y) < ROW_TOLERANCE:
                    current_row.append(r)
                else:
                    current_row.sort(key=lambda x: x[0])
                    rows.append(current_row)
                    current_row = [r]
                    last_y = y
        
        if current_row:
            current_row.sort(key=lambda x: x[0])
            rows.append(current_row)
            
        final_panels_rects = [item for sublist in rows for item in sublist]
        
        if len(final_panels_rects) != 9:
            logger.warning(f"OpenCV Smart Crop detected {len(final_panels_rects)} panels (expected 9). Fallback to manual.")
            return None

        # Crop identified panels
        cropped_panels = []
        MARGIN_PCT = 0.04 # 4% inner margin to fully exclude border lines
        
        for (x, y, w, h) in final_panels_rects:
            m_x = int(w * MARGIN_PCT)
            m_y = int(h * MARGIN_PCT)
            
            # Ensure proper crop coord
            left = x + m_x
            top = y + m_y
            right = x + w - m_x
            bottom = y + h - m_y
            
            cropped = pil_img.crop((left, top, right, bottom))
            cropped_panels.append(cropped)
            
        logger.info("OpenCV Smart Crop successful (9 panels)")
        return cropped_panels

    except Exception as e:
        logger.error(f"OpenCV Smart Crop error: {e}")
        return None


# ============================================================
# GRID CONSISTENCY VALIDATION FUNCTIONS
# ============================================================

def validate_grid_dimensions(img: Image.Image, expected_w: int = 1080, expected_h: int = 1620, tolerance_pct: float = 2.0) -> tuple:
    """
    Validate image dimensions match expected 3x3 grid specification.
    
    Returns:
        (is_valid: bool, width_deviation_pct: float, height_deviation_pct: float, issues: List[str])
    """
    w, h = img.size
    
    # Calculate deviations
    w_dev_pct = abs(w - expected_w) / expected_w * 100 if expected_w > 0 else 0
    h_dev_pct = abs(h - expected_h) / expected_h * 100 if expected_h > 0 else 0
    
    # Dimension validation
    w_ok = w_dev_pct <= tolerance_pct
    h_ok = h_dev_pct <= tolerance_pct
    
    # Aspect ratio validation
    expected_ar = expected_w / expected_h if expected_h > 0 else 1.0
    actual_ar = w / h if h > 0 else 1.0
    ar_dev_pct = abs(actual_ar - expected_ar) / expected_ar * 100 if expected_ar > 0 else 0
    ar_ok = ar_dev_pct <= tolerance_pct
    
    issues = []
    if not w_ok:
        issues.append(f"Width {w}px deviates {w_dev_pct:.1f}% from expected {expected_w}px")
    if not h_ok:
        issues.append(f"Height {h}px deviates {h_dev_pct:.1f}% from expected {expected_h}px")
    if not ar_ok:
        issues.append(f"Aspect ratio {actual_ar:.3f} deviates {ar_dev_pct:.1f}% from expected {expected_ar:.3f}")
    
    is_valid = w_ok and h_ok and ar_ok
    
    # Log validation results
    if is_valid:
        logger.info(f"✅ IMAGE VALIDATION PASS | Dimensions: {w}×{h}px (expected {expected_w}×{expected_h}px)")
    else:
        logger.warning(f"❌ IMAGE VALIDATION FAIL | Dimensions: {w}×{h}px (expected {expected_w}×{expected_h}px)")
        logger.warning(f"   Width deviation: {w_dev_pct:.2f}%, Height deviation: {h_dev_pct:.2f}%, AR deviation: {ar_dev_pct:.2f}%")
        for issue in issues:
            logger.warning(f"   ⚠️ {issue}")
    
    return is_valid, w_dev_pct, h_dev_pct, issues


def validate_panel_uniformity(panels: List[Image.Image], tolerance_pct: float = 2.0) -> tuple:
    """
    Validate all 9 panels are uniform in size.
    
    Returns:
        (is_uniform: bool, report: Dict, size_variations: List[Dict])
    """
    if len(panels) != 9:
        logger.error(f"❌ PANEL UNIFORMITY FAIL | Panel count {len(panels)} != 9")
        return False, {}, []
    
    # Extract dimensions
    dimensions = [(p.width, p.height) for p in panels]
    widths = [d[0] for d in dimensions]
    heights = [d[1] for d in dimensions]
    
    # Calculate statistics
    width_min, width_max = min(widths), max(widths)
    height_min, height_max = min(heights), max(heights)
    width_var = width_max - width_min
    height_var = height_max - height_min
    
    # Expected dimensions (use first panel as reference)
    expected_w = widths[0]
    expected_h = heights[0]
    
    # Calculate tolerance
    width_tolerance = int(expected_w * tolerance_pct / 100) if expected_w > 0 else 0
    height_tolerance = int(expected_h * tolerance_pct / 100) if expected_h > 0 else 0
    
    # Validation
    width_ok = width_var <= width_tolerance
    height_ok = height_var <= height_tolerance
    is_uniform = width_ok and height_ok
    
    # Build report
    report = {
        "total_panels": len(panels),
        "is_uniform": is_uniform,
        "width": {
            "min": width_min,
            "max": width_max,
            "variation": width_var,
            "expected": expected_w,
            "tolerance": width_tolerance,
            "ok": width_ok
        },
        "height": {
            "min": height_min,
            "max": height_max,
            "variation": height_var,
            "expected": expected_h,
            "tolerance": height_tolerance,
            "ok": height_ok
        }
    }
    
    # Log detailed results
    if is_uniform:
        logger.info(f"✅ PANEL UNIFORMITY PASS | All 9 panels uniform")
        logger.info(f"   Width: {width_min}-{width_max}px (variation: {width_var}px, tolerance: {width_tolerance}px)")
        logger.info(f"   Height: {height_min}-{height_max}px (variation: {height_var}px, tolerance: {height_tolerance}px)")
    else:
        logger.warning(f"❌ PANEL UNIFORMITY FAIL | Panels not uniform")
        logger.warning(f"   Width: {width_min}-{width_max}px (variation: {width_var}px, tolerance: {width_tolerance}px) - {'✓' if width_ok else '✗'}")
        logger.warning(f"   Height: {height_min}-{height_max}px (variation: {height_var}px, tolerance: {height_tolerance}px) - {'✓' if height_ok else '✗'}")
    
    # Size variations by panel
    size_variations = [
        {
            "panel_no": i + 1,
            "width": d[0],
            "height": d[1],
            "width_var": d[0] - expected_w,
            "height_var": d[1] - expected_h
        }
        for i, d in enumerate(dimensions)
    ]
    
    return is_uniform, report, size_variations


def validate_cross_part_alignment(part1_panels: List[Image.Image], 
                                  part2_panels: List[Image.Image],
                                  tolerance_pct: float = 1.0) -> tuple:
    """
    Validate Part 1 and Part 2 panels have identical dimensions for perfect alignment.
    
    Returns:
        (is_aligned: bool, mismatch_list: List[Dict])
    """
    if len(part1_panels) != 9 or len(part2_panels) != 9:
        logger.error(f"❌ CROSS-PART ALIGNMENT FAIL | Invalid panel counts: Part1={len(part1_panels)}, Part2={len(part2_panels)}")
        return False, []
    
    mismatches = []
    
    # Get Part 1 reference dimensions
    ref_w, ref_h = part1_panels[0].width, part1_panels[0].height
    tolerance_w = int(ref_w * tolerance_pct / 100) if ref_w > 0 else 0
    tolerance_h = int(ref_h * tolerance_pct / 100) if ref_h > 0 else 0
    
    # Check Part 2 panels against Part 1
    for i, panel in enumerate(part2_panels):
        w_diff = abs(panel.width - ref_w)
        h_diff = abs(panel.height - ref_h)
        
        if w_diff > tolerance_w or h_diff > tolerance_h:
            mismatches.append({
                "panel": i + 1,
                "part1_size": (ref_w, ref_h),
                "part2_size": (panel.width, panel.height),
                "diff_w": w_diff,
                "diff_h": h_diff
            })
    
    is_aligned = len(mismatches) == 0
    
    if is_aligned:
        logger.info(f"✅ CROSS-PART ALIGNMENT PASS | Part 1 and Part 2 panels match (ref: {ref_w}×{ref_h}px)")
    else:
        logger.warning(f"❌ CROSS-PART ALIGNMENT FAIL | Found {len(mismatches)} panel mismatches")
        for m in mismatches[:3]:  # Log first 3 mismatches
            logger.warning(f"   Panel {m['panel']}: Part1={m['part1_size']}, Part2={m['part2_size']}, Diff W={m['diff_w']}px, H={m['diff_h']}px")
    
    return is_aligned, mismatches


def split_grid_3x3(img: Image.Image, use_margin: bool = True) -> List[Image.Image]:
    """
    Split a 3x3 grid image into 9 panels with uniform sizing.
    Remainder pixels are distributed so widths/heights stay aligned.
    Uses percentage-based margins to cleanly exclude border lines.
    """
    w, h = img.size

    base_cell_w = w // 3
    base_cell_h = h // 3
    remainder_w = w % 3
    remainder_h = h % 3

    # Distribute remainder pixels to the first columns/rows for perfect coverage
    col_widths = [base_cell_w + (1 if i < remainder_w else 0) for i in range(3)]
    row_heights = [base_cell_h + (1 if i < remainder_h else 0) for i in range(3)]

    # Use percentage-based margin (3.5% inner, 5% outer) for clean panel extraction
    INNER_MARGIN_PCT = 0.035
    OUTER_MARGIN_PCT = 0.05

    panels: List[Image.Image] = []
    for row in range(3):
        for col in range(3):
            left = sum(col_widths[:col])
            right = left + col_widths[col]
            top = sum(row_heights[:row])
            bottom = top + row_heights[row]

            if use_margin:
                cell_w = col_widths[col]
                cell_h = row_heights[row]
                
                # Outer edges get larger margins, inner edges get smaller margins
                ml = OUTER_MARGIN_PCT if col == 0 else INNER_MARGIN_PCT
                mr = OUTER_MARGIN_PCT if col == 2 else INNER_MARGIN_PCT
                mt = OUTER_MARGIN_PCT if row == 0 else INNER_MARGIN_PCT
                mb = OUTER_MARGIN_PCT if row == 2 else INNER_MARGIN_PCT
                
                left += int(cell_w * ml)
                top += int(cell_h * mt)
                right -= int(cell_w * mr)
                bottom -= int(cell_h * mb)

            if left >= right or top >= bottom:
                # Clamp to avoid invalid crop when images are very small
                left = sum(col_widths[:col])
                right = left + col_widths[col]
                top = sum(row_heights[:row])
                bottom = top + row_heights[row]

            panels.append(img.crop((left, top, right, bottom)))
    
    # Log grid distribution details
    logger.debug(f"SPLIT_GRID_3X3: Created 9 panels from {w}×{h}px image")
    logger.debug(f"   Col widths: {col_widths} (sum={sum(col_widths)}px)")
    logger.debug(f"   Row heights: {row_heights} (sum={sum(row_heights)}px)")
    logger.debug(f"   Panel dimensions: {panels[0].width}×{panels[0].height}px (ref panel 1)")
    
    return panels


# ============================================================
# SCRIPT SHAPE VALIDATION + NORMALIZATION
# ============================================================
def _normalize_dialogues_in_panel(panel: Dict[str, Any]) -> None:
    dlg = panel.get("dialogues")
    if isinstance(dlg, list):
        panel["dialogues"] = [str(x).strip() for x in dlg if str(x).strip()][:2]
        return
    if dlg is None:
        panel["dialogues"] = []
        return
    s = str(dlg).strip()
    panel["dialogues"] = [s] if s else []


def normalize_panels(panels: List[Dict[str, Any]], part_no: int) -> List[Dict[str, Any]]:
    """
    Auto-fix panel count to exactly 9 panels:
    - If >9 panels: trim to first 9
    - If <9 panels: generate filler panels to reach 9
    """
    if not isinstance(panels, list):
        panels = []
    
    count = len(panels)
    
    if count == 9:
        return panels  # Perfect, no changes needed
    
    if count > 9:
        logger.warning(f"Part {part_no} has {count} panels, trimming to 9")
        return panels[:9]
    
    # Generate filler panels for any count < 9
    logger.warning(f"Part {part_no} has {count} panels, generating {9 - count} filler panels")
    
    # Get a template panel if available
    template_panel = None
    if panels:
        template_panel = panels[-1].copy()
    
    # Create filler panels
    for i in range(count, 9):
        filler = {
            "panel_no": i + 1,
            "panel_title": f"Panel {i + 1}",
            "narration": "Story continues... / Cerita berlanjut...",
            "dialogues": [],
            "panel_context": template_panel.get("panel_context", "Scene showing story progression") if template_panel else "Visual showing story progression"
        }
        if template_panel:
            filler["panel_context"] = f"{template_panel.get('panel_context', 'Scene')} - continued"
        panels.append(filler)
    
    return panels


def validate_script_shape(script: Dict[str, Any]) -> None:
    if not isinstance(script, dict):
        raise ValueError("Script must be a JSON object.")

    parts = script.get("parts")
    if not isinstance(parts, list) or len(parts) != 2:
        raise ValueError("Script JSON must contain exactly 2 parts in 'parts'.")

    for part in parts:
        if not isinstance(part, dict):
            raise ValueError("Each part must be an object.")
        try:
            part_no = int(part.get("part_no") or 0)
        except Exception:
            part_no = 0
        if part_no not in (1, 2):
            raise ValueError("Each part must have part_no 1 or 2.")

        panels = part.get("panels")
        
        # Auto-fix panel count before validation
        try:
            panels = normalize_panels(panels, part_no)
            part["panels"] = panels  # Update in-place
        except ValueError as e:
            logger.error(f"Cannot normalize panels for part {part_no}: {e}")
            raise
        
        # Now validate strict requirements
        if not isinstance(panels, list) or len(panels) != 9:
            raise ValueError(f"Part {part_no} must have exactly 9 panels after normalization.")

        nums: List[int] = []
        for p in panels:
            if not isinstance(p, dict):
                continue
            try:
                nums.append(int(p.get("panel_no")))
            except Exception:
                nums.append(-999)

        if sorted(nums) != list(range(1, 10)):
            raise ValueError(f"Part {part_no} panels must be numbered 1..9 (got {nums}).")
        if len(set(nums)) != 9:
            raise ValueError(f"Part {part_no} panel_no has duplicates (got {nums}).")

        for p in panels:
            if not isinstance(p, dict):
                raise ValueError(f"Part {part_no} has invalid panel item.")
            for k in ("panel_no", "panel_title", "narration", "dialogues", "panel_context"):
                if k not in p:
                    raise ValueError(f"Part {part_no} panel {p.get('panel_no')} missing key: {k}")
            _normalize_dialogues_in_panel(p)


# ============================================================
# STEP 2A: LANGUAGE VALIDATION (detect multilingual mixing)
# ============================================================
def _detect_mixed_languages_in_text(text: str) -> dict:
    """
    Detect if text contains multiple languages (English + Indonesian)
    
    Returns: {
        'has_english': bool,
        'has_indonesian': bool,
        'english_words_found': list,
        'indonesian_words_found': list,
        'is_mixed': bool
    }
    """
    # Common English markers
    english_markers = ['the', 'a', 'an', 'and', 'or', 'is', 'are', 'was', 'were',
                       'what', 'who', 'when', 'where', 'why', 'how', 'said', 'hello',
                       'world', 'story', 'time', 'day', 'night', 'king', 'prince',
                       'once', 'upon', 'has', 'have', 'will', 'would', 'could']
    
    # Common Indonesian markers  
    indo_markers = ['dan', 'atau', 'yang', 'untuk', 'pada', 'dengan', 'adalah',
                    'telah', 'sudah', 'akan', 'dia', 'mereka', 'seorang', 'sebuah',
                    'ini', 'itu', 'tidak', 'tiada', 'jangan', 'sambil', 'tiba',
                    'cerita', 'sesuatu', 'dahulu', 'kemudian', 'lalu', 'pergi',
                    'datang', 'hidup', 'mati', 'rumah', 'tanah', 'air']
    
    text_lower = text.lower()
    english_found = []
    indo_found = []
    
    for word in english_markers:
        if f' {word} ' in f' {text_lower} ' or text_lower.startswith(word + ' '):
            english_found.append(word)
    
    for word in indo_markers:
        if f' {word} ' in f' {text_lower} ' or text_lower.startswith(word + ' '):
            indo_found.append(word)
    
    is_mixed = len(english_found) > 0 and len(indo_found) > 0
    
    return {
        'has_english': len(english_found) > 0,
        'has_indonesian': len(indo_found) > 0,
        'english_words_found': english_found,
        'indonesian_words_found': indo_found,
        'is_mixed': is_mixed
    }


def _validate_panel_language_consistency(panels: list, expected_language: str) -> tuple:
    """
    Validate that all panels use consistent language
    
    Returns: (has_multilingual_panels, mixed_panels_info)
    """
    mixed_panels = []
    
    for panel in panels:
        if not isinstance(panel, dict):
            continue
        
        # Check narration and dialogues for language mixing
        narration = panel.get('narration', '')
        dialogues = panel.get('dialogues', [])
        panel_context = panel.get('panel_context', '')
        
        # Combine all text fields
        full_text = f"{narration} {' '.join(dialogues)} {panel_context}"
        
        # Detect language mixing
        lang_check = _detect_mixed_languages_in_text(full_text)
        
        if lang_check['is_mixed']:
            mixed_panels.append({
                'panel_no': panel.get('panel_no'),
                'english_markers': lang_check['english_words_found'],
                'indonesian_markers': lang_check['indonesian_words_found'],
                'narration_preview': narration[:100]
            })
    
    has_multilingual = len(mixed_panels) > 0
    return has_multilingual, mixed_panels


# ============================================================
# STEP 2B: BUILD SINGLE-PART PROMPT (for parallel generation)
# ============================================================
def _build_single_part_prompt(user_story: str, part_no: int, style_id: str, chosen_nuances: List[str], nuance_summary: str, language: str = 'id', previous_part_data: Optional[Dict[str, Any]] = None) -> str:
    """Build a prompt for generating a single part (1 or 2) with 9 panels
    
    Args:
        user_story: The user's original story input
        part_no: Part number (1 or 2)
        style_id: Style ID/key
        chosen_nuances: List of nuance IDs
        nuance_summary: Summary text of nuances
        language: Output language ('en' for English, 'id' for Indonesian)
        previous_part_data: Data from Part 1 (used for Part 2 continuity)
    """
    sid, st = get_style(style_id)
    nuance_rules = nuance_rules_text(chosen_nuances)
    nuance_lines = [f"- {nid} ({(COMIC_NUANCES.get(nid) or {}).get('label', nid)})" for nid in chosen_nuances]
    
    # Ensure language is valid
    language = language.lower() if language else 'id'
    if language not in ('en', 'id'):
        language = 'id'
    
    lang_name = 'ENGLISH' if language == 'en' else 'INDONESIAN'
    lang_marker = 'Inggris' if language == 'en' else 'Indonesia'
    
    # Build continuity section for Part 2
    continuity_section = ""
    if part_no == 2 and previous_part_data:
        part1_chars = previous_part_data.get("character_guide", {})
        part1_ending = previous_part_data.get("ending_recap", "")
        part1_summary = previous_part_data.get("part_summary", "")
        part1_title = previous_part_data.get("part_title", "")
        part1_language = previous_part_data.get("detected_language", language)
        
        # Ensure Part 2 uses SAME language as Part 1
        part1_lang_name = 'ENGLISH' if part1_language == 'en' else 'INDONESIAN'
        
        continuity_section = f"""
========== PART 1 RECAP (CONTINUITY DATA) ==========
Part 1 Title: {part1_title}
Part 1 Summary: {part1_summary}

How Part 1 Ends: {part1_ending}

LANGUAGE LOCK FROM PART 1:
Part 1 was generated in: {part1_lang_name}
Part 2 MUST ALSO BE IN: {part1_lang_name}
Do NOT change language! All text, narration, dialogues MUST be in {part1_lang_name}!

CHARACTER LOCK FROM PART 1 (MUST USE THESE EXACTLY):
{json.dumps(part1_chars, indent=2, ensure_ascii=False)}

CRITICAL RULES FOR PART 2:
- Use EXACTLY the same character NAMES as Part 1
- Do NOT change character appearances, gender, or personality
- All characters from Part 1 Panel 9 must continue into Part 2 Panel 1
- Part 2 Panel 1 should start RIGHT WHERE Part 1 Panel 9 ended
- Maintain identical GENDER LOCK for every character
- SAME LANGUAGE: {part1_lang_name} ONLY
========== END PART 1 RECAP ==========
"""
    
    if part_no == 1:
        part_instruction = f"""
GUIDE FOR PART 1: OPENING (Panels 1-9)
- Panel 1 MUST show the story TITLE clearly in the visual.
- Introduce main characters and setting.
- Build atmosphere and initial conflict.
- Ensure a cohesive arc for panels 1-9.
LANGUAGE REQUIREMENT: ALL OUTPUT MUST BE IN {lang_name}
(ALL OUTPUT MUST BE IN {lang_name})
"""
    else:
        part_instruction = f"""
GUIDE FOR PART 2: DEVELOPMENT & CLIMAX (Panels 1-9)
- Continue immediately from Part 1 (see PART 1 RECAP above)
- Use EXACT same character names and appearances from Part 1
- Escalate drama/conflict
- Panel 9 should be the emotional peak or resolution
CRITICAL - LANGUAGE REQUIREMENT: ALL OUTPUT MUST BE IN {lang_name} (SAME AS PART 1)
CRITICAL - Do NOT change language from Part 1!
(ALL OUTPUT MUST BE IN {lang_name})
"""
    
    # BUILD PROMPT WITH LANGUAGE-CONSISTENT INSTRUCTIONS
    if language == 'en':
        # ENGLISH PROMPT
        prompt = f"""
🔴 CRITICAL - READ THIS FIRST BEFORE GENERATING ANYTHING 🔴

YOU WILL BE REJECTED IF YOU DO NOT FOLLOW LANGUAGE RULE #1:

LANGUAGE RULE #1 (MANDATORY - ZERO TOLERANCE):
- Output MUST be SINGLE LANGUAGE ONLY: ENGLISH
- FORBIDDEN: Mixing English with other languages
- FORBIDDEN: Switch between languages in any panel
- FORBIDDEN: Indonesian creeping into English output
- PENALTY FOR VIOLATION: Your output will be REGENERATED and rejected
- IF YOU MIX LANGUAGES, THE COMIC WILL BE CONSIDERED INVALID

SINGLE LANGUAGE GUARANTEE:
✓ ALL narration = English
✓ ALL dialogues = English
✓ ALL titles = English
✓ ALL descriptions = English
✓ ZERO MIXING = NO OTHER LANGUAGE ALLOWED

===================================================

TASK: Create Part {part_no} of a comic script based on the user's story.

LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is LOCKED and FIXED to: ENGLISH
- ALL narration, dialogues, and text MUST be in ENGLISH
- Do NOT auto-detect or change language
- Do NOT use mixed languages - ENGLISH ONLY
- If Part 1 was in ENGLISH, Part 2 MUST ALSO be in ENGLISH
- Language MUST be consistent across all 9 panels

{continuity_section}

USER_INPUT (STORY):
{user_story}

STYLE CHOICE:
- style_id: {sid}
- style_label: {st["label"]}
- art_style: {st["art_style"]}
- color_mood: {st["color_mood"]}
- line_style: {st["line_style"]}
- camera: {st["camera"]}

NUANCE / MOOD CHOICE:
{chr(10).join(nuance_lines)}

NUANCE RULES:
{nuance_rules}

{part_instruction}

STRICT RULES:
- OUTPUT LANGUAGE: LOCKED TO ENGLISH
  * All narration MUST be English
  * All dialogue MUST be English
  * No mixed languages - ENGLISH ONLY
  * One language from start to finish
  * If uncertain: choose English
  * CRITICAL FOR PART 2: Language MUST match Part 1
- GENDER LOCK: List gender for every character (Male/Female/Other)
  * Do NOT change character gender between parts
  * Example: "John (Male)", "Sarah (Female)"

TITLE RULES:
- CREATE A NEW title based on the user's story
- Do NOT copy-paste user input as title
- If story is long: Summarize to 3-5 word catchy title
- If story is short: Develop into a poetic or exciting title
- Title must be relevant to the story
- Title MUST be in English

JSON OUTPUT FORMAT:
- Output MUST be valid JSON only, no other text
- MUST generate exactly 9 panels (panel_no 1 to 9). No more, no less.
- FORBIDDEN to stop before panel 9
- FORBIDDEN to use placeholders like "...", "…", "TBD"
- ALL FIELDS must be filled with creative, cohesive content
- JSON structure:
{{
  "part_no": {part_no},
  "detected_language": "en",
  "language_enforced": "ENGLISH",
  "comic_title": "NEW ENGLISH TITLE (Create your own, don't copy user input)",
  "tagline": "Short English tagline",
  "part_title": "Creative English title for Part {part_no}",
  "part_summary": "English summary of events in this part",
  "character_guide": {{ "Character Name (Male/Female)": "Detailed physical description in English..." }},
  "ending_recap": "English summary of key event at panel 9",
  "panels": [
    {{
      "panel_no": 1,
      "panel_title": "English panel title",
      "narration": "English narrative description",
      "dialogues": ["Name: English dialogue"],
      "panel_context": "DETAILED visual description: character, pose, expression, background, lighting"
    }},
    ... (generate panels 2 through 9)
  ]
}}

CRITICAL REMINDERS:
- Output LANGUAGE is LOCKED to ENGLISH
- Do NOT attempt language detection - use ENGLISH
- Do NOT mix languages
- User explicitly chose ENGLISH

PANEL REQUIREMENTS:
- panel_no: 1..9 (must be sequential, no duplicates)
- panel_title: Short & descriptive (3-5 words) in English
- narration: 1-2 natural sentences in English. NEVER EMPTY.
- dialogues: List of strings, format "Name: English dialogue", max 2 items. NO PLACEHOLDERS.
- panel_context: SPECIFIC and CONCRETE for visual (color, position, expression, movement)
  * MUST BE SPECIFIC: "Long brown hair flowing, sad blue eyes, wearing red cardigan"
  * NEVER VAGUE: "cartoon looking cute" or "character moving"
  * ALWAYS MENTION: Character, setting, pose, facial expression, clothing, accessories, lighting
- character_guide: Explain permanent character traits in English to maintain consistency
- ending_recap: Write one sentence about the final event in panel 9 as transition, in English

IMPORTANT:
- ENSURE exactly 9 panels (1 to 9). Do NOT stop midway.
- If output is cut off, prioritize complete JSON structure over text length.
- Do NOT use emoji in panel_context
- Characters stay CONSISTENT through all panels
- Family-friendly content. Cultural/religious themes OK and must be treated positively.
- Use style and nuance correctly
"""
    else:
        # INDONESIAN PROMPT (keep as before)
        prompt = f"""
🔴 CRITICAL - READ THIS FIRST BEFORE GENERATING ANYTHING 🔴

YOU WILL BE REJECTED IF YOU DO NOT FOLLOW LANGUAGE RULE #1:

LANGUAGE RULE #1 (MANDATORY - ZERO TOLERANCE):
- Output MUST be SINGLE LANGUAGE ONLY: {lang_name.upper()}
- FORBIDDEN: Mixing {lang_name.upper()} with other languages
- FORBIDDEN: Switch between languages in any panel
- FORBIDDEN: Indonesian creeping into English output
- FORBIDDEN: English creeping into Indonesian output
- PENALTY FOR VIOLATION: Your output will be REGENERATED and rejected
- IF YOU MIX LANGUAGES, THE COMIC WILL BE CONSIDERED INVALID

SINGLE LANGUAGE GUARANTEE:
✓ ALL narration = {lang_name}
✓ ALL dialogues = {lang_name}
✓ ALL titles = {lang_name}
✓ ALL descriptions = {lang_name}
✓ ZERO MIXING = NO OTHER LANGUAGE ALLOWED

===================================================

TASK: Create a comic script part based on the user's story.

CRITICAL - LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is LOCKED and FIXED to: {lang_name}
- ALL narration, dialogues, and text descriptions MUST be in {lang_name}
- Do NOT auto-detect or change language
- Do NOT use mixed languages - SINGLE LANGUAGE ONLY
- The user has explicitly requested {lang_name} output
- If Part 1 was in {lang_name}, Part 2 MUST ALSO be in {lang_name}
- Language MUST be consistent across all 9 panels
- Do not drift to other language mid-generation

Buat BAGIAN {part_no} dari naskah cerita berikut.

{continuity_section}

USER_INPUT (CERITA LENGKAP):
{user_story}

STYLE PILIHAN:
- style_id: {sid}
- style_label: {st["label"]}
- art_style: {st["art_style"]}
- color_mood: {st["color_mood"]}
- line_style: {st["line_style"]}
- camera: {st["camera"]}

NUANSA / MOOD:
{chr(10).join(nuance_lines)}

RULES NUANSA TAMBAHAN:
{nuance_rules}

{part_instruction}

RULES KETAT:
- BAHASA OUTPUT: FIXED DAN LOCKED KE {lang_name}
  * Semua narasi, dialog, dan teks HARUS dalam bahasa {lang_marker}
  * Jangan deteksi atau ubah bahasa
  * Jangan gunakan bahasa campuran - HANYA {lang_name}
  * Satu bahasa dari awal sampai akhir
  * Jika ada keraguan: pilih {lang_name}
  * CRITICAL FOR PART 2: Language HARUS sama dengan Part 1
- GENDER LOCK: WAJIB SEBUTKAN GENDER SETIAP KARAKTER (Male/Female/Other).
  * Jangan biarkan gender karakter berubah antar-part.
  * Contoh: "Budi (Male)", "Siti (Female)".

RULES JUDUL / COMIC TITLE:
- BUATLAH JUDUL BARU yang menarik berdasarkan cerita user.
- JANGAN copy-paste input user mentah-mentah.
- Jika input user sangat panjang: Rangkum menjadi judul 3-5 kata yang catchy.
- Jika input user sangat pendek/biasa: Kembangkan menjadi judul yang puitis atau seru.
- Judul harus relevan dengan isi cerita.
- Judul HARUS dalam bahasa {lang_marker}

RULES FORMAT JSON:
- Output HARUS JSON valid saja, tidak ada teks lain.
- WAJIB MENGHASILKAN TEPAT 9 PANEL (panel_no 1 sampai 9). Jangan kurang, jangan lebih.
- DILARANG KERAS berhenti sebelum panel 9.
- DILARANG KERAS menggunakan placeholder seperti "...", "…", "TBD", atau lorem ipsum.
- SEMUA FIELD (narration, dialogues, panel_context) WAJIB DIISI dengan konten cerita yang kreatif, kohesif, dan detail.
- Format JSON:
{{
  "part_no": {part_no},
  "detected_language": "{language}",
  "language_enforced": "{lang_name}",
  "comic_title": "JUDUL BARU HASIL GENERASI DALAM {lang_marker} (Jangan pakai input user mentah, buatlah judul menarik)",
  "tagline": "Tagline singkat dalam {lang_marker}",
  "part_title": "Judul Kreatif Bagian {part_no} dalam {lang_marker}",
  "part_summary": "Ringkasan paragraf kejadian di bagian ini dalam {lang_marker}",
  "character_guide": {{ "NamaTokoh (Male/Female)": "Deskripsi fisik lengkap dalam {lang_marker}..." }},
  "ending_recap": "Ringkasan insiden penutup bagian ini dalam {lang_marker}",
  "panels": [
    {{
      "panel_no": 1,
      "panel_title": "Judul Panel dalam {lang_marker}",
      "narration": "Narasi deskriptif dalam {lang_marker}",
      "dialogues": ["Nama: Dialog dalam {lang_marker}"],
      "panel_context": "Deskripsi visual SANGAT DETAIL: karakter, pose, ekspresi, latar, pencahayaan."
    }},
    ... (generate panels 2 sampai 9)
  ]
}}

RULES PANEL:
- panel_no: 1..9 (harus urut dan tidak boleh duplikat)
- panel_title: Singkat & deskriptif (3-5 kata) dalam {lang_marker}
- narration: 1-2 kalimat yang natural dalam {lang_marker}. JANGAN KOSONG.
- dialogues: List string, format "Name: Dialog dalam {lang_marker}", max 2 items. JANGAN "..." ATAU PLACEHOLDER.
- panel_context: DETAIL & KONKRET untuk visual (warna, posisi, ekspresi, gerakan)
  * HARUS SPESIFIK: "Rambut cokelat panjang bergoyang, mata sedih biru, mengenakan cardigan merah maroon"
  * JANGAN AMBIGU: "kartun yang lucu" atau "tokoh bergerak"
  * SELALU SEBUTKAN: Karakter, setting, pose, ekspresi wajah, pakaian, aksesori, lighting
- character_guide: Jelaskan ciri fisik permanen tokoh dalam {lang_marker} agar tidak berubah di masa depan.
- ending_recap: Tuliskan satu kalimat yang menjelaskan kejadian terakhir di panel 9 sebagai penyambung, dalam {lang_marker}.

CRITICAL REMINDER:
- Output LANGUAGE is LOCKED to {lang_name}
- Do NOT attempt language detection
- Do NOT mix languages
- User explicitly chose {lang_name}

IMPORTANT:
- PASTIKAN ADA 9 PANEL (1 sampai 9). Jangan berhenti di tengah jalan.
- JIKA output terpotong, prioritaskan kelengkapan struktur JSON daripada panjang teks.
- JANGAN gunakan emoji dalam panel_context
- Karakter tetap KONSISTEN di semua panel Bagian {part_no}
- Family-friendly content. Tema religi/budaya (seperti puasa) diperbolehkan dan harus diolah secara positif.
- Panggil style dan nuansa dengan TEPAT
"""
    
    return prompt


# ============================================================
# STEP 2: MAKE TWO-PART SCRIPT (PARALLEL GENERATION)
# ============================================================
def make_two_part_script(user_story: str, style_id: Optional[str], nuances: Optional[List[str]] = None, language: str = 'id') -> Dict[str, Any]:
    """Generate a two-part comic script
    
    Args:
        user_story: The user's story input
        style_id: Style ID/key
        nuances: List of nuance IDs
        language: Output language ('en' for English, 'id' for Indonesian, default 'id')
    """
    sid, st = get_style(style_id)
    chosen_nuances = normalize_nuances(nuances)
    nuance_summary = nuance_label_summary(chosen_nuances)
    nuance_rules = nuance_rules_text(chosen_nuances)

    nuance_lines = [f"- {nid} ({(COMIC_NUANCES.get(nid) or {}).get('label', nid)})" for nid in chosen_nuances]
    
    # Ensure language is valid
    language = language.lower() if language else 'id'
    if language not in ('en', 'id'):
        language = 'id'
    
    lang_name = 'ENGLISH' if language == 'en' else 'INDONESIAN'
    lang_marker = 'Inggris' if language == 'en' else 'Indonesia'

    prompt = f"""
TASK: Create a comic script based on the user input.

LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is FIXED to: {lang_name}
- ALL narration, dialogues, and text MUST be in {lang_name}
- Do NOT auto-detect or change language
- Do NOT mix languages
- User has explicitly requested {lang_name} output

Buat naskah buku cerita dari input user berikut.

USER_INPUT:
{user_story}

STYLE CHOICE (apply consistently):
- style_id: {sid}
- style_label: {st["label"]}
- art_style: {st["art_style"]}
- color_mood: {st["color_mood"]}
- line_style: {st["line_style"]}
- camera: {st["camera"]}

NUANCE / MOOD CHOICE (apply consistently):
{chr(10).join(nuance_lines)}

RULES TAMBAHAN NUANSA:
{nuance_rules}

RULES KETAT:
- BAHASA OUTPUT: FIXED KE {lang_name}
  * Semua narasi, dialog, dan teks HARUS dalam bahasa {lang_marker}
  * Jangan deteksi atau ubah bahasa
  * Jangan gunakan bahasa campuran
- RULES JUDUL / COMIC TITLE:
  * Judul HARUS dalam bahasa {lang_marker} (MANDATORY!)
  * BUATLAH JUDUL BARU yang menarik berdasarkan cerita user
  * JANGAN copy-paste input user mentah-mentah
  * Jika input user sangat panjang: Rangkum menjadi judul 3-5 kata yang catchy
  * Jika input user sangat pendek/biasa: Kembangkan menjadi judul yang puitis atau seru
- Output harus 2 BAGIAN besar: part_no 1 dan 2.
- Masing-masing BAGIAN harus punya tepat 9 PANEL (panel_no 1 sampai 9). Jangan kurang, jangan lebih.
- DILARANG KERAS berhenti sebelum panel 9 di setiap bagian.
- Konsistensi karakter wajib ketat (nama/ciri/outfit).
- JIKA USER TIDAK MENYEBUT NAMA KARAKTER: Wajib gunakan nama Indonesia/Internasional yang kreatif.
- DESAIN KARAKTER: Bebas berkreasi.
- KONSISTENSI VISUAL SUPER PENTING: Tulis deskripsi "appearance" dan "outfit" sengan SANGAT DETAIL.
  * Contoh: "Rambut spiky cokelat tua, mata bulat biru, kaos merah dengan garis kuning vertikal, celana pendek hitam."
  * Hindari deskripsi ambigua seperti "baju bola keren". Harus spesifik warnad an bentuknya.
- GENDER LOCK: WAJIB SEBUTKAN GENDER SETIAP KARAKTER (Male/Female/Other) DAN PERTAHANKAN KONSISTEN.
  * Jangan biarkan gender karakter berubah antar-part. Gender adalah IMMUTABLE LOCK.
  * Contoh dalam character_guide: "Budi (Male): Anak laki-laki...", "Siti (Female): Anak perempuan...".
- Family-friendly. Tema religi/budaya (seperti puasa, dll) diperbolehkan.
- DILARANG KERAS menggunakan placeholder seperti "...", "…", "TBD", atau lorem ipsum.
- SEMUA FIELD WAJIB DIISI KONTEN.
- Setiap panel wajib punya:
  - panel_no (1..9)
  - panel_title
  - narration (1-2 kalimat) dalam {lang_marker}
  - dialogues (list max 2 baris; format "Nama: ..." dalam {lang_marker})
  - panel_context (visual wajib; jelas, konkret)
- BAGIAN 1 PANEL 1: Panel pembuka standar (ukuran 1/9 grid).
  - Tampilkan JUDUL buku cerita di dalam panel ini dengan jelas dalam {lang_marker}.
  - Visual tetap menggambarkan adegan pembuka cerita.

OUTPUT FORMAT (JSON):
{{
  "global": {{
    "comic_title": "JUDUL DALAM {lang_marker}",
    "tagline": "TAGLINE DALAM {lang_marker}",
    "language_code": "{language}",
    "style": {{
      "style_id": "{sid}",
      "style_label": "{st["label"]}",
      "art_style": "{st["art_style"]}",
      "color_mood": "{st["color_mood"]}",
      "line_style": "{st["line_style"]}",
      "camera": "{st["camera"]}"
    }},
    "nuances": {{
      "selected_ids": {json.dumps(chosen_nuances)},
      "selected_labels": "{nuance_summary}"
    }},
    "characters": [
      {{
        "name": "NAMA DALAM {lang_marker}",
        "appearance": "DESKRIPSI DALAM {lang_marker}",
        "outfit": "OUTFIT DALAM {lang_marker}",
        "personality": "KEPRIBADIAN DALAM {lang_marker}"
      }}
    ]
  }},
  "parts": [
    {{
      "part_no": 1,
      "part_title": "JUDUL BAGIAN DALAM {lang_marker}",
      "part_summary": "RINGKASAN DALAM {lang_marker}",
      "panels": [ {{ "panel_no": 1, "panel_title": "JUDUL DALAM {lang_marker}", "narration": "NARASI DALAM {lang_marker}", "dialogues": ["A: DIALOG DALAM {lang_marker}"], "panel_context": "..." }} ]
    }},
    {{
      "part_no": 2,
      "part_title": "JUDUL BAGIAN DALAM {lang_marker}",
      "part_summary": "RINGKASAN DALAM {lang_marker}",
      "panels": [ {{ "panel_no": 1, "panel_title": "JUDUL DALAM {lang_marker}", "narration": "NARASI DALAM {lang_marker}", "dialogues": ["A: DIALOG DALAM {lang_marker}"], "panel_context": "..." }} ]
    }}
  ]
}}

CRITICAL REMINDER:
- Output LANGUAGE is LOCKED to {lang_name}
- Do NOT attempt language detection
- Do NOT mix languages
- User explicitly chose {lang_name}
""".strip()

    logger.info("TEXT: build 2-part script via %s (style=%s, nuances=%s, language=%s) - PARALLEL DUAL-ENGINE architecture", TEXT_MODEL, sid, chosen_nuances, language)

    def _call_text_model(prompt_text: str, *, temperature: float, timeout_s: int = 90) -> str:
        data = vertex_generate_content(
            model=TEXT_MODEL,
            contents=[{"role": "user", "parts": [{"text": prompt_text}]}],
            generation_config={
                "temperature": float(temperature),
                "maxOutputTokens": 8192,
                "candidateCount": 1,
                "responseMimeType": "application/json",
            },
            safety_settings=DEFAULT_SAFETY_SETTINGS,
            timeout_s=timeout_s,
        )
        return extract_text_from_response(data)

    # ============================================================
    # NEW: PARALLEL GENERATION (Part 1 and Part 2 in threads)
    # ============================================================
    results = {}
    errors = {}
    part1_complete = threading.Event()  # Synchronization: Part 2 waits for Part 1
    
    def _generate_single_part(part_no: int) -> None:
        """Generate a single part (Part 1 or Part 2) independently in a thread"""
        try:
            # For Part 2: Wait for Part 1 to complete BEFORE generating
            if part_no == 2:
                logger.info("TEXT: Part 2 waiting for Part 1 to complete first...")
                part1_complete.wait(timeout=120)  # Wait max 120 seconds
                if 1 not in results:
                    logger.warning("TEXT: Part 1 not completed after timeout, proceeding anyway...")
                else:
                    logger.info("TEXT: Part 1 completed, Part 2 proceeding with continuity data...")
            
            logger.info(f"TEXT: Generating Part {part_no} in parallel thread (language={language})...")
            # Pass Part 1 data to Part 2 for continuity
            prev_part = results.get(1) if part_no == 2 else None
            part_prompt = _build_single_part_prompt(user_story, part_no, sid, chosen_nuances, nuance_summary, language, previous_part_data=prev_part)
            raw_text = _call_text_model(part_prompt, temperature=0.35, timeout_s=90)
            
            # DEBUG: Log raw AI response
            logger.debug(f"TEXT: Part {part_no} raw response length: {len(raw_text)} chars")
            logger.debug(f"TEXT: Part {part_no} raw response preview: {raw_text[:500]}...")
            
            try:
                part_data = safe_json_from_text(raw_text)
                # Validate single part shape
                if not isinstance(part_data, dict) or "panels" not in part_data:
                    raise ValueError("Part JSON missing 'panels' key")
                
                # DEBUG: Log panel data
                panels = part_data.get("panels", [])
                
                # ENFORCE LANGUAGE: Override detected_language with requested language
                part_data["detected_language"] = language
                part_data["language_enforced"] = lang_name
                
                # VALIDATE LANGUAGE CONSISTENCY IN PANELS
                has_mixed, mixed_panels_info = _validate_panel_language_consistency(panels, language)
                if has_mixed:
                    logger.warning(f"⚠️ TEXT: Part {part_no} contains MULTILINGUAL panels (mixed {language.upper()} with other languages):")
                    for mp in mixed_panels_info:
                        logger.warning(f"  Panel {mp['panel_no']}: English markers: {mp['english_markers']}, Indonesian markers: {mp['indonesian_markers']}")
                        logger.warning(f"    Narration preview: {mp['narration_preview']}")
                    logger.warning(f"⚠️ TEXT: Total mixed panels in Part {part_no}: {len(mixed_panels_info)} out of {len(panels)}")
                else:
                    logger.info(f"✅ TEXT: Part {part_no} language is CLEAN - no multilingual mixing detected")
                
                # LOG DETECTED LANGUAGE
                det_lang = part_data.get("detected_language", "UNKNOWN")
                logger.info(f"TEXT: Part {part_no} | Language ENFORCED: {language} ({lang_name}) | Panels: {len(panels)}")
                for i, panel in enumerate(panels[:3]):  # Log first 3 panels
                    logger.debug(f"TEXT: Part {part_no} Panel {i+1}:")
                    logger.debug(f"  - narration: {panel.get('narration', 'MISSING')[:80]}...")
                    logger.debug(f"  - panel_context: {panel.get('panel_context', 'MISSING')[:80]}...")
                    logger.debug(f"  - dialogues: {panel.get('dialogues', 'MISSING')}")
                
                results[part_no] = part_data
                logger.info(f"TEXT: Part {part_no} generated successfully!")
                
                # SIGNAL: If Part 1 completed, signal Part 2 to proceed
                if part_no == 1:
                    part1_complete.set()
                    logger.info("TEXT: Part 1 complete, signaling Part 2 to proceed...")
            except Exception as e1:
                logger.warning(f"TEXT: Part {part_no} JSON parse/shape failed, attempting repair. err={str(e1)}")
                
                # Try up to 2 repair attempts
                repaired_text = None
                for attempt in range(2):
                    repair_prompt = f"""
Kamu adalah "JSON Repair Bot" yang ahli dalam memperbaiki JSON rusak.
TUGAS: Perbaiki JSON untuk Part {part_no} agar valid JSON dan sesuai schema.

ATURAN KETAT:
- BAHASA: Wajib pertahankan bahasa dari JSON_RUSAK (Indo tetap Indo, Inggris tetap Inggris).
- Output HARUS hanya JSON valid. Tidak boleh ada teks lain, tidak boleh ada markdown code block.
- Gunakan json.loads compatible syntax.
- Fix missing commas, missing quotes, trailing commas.
- HARUS memiliki struktur:
  - "part_no": {part_no}
  - "part_title": "Judul bagian {part_no}"
  - "part_summary": "Ringkasan singkat"
  - "panels": [array of 9 panels]
  - Tiap panel wajib punya: panel_no, panel_title, narration, dialogues (array), panel_context
- JIKA panel kurang dari 9, generate panel filler dengan narration "Cerita berlanjut..." (sesuai bahasa input)

JSON_RUSAK:
{raw_text}
""".strip()
                    try:
                        repaired_text = _call_text_model(repair_prompt, temperature=0.0, timeout_s=60)
                        part_data = safe_json_from_text(repaired_text)
                        if isinstance(part_data, dict) and "panels" in part_data:
                            results[part_no] = part_data
                            logger.info(f"TEXT: Part {part_no} repaired successfully on attempt {attempt + 1}!")
                            
                            # SIGNAL: If Part 1 repaired successfully, signal Part 2
                            if part_no == 1:
                                part1_complete.set()
                                logger.info("TEXT: Part 1 repaired, signaling Part 2 to proceed...")
                            break
                    except Exception as repair_err:
                        logger.warning(f"TEXT: Part {part_no} repair attempt {attempt + 1} failed: {repair_err}")
                        if attempt == 1:
                            # Last attempt failed, try to generate fresh
                            raise ValueError(f"Part {part_no} JSON repair failed after 2 attempts")
        except Exception as e:
            logger.error(f"TEXT: Part {part_no} generation failed: {e}")
            errors[part_no] = str(e)
    
    # Launch 2 threads in parallel
    t1 = threading.Thread(target=_generate_single_part, args=(1,), daemon=False)
    t2 = threading.Thread(target=_generate_single_part, args=(2,), daemon=False)
    
    logger.info("TEXT: Starting parallel Part 1 and Part 2 generation...")
    t1.start()
    t2.start()
    
    # Wait for both to complete
    t1.join(timeout=120)
    t2.join(timeout=120)
    
    # Check results
    if 1 in results and 2 in results:
        logger.info("TEXT: Both parts generated successfully in parallel!")
        part1_data = results[1]
        part2_data = results[2]
        
        # VALIDATE LANGUAGE CONSISTENCY between Part 1 and Part 2
        part1_lang = part1_data.get("detected_language", language)
        part2_lang = part2_data.get("detected_language", language)
        
        logger.info(f"TEXT: Language Check - Part 1: {part1_lang}, Part 2: {part2_lang}, Requested: {language}")
        
        if part1_lang != part2_lang:
            logger.warning(f"TEXT: MISMATCH! Part 1 language ({part1_lang}) differs from Part 2 ({part2_lang})")
            logger.warning("TEXT: Forcing Part 2 language to match Part 1...")
            part2_data["detected_language"] = part1_lang
            part2_data["language_enforced"] = part1_lang
            logger.info(f"TEXT: Forced Part 2 language to: {part1_lang}")
        else:
            logger.info(f"TEXT: Language consistent across both parts: {part1_lang}")
        
        # Combine into final script structure
        # Prioritize AI-generated title from Part 1, fallback to user input
        ai_title = part1_data.get("comic_title")
        final_title = ai_title or (user_story.split('\n')[0][:100] if user_story else "Untitled")
        final_tagline = part1_data.get("tagline") or "Cerita berkesan dari hati"

        logger.info(f"TEXT: Computed Comic Title: '{final_title}' (AI-Generated: {bool(ai_title)})")

        script = {
            "global": {
                "comic_title": final_title,
                "tagline": final_tagline,
                "style": {
                    "style_id": sid,
                    "style_label": st["label"],
                    "art_style": st["art_style"],
                    "color_mood": st["color_mood"],
                    "line_style": st["line_style"],
                    "camera": st["camera"]
                },
                "nuances": {
                    "selected_ids": chosen_nuances,
                    "selected_labels": nuance_summary
                },
                "language_code": language,
                "language_enforced": lang_name,
                "characters": []
            },
            "parts": [part1_data, part2_data]
        }
        
        validate_script_shape(script)
        logger.info("TEXT: Parallel generation completed successfully!")
        return script
    
    else:
        # Fallback: If parallel failed, try sequential
        logger.warning(f"TEXT: Parallel generation incomplete (Part1: {'OK' if 1 in results else 'FAIL'}, Part2: {'OK' if 2 in results else 'FAIL'}). Falling back to sequential...")
        logger.warning(f"TEXT: Errors: {errors}")
        logger.warning(f"TEXT: Using fallback with language={language}")
        
        nuance_rules = nuance_rules_text(chosen_nuances)
        nuance_lines = [f"- {nid} ({(COMIC_NUANCES.get(nid) or {}).get('label', nid)})" for nid in chosen_nuances]
        
        # Use the language parameter, not title detection (FIX for mixed language issue)
        lang_name = 'ENGLISH' if language == 'en' else 'INDONESIAN'
        lang_marker = 'English' if language == 'en' else 'Indonesia'

        prompt = f"""
TASK: Create a comic script based on the user input.

LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is FIXED to: {lang_name}
- ALL narration, dialogues, and text MUST be in {lang_name}
- Do NOT auto-detect or change language based on title
- Do NOT mix languages
- User has explicitly requested {lang_name} output

Buat naskah buku cerita dari input user berikut.

USER_INPUT:
{user_story}

STYLE CHOICE (apply consistently):
- style_id: {sid}
- style_label: {st["label"]}
- art_style: {st["art_style"]}
- color_mood: {st["color_mood"]}
- line_style: {st["line_style"]}
- camera: {st["camera"]}

NUANCE / MOOD CHOICE (apply consistently):
{chr(10).join(nuance_lines)}

RULES TAMBAHAN NUANSA:
{nuance_rules}

RULES KETAT:
- BAHASA OUTPUT: FIXED KE {lang_name}
  * Semua narasi, dialog, dan teks HARUS dalam bahasa {lang_marker}
  * Jangan deteksi atau ubah bahasa
  * Jangan gunakan bahasa campuran
- RULES JUDUL / COMIC TITLE:
  * Judul HARUS dalam bahasa {lang_marker} (MANDATORY!)
  * BUATLAH JUDUL BARU yang menarik berdasarkan cerita user
  * JANGAN copy-paste input user mentah-mentah
  * Jika input user sangat panjang: Rangkum menjadi judul 3-5 kata yang catchy
  * Jika input user sangat pendek/biasa: Kembangkan menjadi judul yang puitis atau seru
- Output harus 2 BAGIAN besar: part_no 1 dan 2.
- Masing-masing BAGIAN harus punya tepat 9 PANEL (panel_no 1 sampai 9). Jangan kurang, jangan lebih.
- DILARANG KERAS berhenti sebelum panel 9 di setiap bagian.
- Konsistensi karakter wajib ketat (nama/ciri/outfit).
- JIKA USER TIDAK MENYEBUT NAMA KARAKTER: Wajib gunakan nama Indonesia/Internasional yang kreatif.
- DESAIN KARAKTER: Bebas berkreasi.
- KONSISTENSI VISUAL SUPER PENTING: Tulis deskripsi "appearance" dan "outfit" sengan SANGAT DETAIL.
  * Contoh: "Rambut spiky cokelat tua, mata bulat biru, kaos merah dengan garis kuning vertikal, celana pendek hitam."
  * Hindari deskripsi ambigua seperti "baju bola keren". Harus spesifik warna dan bentuknya.
- Family-friendly. Tema religi/budaya (seperti puasa, dll) diperbolehkan.
- DILARANG KERAS menggunakan placeholder seperti "...", "…", "TBD", atau lorem ipsum.
- SEMUA FIELD WAJIB DIISI KONTEN.
- Setiap panel wajib punya:
  - panel_no (1..9)
  - panel_title (dalam {lang_marker})
  - narration (1-2 kalimat dalam {lang_marker}, JANGAN KOSONG)
  - dialogues (list max 2 baris; format "Nama: dalam {lang_marker}", JANGAN KOSONG)
  - panel_context (visual wajib; jelas, konkret)
- BAGIAN 1 PANEL 1: Panel pembuka standar (ukuran 1/9 grid).
  - Tampilkan JUDUL buku cerita di dalam panel ini dengan jelas dalam {lang_marker}.
  - Visual tetap menggambarkan adegan pembuka cerita.

OUTPUT FORMAT (JSON):
{{
  "global": {{
    "comic_title": "Judul Komik dalam {lang_marker}",
    "tagline": "Tagline menarik dalam {lang_marker}",
    "language_code": "{language}",
    "detected_language": "{language}",
    "style": {{
      "style_id": "{sid}",
      "style_label": "{st["label"]}",
      "art_style": "{st["art_style"]}",
      "color_mood": "{st["color_mood"]}",
      "line_style": "{st["line_style"]}",
      "camera": "{st["camera"]}"
    }},
    "nuances": {{
      "selected_ids": {json.dumps(chosen_nuances)},
      "selected_labels": "{nuance_summary}"
    }},
    "characters": [
      {{
        "name": "Nama Karakter dalam {lang_marker}",
        "gender": "Male/Female/Other",
        "appearance": "Deskripsi fisik dalam {lang_marker}...",
        "outfit": "Pakaian dalam {lang_marker}...",
        "personality": "Sifat dalam {lang_marker}..."
      }}
    ]
  }},
  "parts": [
    {{
      "part_no": 1,
      "part_title": "Judul Bagian 1 dalam {lang_marker}",
      "part_summary": "Ringkasan bagian 1 dalam {lang_marker}",
      "panels": [ {{ "panel_no": 1, "panel_title": "Judul Panel dalam {lang_marker}", "narration": "Narasi cerita dalam {lang_marker}...", "dialogues": ["Nama: Dialog dalam {lang_marker}..."], "panel_context": "Deskripsi visual..." }} ]
    }},
    {{
      "part_no": 2,
      "part_title": "Judul Bagian 2 dalam {lang_marker}",
      "part_summary": "Ringkasan bagian 2 dalam {lang_marker}",
      "panels": [ {{ "panel_no": 1, "panel_title": "Judul Panel dalam {lang_marker}", "narration": "Narasi cerita dalam {lang_marker}...", "dialogues": ["Nama: Dialog dalam {lang_marker}..."], "panel_context": "Deskripsi visual..." }} ]
    }}
  ]
}}
""".strip()

        full_prompt = f"SYSTEM:\n{SYSTEM_PROMPT}\n\nUSER:\n{prompt}\n"
        raw_text = _call_text_model(full_prompt, temperature=0.35, timeout_s=180)

        try:
            script = safe_json_from_text(raw_text)
            validate_script_shape(script)
        except Exception as e1:
            logger.warning("TEXT: Sequential JSON parse/shape failed, attempting repair. err=%s", str(e1))
            repair_prompt = f"""
Kamu adalah "JSON Repair Bot".
TUGAS: Perbaiki JSON berikut agar valid JSON dan sesuai schema output yang diminta sebelumnya.

ATURAN KETAT:
- BAHASA: Wajib pertahankan bahasa dari JSON_RUSAK.
- Output HARUS hanya JSON valid. Tidak boleh ada teks lain.
- Jangan menambah cerita baru. Hanya perbaiki sintaks JSON (koma, kutip, kurung, array/object).
- Pertahankan struktur yang diminta:
  - object root dengan "global" dan "parts"
  - "parts" harus 2 item, masing-masing punya part_no 1 dan 2
  - tiap part punya "panels" berisi 9 panel (panel_no 1..9)
  - tiap panel punya: panel_no, panel_title, narration, dialogues, panel_context

JSON_RUSAK:
{raw_text}
""".strip()
            repaired_text = _call_text_model(repair_prompt, temperature=0.0, timeout_s=60)
            script = safe_json_from_text(repaired_text)
            validate_script_shape(script)

        # Ensure nuance metadata consistent
        if isinstance(script.get("global"), dict):
            script["global"].setdefault("nuances", {})
            if isinstance(script["global"]["nuances"], dict):
                script["global"]["nuances"]["selected_ids"] = chosen_nuances
                script["global"]["nuances"]["selected_labels"] = nuance_summary

        return script


# ============================================================
# CONTINUITY SUMMARY
# ============================================================
def summarize_part_for_continuity(part: Dict[str, Any]) -> dict:
    """Extract continuity data from Part 1 for Part 2 generation and rendering.
    
    Returns dict with:
    - summary: Text summary for narrative continuity
    - character_guide: Character descriptions with gender lock  
    - ending_recap: Last panel recap for story continuation
    """
    part_summary = (part.get("part_summary") or "").strip()
    
    character_guide = part.get("character_guide", {})
    if not character_guide and isinstance(character_guide, str):
        try:
            character_guide = json.loads(character_guide)
        except:
            character_guide = {}
    
    ending_recap = (part.get("ending_recap") or "").strip()
    part_title = (part.get("part_title") or "").strip()
    
    contexts: List[str] = []
    for p in (part.get("panels") or [])[:9]:
        c = (p.get("panel_context") or "").strip()
        if c:
            contexts.append(c)
    
    summary_text = part_summary
    if contexts:
        summary_text += "\nKonteks visual penting: " + " | ".join(contexts[:6])
    summary_text = summary_text[:1100]
    
    return {
        "summary": summary_text,
        "character_guide": character_guide,
        "ending_recap": ending_recap,
        "part_title": part_title,
        "part_summary": part_summary
    }


# ============================================================
# BUILD IMAGE PROMPT (OPTION B: TEXT INSIDE IMAGE) + NUANCE
# ============================================================
def _dialogue_lines(dialogues: Any) -> List[str]:
    if not isinstance(dialogues, list):
        return []
    cleaned: List[str] = []
    for x in dialogues:
        s = str(x).strip()
        if s:
            cleaned.append(s)
    return cleaned[:2]


def _nuance_visual_rules(global_data: Dict[str, Any]) -> str:
    gnu = global_data.get("nuances") if isinstance(global_data.get("nuances"), dict) else {}
    ids = gnu.get("selected_ids") if isinstance(gnu, dict) else None
    chosen: List[str] = []
    if isinstance(ids, list):
        for x in ids:
            sx = str(x).strip()
            if sx and sx in COMIC_NUANCES and sx not in chosen:
                chosen.append(sx)
    if not chosen:
        chosen = list(DEFAULT_NUANCES)

    lines = ["NUANCE VISUAL + WRITING RULES (apply strongly):"]
    for nid in chosen:
        n = COMIC_NUANCES.get(nid) or {}
        lines.append(f"- {nid}: {n.get('label', nid)}")
    lines.append("")
    lines.append(
        "Enforce the selected nuance through: facial expressions, pacing, props, background mood, and wording in captions/bubbles."
    )
    return "\n".join(lines)


def build_image_prompt_3x3(global_data: Dict[str, Any], part: Dict[str, Any], prev_continuity_data: dict = None) -> str:
    # Extract style from global_data - fallback to COMIC_STYLES if AI-generated style is incomplete
    raw_style = global_data.get("style", {}) if isinstance(global_data.get("style"), dict) else {}
    style_id = raw_style.get("style_id", "") or DEFAULT_STYLE_ID
    
    # If style_id exists in COMIC_STYLES, use the original definition (more reliable than AI output)
    if style_id in COMIC_STYLES:
        style = COMIC_STYLES[style_id].copy()
        style["style_id"] = style_id
        logger.info(f"IMAGE PROMPT: Using style '{style_id}' from COMIC_STYLES")
    else:
        # Fallback to AI-generated style or defaults
        style = raw_style if raw_style else COMIC_STYLES[DEFAULT_STYLE_ID].copy()
        style["style_id"] = style_id or DEFAULT_STYLE_ID
        logger.warning(f"IMAGE PROMPT: Style '{style_id}' not found, using fallback")
    
    characters = global_data.get("characters", [])
    if not isinstance(characters, list):
        characters = []

    comic_title = (global_data.get("comic_title") or "").strip() or "Judul buku cerita"
    tagline = (global_data.get("tagline") or "").strip()

    # Build detailed character bible for consistency - INCLUDES GENDER LOCK
    char_bible_lines = []
    for c in characters[:4]:
        if not isinstance(c, dict):
            continue
        char_name = c.get('name', 'Karakter')
        char_appearance = c.get('appearance', '')
        char_outfit = c.get('outfit', '')
        char_personality = c.get('personality', '')
        
        # ADDED: Extract gender if available (new field support)
        char_gender = c.get('gender', '')  
        
        # Build comprehensive character description with gender lock
        gender_note = f"; GENDER: {char_gender}" if char_gender else ""
        char_bible_lines.append(
            f"- {char_name}: APPEARANCE: {char_appearance}; OUTFIT: {char_outfit}; PERSONALITY: {char_personality}{gender_note}"
        )
    char_bible = "\n".join(char_bible_lines)
    
    # Fallback if character bible is empty (critical for reliable image generation)
    if not char_bible:
        story_idea_context = global_data.get("story_idea_context", "")
        if story_idea_context:
            char_bible = f"""
- NO PRE-DEFINED CHARACTERS FOUND. INFER FROM STORY CONTEXT:
STORY IDEA: "{story_idea_context}"
- INSTRUCTION: Identify the main characters/subjects from the STORY IDEA above.
- If the story is about ANIMALS (e.g. Cat, Dog), draw them as CUTE ANIMALS.
- If the story is about people, destign them consistently.
- Maintain these inferred designs for all 9 panels.
"""
        else:
            char_bible = "- Create visually consistent main characters."

    panels_list = part.get("panels") or []
    panels_sorted = sorted(
        [p for p in panels_list if isinstance(p, dict)],
        key=lambda x: int(x.get("panel_no", 0) or 0),
    )

    part_no = int(part.get("part_no") or 1)
    
    panel_lines = []
    for panel in panels_sorted[:9]:
        pn = int(panel.get("panel_no") or 0)
        title = (panel.get("panel_title") or "").strip()
        narr = (panel.get("narration") or "").strip()
        dlgs = _dialogue_lines(panel.get("dialogues"))
        ctx = (panel.get("panel_context") or "").strip()

        dblock = "\n".join([f"- {d}" for d in dlgs]) if dlgs else "- (no dialogue)"
        
        # SPECIAL: PART 1 PANEL 1 IS COVER/POSTER - NO BUBBLES
        # Standard panel processing (Part 1 Panel 1 handled same as others but with title)
        extra = ""
        if part_no == 1 and pn == 1:
            extra = f"TEXT INSTRUCTION: Render the story title '{comic_title}' clearly at the top."

        panel_lines.append(
            f"""PANEL {pn}: {title}
VISUAL: {ctx}
NARRATION (caption 1-2 sentences, in the language of the narrative): {narr}
DIALOGUE (speech bubbles, max 2):
{dblock}
{extra}
""".strip()
        )

    part_title = (part.get("part_title") or "").strip()
    part_summary = (part.get("part_summary") or "").strip()

    # Explicit pixel-perfect grid specification to remove ambiguity for the model
    # Values are derived from global constants to ensure consistency
    global CANVAS_WIDTH, CANVAS_HEIGHT, PANEL_WIDTH, PANEL_HEIGHT, GUTTER_WIDTH, TARGET_AR
    
    explicit_grid_spec = f"""
⚠️⚠️⚠️ GRID SPECIFICATION (ABSOLUTE - NO VARIATION) ⚠️⚠️⚠️

IMAGE CANVAS DIMENSIONS:
- Width: EXACTLY {CANVAS_WIDTH} pixels (1080px)
- Height: EXACTLY {CANVAS_HEIGHT} pixels (1620px)
- Aspect Ratio: {TARGET_AR} (2:3)

3×3 GRID LAYOUT:
- Rows: 3
- Columns: 3
- Total Panels: 9 (no more, no less)

EACH PANEL MUST BE:
- Width: EXACTLY {PANEL_WIDTH} pixels (1080÷3 = 360px per panel)
- Height: EXACTLY {PANEL_HEIGHT} pixels (1620÷3 = 540px per panel)
- Size: {PANEL_WIDTH}×{PANEL_HEIGHT} pixels EXACTLY
- Gutter/Border between panels: {GUTTER_WIDTH} pixels (FULL BLEED - panels touch edges)

VERIFICATION CHECKLIST (DO THIS BEFORE GENERATING):
✓ 3 columns × {PANEL_WIDTH}px = {3 * PANEL_WIDTH}px = {CANVAS_WIDTH}px (width matches? YES)
✓ 3 rows × {PANEL_HEIGHT}px = {3 * PANEL_HEIGHT}px = {CANVAS_HEIGHT}px (height matches? YES)
✓ Individual Panel Orientation: PORTRAIT (tall, not square or landscape)
✓ Aspect Ratio: {TARGET_AR} overall, which makes each panel vertically elongated.
✓ All panels are identical size: {PANEL_WIDTH}×{PANEL_HEIGHT}px
✓ Panel 1 (top-left) = Panel 9 (bottom-right) in dimensions
✓ No merged panels, no variable sizes
✓ Image fills entire canvas (full bleed, no white borders)
✓ Thin black gridlines (1px) between panels only

FINAL OUTPUT CHECK (BEFORE SUBMITTING IMAGE):
- Count pixels: Top-left to top-right = {CANVAS_WIDTH}px? ✓
- Count pixels: Top-left to bottom-left = {CANVAS_HEIGHT}px? ✓
- Every panel corner to corner = {PANEL_WIDTH}×{PANEL_HEIGHT}? ✓
- If ANY answer is NO → REGENERATE with correct dimensions
""".strip()
    # SINGLE UNIFIED GRID RULE FOR ALL PARTS (1 and 2)
    grid_rules = """
GRID LAYOUT RULES (CRITICAL):
- The image MUST be a PERFECT 3x3 GRID of 9 EQUAL-SIZED PANELS.
- CRITICAL: Every panel MUST be exactly 1/3 width and 1/3 height of the page.
- DO NOT merge panels. DO NOT make Panel 1 larger.
- Layout MUST be identical for Part 1 and Part 2.
- ABSOLUTELY NO white borders or margins around the page edges.
- Full bleed: all panels must touch the edges of the image file.
""".strip()

    text_rules = """
TEXT RULES (CRITICAL):
- Render all written text in the exact language provided (English or Indonesian), perfectly readable.
- TEXT MARGINS: Keep all text/bubbles at least 50 PIXELS AWAY from panel edges (Top, Bottom, Left, Right).
- BALANCED PLACEMENT: For titles and narration, CENTER them horizontally with EQUAL left/right margins.
- TOP GAP: Absolutely NO text touching the top edge. Leave a defined header space.
- Use large font sizes for phone portrait viewing.
- Use high-contrast caption boxes and speech bubbles.
- VERTICAL COMPOSITION: Frame characters and subjects in a PORTRAIT (vertically tall) composition within each 1/3 cell.
- IMPORTANT: Ensure the final output is suitable for vertical cropping (mobile portrait view).
- Avoid distorted letters, random symbols, or unreadable typography.
- Do NOT place text over faces.
- For each panel:
  * 1 narration caption box (bottom or top) using the provided NARRATION.
  * up to 2 speech bubbles using the provided DIALOGUE lines.

VISUAL SAFE AREA & FRAMING (CRITICAL - BALANCED MARGINS):
- BALANCED PADDING: Ensure EQUAL "breathing room" (empty space) on ALL 4 SIDES (Top, Bottom, Left, Right) between the subject and the panel borders.
- CENTER THE ACTION: Place main characters and text centrally to maintain this symmetry.
- DO NOT crowd the edges. If a character is on the left, balance the right side with background depth, but keep the SUBJECT with a buffer from the edge.
- PADDING SIZE: Maintain at least 15% clear background space from the panel edges for portraits.
- BACKGROUND EXTENSION: Background art MUST extend to the edges (full bleed), BUT important elements (faces, hands, text) MUST have this symmetrical safety margin.
- ERROR IF: Content feels "stuck" to one side or the top/bottom edges.
""".strip()

    layout_rules = f"""
{explicit_grid_spec}

LAYOUT / CANVAS (CRITICAL - MUST FOLLOW EXACTLY FOR ALL PARTS):
- Single image canvas MUST be portrait with exact aspect ratio {TARGET_AR} (like 1080x1620 or 1024x1536).
- Draw a PERFECT 3x3 grid of 9 EQUAL panels.
- PANELS MUST FILL THE ENTIRE CANVAS EDGE-TO-EDGE (FULL BLEED) - THIS APPLIES TO PART 1 AND PART 2 EQUALLY.
- ABSOLUTELY NO WHITE BORDERS, NO FRAMES, NO MARGINS around the outer edges of the image.
- The grid lines must be THIN BLACK lines (1-2px). Panel artwork MUST touch the very edge of the canvas.
- The image must look like a digital comic page, NOT a printed book scanned with white paper borders.
- Even if a panel contains a "poster" design, the artwork must extend fully to the panel edges with no internal margins.
- HOWEVER, Keep important TEXT and FACES inside the "Safe Zone" (center of the panel), away from the cut lines.
""".strip()

    # GRID ISOLATION RULES (CRITICAL)
    isolation_rules = """
GRID ISOLATION RULES (MANDATORY):
- CONTENT MUST NOT CROSS GRID LINES.
- Do NOT let Text, Speech Bubbles, or Characters cross from one panel to another.
- Each panel is a completely separate container.
- THE TITLE (if any) MUST BE FULLY INSIDE PANEL 1. Do not spread title across top panels.
- If text crosses a grid line, it will be cut in half and ruined.
- Keep all artwork strictly inside its 1/3 cell boundaries.
""".strip()

    # Build continuity awareness for Part 2
    prev_continuity_section = ""
    if prev_continuity_data and isinstance(prev_continuity_data, dict):
        prev_summary = prev_continuity_data.get("summary", "")
        prev_chars = prev_continuity_data.get("character_guide", {})
        prev_ending = prev_continuity_data.get("ending_recap", "")
        prev_title = prev_continuity_data.get("part_title", "")
        
        if prev_chars:
            char_guide_json = json.dumps(prev_chars, indent=2, ensure_ascii=False)
            prev_continuity_section = f"""

⚠️ CRITICAL: CHARACTER CONSISTENCY FROM PART 1

Part 1 Title: {prev_title}
Part 1 Summary: {prev_summary}
How Part 1 Ends: {prev_ending}

Character Reference From Part 1:
{char_guide_json}

⚠️ ENFORCE THESE RULES FOR PART 2 IMAGES:
- CHARACTER CONSISTENCY: Every character appearance from Part 1 must be EXACTLY replicated
- GENDER LOCK: Each character gender MUST be identical (Male/Female)
- FACIAL FEATURES: Same shape, color eyes, hair color  
- OUTFITS: Same clothing unless explicitly stated to change
- RECOGNITION: Characters should be immediately recognizable across parts
- Copy Part 1 character appearances directly into Part 2 panels
"""

    # Character consistency rules - CRITICAL for multi-page comics
    # ADDED: Explicit gender lock for cross-part consistency
    gender_lock_rules = ""
    if part_no == 2 and char_bible:
        # Extract gender information from CHARACTER BIBLE for Part 2
        gender_lock_rules = """

⚠️ GENDER LOCK (MANDATORY FOR PART 2) ⚠️:
- EVERY character's GENDER MUST be IDENTICAL to Part 1.
- Male characters MUST remain MALE in appearance and presentation.
- Female characters MUST remain FEMALE in appearance and presentation.
- Do NOT change gender/sex based on any artistic reason.
- Consistency of sex/gender is HIGHER priority than minor appearance variations.
"""
    
    character_consistency_rules = f"""
{isolation_rules}

CHARACTER CONSISTENCY (MANDATORY - HIGHEST PRIORITY):
- EVERY character MUST look EXACTLY THE SAME in EVERY panel they appear.
- Maintain IDENTICAL: face shape, eye color, hair color, hairstyle, skin tone, body type.
- Maintain IDENTICAL outfit/clothing unless explicitly stated to change.
- Characters should be immediately recognizable across all panels.
- Do NOT vary character appearances for "artistic" reasons.
- If a character appears in panel 1 and panel 9, they MUST look like the SAME person.
- Reference the CHARACTER BIBLE above for each character's fixed appearance.
{gender_lock_rules}
""".strip()

    # STRICT 3x3 GRID REQUIREMENT - placed at the very beginning
    strict_3x3_opening = """
⚠️⚠️⚠️ MANDATORY GRID REQUIREMENT - READ THIS FIRST ⚠️⚠️⚠️
THIS IMAGE MUST BE A PERFECT 3x3 GRID OF 9 EQUAL-SIZED PANELS.
- 3 columns × 3 rows = 9 panels total
- Each panel is EXACTLY 1/3 width and 1/3 height
- ALL 9 panels MUST be the SAME SIZE - no exceptions
- Panel 1 is NOT bigger than other panels
- DO NOT merge any panels
- DO NOT create 2x2, 2x3, or any other layout
- ONLY 3x3 GRID IS ACCEPTABLE
""".strip()

    # Sacred character rules (prophets, companions, saints)
    sacred_character_rules = """
SACRED CHARACTER DEPICTION RULES (MANDATORY):
- For prophets (Nabi), companions of prophets (Sahabat Nabi), and saints (Orang Suci):
  * Their faces MUST be obscured/hidden with DIVINE LIGHT (bright white/golden glow)
  * Show their silhouette, body, and clothing clearly
  * Face area should emit radiant light that obscures facial features
  * Use soft, ethereal glow effect around the head/face region
  * Never show clear facial features for these sacred figures
- Examples of sacred figures: Prophet Muhammad, Prophet Ibrahim, Prophet Musa, Prophet Isa, Abu Bakar, Umar, Utsman, Ali, Khadijah, etc.
- When in doubt if a character is sacred, apply the light-obscured face treatment
""".strip()

    continuity = prev_continuity_section if prev_continuity_section else "Previous part summary: (first part)"
    nuance_rules = _nuance_visual_rules(global_data)

    # 3x3 reminder in the middle
    grid_reminder_mid = """
⚠️ REMINDER: 3x3 GRID CHECK ⚠️
Before proceeding, verify: Are you creating EXACTLY 9 equal-sized panels in a 3×3 grid?
If not, STOP and restart with the correct 3×3 layout.
""".strip()

    # 3x3 final check
    grid_final_check = """
⚠️⚠️⚠️ FINAL 3x3 GRID VERIFICATION ⚠️⚠️⚠️
Before finalizing the image, check:
□ Is the grid exactly 3 columns × 3 rows?
□ Are all 9 panels the SAME SIZE (each 1/3 × 1/3)?
□ Is Panel 1 the same size as Panel 9?
□ Are there no merged or larger panels?
If ANY answer is NO, the output is INVALID. Regenerate with correct 3×3 grid.
""".strip()

    return f"""
{strict_3x3_opening}

Create ONE high-quality COMIC PAGE as a portrait phone-friendly image.

{layout_rules}

{grid_reminder_mid}

{character_consistency_rules}

{sacred_character_rules}

STYLE (consistent across all panels):
- style_id: {style.get("style_id","")}
- art_style: {style.get("art_style","clean modern comic")}
- color_mood: {style.get("color_mood","cinematic warm")}
- line_style: {style.get("line_style","clean ink lines, sharp")}
- camera: {style.get("camera","simple cinematic framing")}

{nuance_rules}

CHARACTER BIBLE (MUST be followed exactly in every panel):
{char_bible}
- IMPORTANT: If characters are ANIMALS (e.g., Cat, Dog), draw them as ANIMALS, not humans with animal ears. Unless stated "Anthromorphic".
- If the story is about "Cat and Dog", draw a generic cute Cat and Dog if no appearance is listed.

STORY CONTINUITY:
{continuity}

TARGET PART:
Part {part_no}: {part_title}
Summary: {part_summary}

{grid_rules}

{text_rules}

PANELS (reading order left-to-right, top-to-bottom):
{chr(10).join(panel_lines)}

QUALITY REQUIREMENTS (MANDATORY):
- 2K ULTRA HD RESOLUTION, Extremely Detailed, Masterpiece.
- Sharp focus, high fidelity, 8k texture quality.
- PERFECT 3x3 grid alignment with edge-to-edge panels (FULL BLEED).
- ALL 9 PANELS MUST BE IDENTICAL SIZE (each exactly 1/3 width × 1/3 height).
- IDENTICAL character faces/outfits across all panels - this is CRITICAL.
- Consistent art style and color palette throughout.
- COMIC ELEMENTS: Ensure speech bubbles and captions are VISIBLE, LEGIBLE, and contain the text provided.

ANTI-WHITE-BORDER CHECK (CRITICAL - APPLIES TO ALL PARTS):
- The ENTIRE canvas must be filled with colored artwork.
- There must be ZERO white/light pixels at any of the 4 edges (top, bottom, left, right).
- The panels must TOUCH the very edge of the image file.
- If you see any white/light margin or border in your output, you have FAILED the task.
- The image background color must extend to the edges - NO paper-white frames.

{grid_final_check}
""".strip()


def generate_3x3_grid_image(prompt: str) -> Image.Image:
    """Generate 3x3 grid image from AI model with correct endpoint selection."""
    ai_start = time.time()
    
    # -------------------------------------------------------------------------
    # BRANCH: IMAGEN MODELS (Must use :predict endpoint)
    # -------------------------------------------------------------------------
    if "imagen" in IMAGE_MODEL.lower() or "imagegeneration" in IMAGE_MODEL.lower():
        logger.info("IMAGE: calling %s (Imagen API) [Option B]", IMAGE_MODEL)
        
        # Hardcode us-central1 for Imagen availability
        location = "us-central1"
        url = f"https://{location}-aiplatform.googleapis.com/v1/projects/{PROJECT_ID}/locations/{location}/publishers/google/models/{IMAGE_MODEL}:predict"
        
        token = get_access_token()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        
        # Imagen parameters
        # Note: Imagen 3 (Standard) does not support 2:3 directly. 
        # We use 3:4 as the closest supported ratio to avoid API errors.
        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {
                "sampleCount": 1,
                "aspectRatio": "3:4" 
            }
        }
        
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=180)
            
            if r.status_code != 200:
                logger.error(f"Imagen API Error {r.status_code}: {r.text}")
                raise RuntimeError(f"Imagen API Error {r.status_code}: {r.text}")
            
            res = r.json()
            preds = res.get("predictions", [])
            if not preds:
                 raise RuntimeError("No predictions returned from Imagen")
                 
            # Extract image base64
            b64_data = preds[0].get("bytesBase64Encoded")
            if not b64_data:
                raise RuntimeError("No bytesBase64Encoded in prediction")
                
            import base64
            img_bytes = base64.b64decode(b64_data)
            
            ai_elapsed = time.time() - ai_start
            logger.info(f"IMAGE: Imagen generation completed in {ai_elapsed:.1f}s")
            
            return Image.open(BytesIO(img_bytes)).convert("RGB")
            
        except Exception as e:
            logger.error(f"Imagen generation failed: {e}")
            raise

    # -------------------------------------------------------------------------
    # BRANCH: GEMINI MODELS (Must use :generateContent endpoint)
    # -------------------------------------------------------------------------
    else:
        logger.info("IMAGE: calling %s (Gemini API) [Option B]", IMAGE_MODEL)
        
        data = vertex_generate_content(
            model=IMAGE_MODEL,
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
            generation_config={
                "temperature": 0.0,
                "candidateCount": 1,
                "responseModalities": ["IMAGE"],
            },
            safety_settings=DEFAULT_SAFETY_SETTINGS,
            timeout_s=180,
        )
        
        ai_elapsed = time.time() - ai_start
        logger.info(f"IMAGE: AI generation completed in {ai_elapsed:.1f}s")
    
        imgs = extract_inline_images_from_response(data)
        if not imgs:
            txt = extract_text_from_response(data)
            raise RuntimeError(f"No image returned from model. Text response: {txt[:1200]}")
    
        mime, img_bytes = imgs[0]
        try:
            im = Image.open(BytesIO(img_bytes)).convert("RGB")
            return im
        except Exception as e:
            raise RuntimeError(f"Failed to decode image bytes (mime={mime}): {e}")


# ============================================================
# MICROSERVICE HELPER
# ============================================================
def call_smart_crop_service(grid_gcs_url: str, job_id: str, part_no: int) -> List[str]:
    """
    Call external Cloud Function to crop panels.
    Returns: List of GCS public URLs for the panels.
    """
    crop_start = time.time()
    
    # URL will be set via Environment Variable on deployment
    svc_url = _env("SMART_CROP_SERVICE_URL", "")
    
    if not svc_url:
        raise RuntimeError("Smart Crop Service URL not configured")
        
    payload = {
        "image_url": grid_gcs_url,
        "job_id": job_id,
        "part_no": part_no,
        "bucket_name": GCS_BUCKET_NAME
    }
    
    # OPTIMIZED: Reduced timeout from 300s to 120s
    resp = requests.post(svc_url, json=payload, timeout=120)
    resp.raise_for_status()
    
    data = resp.json()
    if not data.get("ok"):
        raise RuntimeError(f"Service returned error: {data.get('error')}")
    
    crop_elapsed = time.time() - crop_start
    logger.info(f"Smart Crop completed in {crop_elapsed:.1f}s for part {part_no}")
        
    return data.get("panel_urls", [])


# ============================================================
# RENDER A PART
# ============================================================
def render_part_payload(script: Dict[str, Any], part_no: int, *, job_id: Optional[str] = None, style: Optional[str] = None) -> Dict[str, Any]:
    """
    Render a single part (9 panels in 3x3 grid).
    
    FLOW (HYBRID + OPTIMIZED):
    1. Generate full 3x3 grid image from AI
    2. Try calling Smart Crop Microservice (OpenCV)
    3. If service fails/missing, fallback to Local Manual Crop
    4. Return panel URLs
    """
    part_start_time = time.time()
    ai_generate_ms = upload_grid_ms = smart_crop_ms = manual_crop_ms = upload_panels_ms = 0
    smart_crop_used = False
    logger.info(f"PART {part_no}: Starting render pipeline...")
    
    validate_script_shape(script)

    global_data = script.get("global", {}) if isinstance(script.get("global"), dict) else {}
    parts = script.get("parts", [])
    if not isinstance(parts, list) or len(parts) != 2:
        raise RuntimeError("Invalid script.parts")

    part = next((p for p in parts if isinstance(p, dict) and int(p.get("part_no") or 0) == int(part_no)), None)
    if not part:
        raise RuntimeError(f"part_no {part_no} not found in script")

    prev_part_summary = ""
    prev_char_guide = {}
    prev_ending_recap = ""
    prev_part_title = ""
    if int(part_no) == 2:
        prev_part = next((p for p in parts if isinstance(p, dict) and int(p.get("part_no") or 0) == 1), None)
        if prev_part:
            continuity_data = summarize_part_for_continuity(prev_part)
            prev_part_summary = continuity_data.get("summary", "")
            prev_char_guide = continuity_data.get("character_guide", {})
            prev_ending_recap = continuity_data.get("ending_recap", "")
            prev_part_title = continuity_data.get("part_title", "")

    logger.info(f"PART {part_no}: Building image prompt...")
    prev_continuity_data = {
        "summary": prev_part_summary,
        "character_guide": prev_char_guide,
        "ending_recap": prev_ending_recap,
        "part_title": prev_part_title
    } if int(part_no) == 2 else {}
    img_prompt = build_image_prompt_3x3(global_data, part, prev_continuity_data)
    
    # 1. Generate GRID Image
    logger.info(f"PART {part_no}: Generating 3x3 grid image via AI...")
    _t_ai = time.time()
    grid_img = generate_3x3_grid_image(img_prompt)
    ai_generate_ms = int((time.time() - _t_ai) * 1000)

    # Save full grid to local disk (for preview/debug)
    grid_path: Optional[Path] = None
    grid_gcs_url: Optional[str] = None
    
    if job_id:
        grid_path = _grid_png_path(job_id, int(part_no))
        try:
            grid_img.save(grid_path, "PNG")
        except Exception:
            logger.exception("Failed to save grid preview png: %s", str(grid_path))
            grid_path = None
        
        # Also upload full grid to GCS (Required for Smart Crop)
        _t_up_grid = time.time()
        grid_gcs_url = upload_grid_to_gcs(job_id, int(part_no), grid_img)
        upload_grid_ms = int((time.time() - _t_up_grid) * 1000)

    # 2. Crop Panels (Smart Service -> Local OpenCV -> Manual Fallback)
    panel_urls = []
    panels_b64 = [] 
    
    smart_crop_success = False

    # A. EXTERNAL SERVICE (Deprecated/Optional)
    if job_id and grid_gcs_url:
        try:
             # Check env to see if we really want to use external service
             svc_url = _env("SMART_CROP_SERVICE_URL", "")
             if svc_url:
                _t_smart_crop = time.time()
                panel_urls = call_smart_crop_service(grid_gcs_url, job_id, int(part_no))
                smart_crop_ms = int((time.time() - _t_smart_crop) * 1000)
                logger.info(f"External Smart Crop Success: Job {job_id} Part {part_no} -> {len(panel_urls)} panels.")
                smart_crop_success = True
                smart_crop_used = True
        except Exception as e:
            logger.warning(f"External Smart Crop Service Failed: {e}.")
    
    # B. LOCAL OPENCV SMART CROP (If A failed or not used)
    if not smart_crop_success:
        logger.info(f"Attempting Local OpenCV Smart Crop for Job {job_id}")
        try:
            crop_start = time.time()
            grid_panels = local_smart_crop_opencv(grid_img)
            
            if grid_panels and len(grid_panels) == 9:
                smart_crop_ms = int((time.time() - crop_start) * 1000)
                panels_b64 = [b64_png(p) for p in grid_panels]
                
                if job_id:
                    upload_start = time.time()
                    panel_urls = upload_panels_parallel(job_id, int(part_no), grid_panels, max_workers=9)
                    upload_panels_ms = int((time.time() - upload_start) * 1000)
                else:
                    panel_urls = [None] * 9
                
                smart_crop_success = True
                smart_crop_used = True
                logger.info("Local OpenCV Smart Crop applied.")
            else:
                logger.warning("Local OpenCV detection failed (not 9 panels). Using manual split.")
                
        except Exception as cv_err:
             logger.error(f"Local OpenCV failed: {cv_err}")

    # C. MANUAL FALLBACK (Blind 3x3 Split)
    if not smart_crop_success:
        logger.info(f"Performing Manual 3x3 Split (Fallback) for Job {job_id}")
        crop_start = time.time()
        grid_panels = split_grid_3x3(grid_img)
        manual_crop_ms = int((time.time() - crop_start) * 1000)
        panels_b64 = [b64_png(p) for p in grid_panels]  # Populate base64 for fallback
        logger.info(f"Local crop completed in {manual_crop_ms/1000:.1f}s")
        
        if job_id:
            upload_start = time.time()
            panel_urls = upload_panels_parallel(job_id, int(part_no), grid_panels, max_workers=9)  # OPTIMIZED: 9 workers
            upload_panels_ms = int((time.time() - upload_start) * 1000)
            logger.info(f"Panel upload completed in {upload_panels_ms/1000:.1f}s")
        else:
            panel_urls = [None] * len(grid_panels)
    
    # Log final timing summary
    part_elapsed = time.time() - part_start_time
    successful_panels = len([u for u in panel_urls if u])
    render_total_ms = int(part_elapsed * 1000)
    
    # ===== ADD: GRID CONSISTENCY VALIDATION =====
    # Validate grid dimensions on generated image
    dim_valid, w_dev_pct, h_dev_pct, dim_issues = validate_grid_dimensions(grid_img)
    
    # Validate panel uniformity on cropped panels
    uniform_ok, uniformity_report, panel_vars = validate_panel_uniformity(grid_panels)
    
    # Log validation results as part of render metrics
    logger.info(
        {
            "event": "grid_validation",
            "part_no": int(part_no),
            "job_id": job_id or "",
            "dimension_valid": dim_valid,
            "width_deviation_pct": w_dev_pct,
            "height_deviation_pct": h_dev_pct,
            "uniformity_ok": uniform_ok,
            "panel_min_width": uniformity_report.get("width", {}).get("min", 0),
            "panel_max_width": uniformity_report.get("width", {}).get("max", 0),
            "panel_min_height": uniformity_report.get("height", {}).get("min", 0),
            "panel_max_height": uniformity_report.get("height", {}).get("max", 0),
        }
    )
    # ===== END: GRID CONSISTENCY VALIDATION =====
    
    logger.info(
        {
            "event": "render_timings",
            "part_no": int(part_no),
            "job_id": job_id or "",
            "ai_generate_ms": ai_generate_ms,
            "upload_grid_ms": upload_grid_ms,
            "smart_crop_ms": smart_crop_ms,
            "manual_crop_ms": manual_crop_ms,
            "upload_panels_ms": upload_panels_ms,
            "render_total_ms": render_total_ms,
            "smart_crop_used": smart_crop_used,
            "successful_panels": successful_panels,
            "project_id": PROJECT_ID,
            "region": VERTEX_LOCATION,
        }
    )
    logger.info(f"PART {part_no}: COMPLETED in {part_elapsed:.1f}s ({successful_panels}/9 panels)")

    return {
        "part_no": int(part_no),
        "part": part,
        "grid": b64_png(grid_img),  # base64 for fallback/debug
        "grid_path": str(grid_path) if grid_path else None,
        "grid_gcs_url": grid_gcs_url,  # Full page GCS URL
        "panels": panels_b64,  # base64 panels (might be empty if smart crop used)
        "panel_urls": panel_urls,  # GCS URLs for each panel
        "render_time_seconds": round(part_elapsed, 1),  # ADDED: timing info
        "meta": {
            "project_id": PROJECT_ID,
            "vertex_location": VERTEX_LOCATION,
            "image_model": IMAGE_MODEL,
            "text_in_image": True,
            "target_ar": TARGET_AR,
            "target_canvas": TARGET_CANVAS,
        },
    }


# ============================================================
# READ-ALONG CLEAN TEXT (TTS)
# ============================================================
_TTS_STRIP_PATTERNS = [
    r"\bhalaman\s+\d+\b",
    r"\bpage\s+\d+\b",
    r"\bbagian\s+\d+\b",
    r"\bpart\s+\d+\b",
    r"\bpanel\s+\d+\b",
    r"\bnarasi\s*:\s*",
    r"\bnarration\s*:\s*",
    r"\bdialog\s*:\s*",
    r"\bdialogue\s*:\s*",
]


def clean_tts_text(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    for pat in _TTS_STRIP_PATTERNS:
        s = re.sub(pat, "", s, flags=re.IGNORECASE)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", "\n", s).strip()
    return s


def build_read_along_pages(script: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    18 pages aligned dengan panel.
    - 'text' = legacy/debug
    - 'tts_text' = bersih untuk dibacakan (narasi + dialog saja)
    """
    validate_script_shape(script)
    pages: List[Dict[str, Any]] = []

    global_data = script.get("global", {}) if isinstance(script.get("global"), dict) else {}
    title = (global_data.get("comic_title") or "").strip()

    parts = script.get("parts") or []
    parts_sorted = sorted([p for p in parts if isinstance(p, dict)], key=lambda x: int(x.get("part_no") or 0))

    page_no = 1
    for part in parts_sorted:
        pno = int(part.get("part_no") or 0)
        panels = part.get("panels") or []
        panels_sorted = sorted([p for p in panels if isinstance(p, dict)], key=lambda x: int(x.get("panel_no") or 0))

        for pan in panels_sorted:
            panel_no = int(pan.get("panel_no") or 0)
            panel_title = (pan.get("panel_title") or "").strip()
            narration = (pan.get("narration") or "").strip()

            dialogues = pan.get("dialogues") or []
            if not isinstance(dialogues, list):
                dialogues = [str(dialogues)]
            dlg_lines = [str(d).strip() for d in dialogues if str(d).strip()]
            dlg_join = " ".join(dlg_lines)

            # legacy/debug text (boleh ada label)
            legacy_chunks = []
            if page_no == 1 and title:
                legacy_chunks.append(f"Judul buku cerita: {title}.")
            legacy_chunks.append(f"Halaman {page_no}.")
            legacy_chunks.append(f"Bagian {pno}, panel {panel_no}.")
            if panel_title:
                legacy_chunks.append(panel_title + ".")
            if narration:
                legacy_chunks.append("Narasi: " + narration)
            if dlg_join:
                legacy_chunks.append("Dialog: " + dlg_join)
            legacy_text = " ".join(legacy_chunks).strip()

            # clean TTS text (narasi + dialog saja)
            tts_chunks = []
            if page_no == 1 and title:
                tts_chunks.append(f"{title}.")
            if narration:
                tts_chunks.append(narration)
            if dlg_lines:
                tts_chunks.append(" ".join(dlg_lines))
            tts_text = clean_tts_text(" ".join(tts_chunks).strip())

            pages.append(
                {
                    "page_no": page_no,
                    "part_no": pno,
                    "panel_no": panel_no,
                    "panel_title": panel_title,
                    "text": legacy_text,
                    "tts_text": tts_text,
                    "language_code": global_data.get("language_code", "id")
                }
            )
            page_no += 1

    return pages


# ============================================================
# JOB STORE (memory + disk persistence)
# ============================================================
JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
JOB_TTL_SECONDS = 60 * 30  # 30 minutes


def _now() -> float:
    return time.time()


def cleanup_jobs() -> None:
    """
    Clean both in-memory and persisted job files that are older than TTL.
    ✅ FIX: juga hapus file preview grid png.
    """
    # 1) clean memory
    with JOBS_LOCK:
        dead: List[str] = []
        for jid, job in list(JOBS.items()):
            created = float(job.get("created_at") or 0)
            if created and (_now() - created) > JOB_TTL_SECONDS:
                dead.append(jid)

        for jid in dead:
            job = JOBS.pop(jid, None)
            if job:
                # remove pdf
                _safe_unlink(job.get("pdf_path"))

                # ✅ remove grid previews
                _cleanup_preview_files_from_job(job)

                # remove job json
                try:
                    _job_file(jid).unlink(missing_ok=True)
                except Exception:
                    pass

    # 2) clean disk files (in case server restarted and memory empty)
    try:
        for p in EXPORT_DIR.glob("job_*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                created = float((data or {}).get("created_at") or 0)
                if created and (_now() - created) > JOB_TTL_SECONDS:
                    # remove pdf if any
                    _safe_unlink((data or {}).get("pdf_path"))

                    # ✅ remove grid previews from disk job
                    _cleanup_preview_files_from_job(data or {})

                    p.unlink(missing_ok=True)
            except Exception:
                # if corrupted, remove it to avoid poisoning
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception:
        # don't break app due to cleanup
        logger.exception("cleanup_jobs disk scan failed")


def _job_set(jid: str, patch: Dict[str, Any]) -> None:
    """
    Update job (memory) AND persist to disk. Also revives from disk if needed.
    """
    with JOBS_LOCK:
        job = JOBS.get(jid)
        if not job:
            disk_job = _load_job_from_disk(jid)
            if disk_job:
                JOBS[jid] = disk_job
                job = JOBS.get(jid)
        if not job:
            return
        job.update(patch)
        _save_job_to_disk(job)


def get_job(job_id: str) -> Optional[Dict[str, Any]]:
    cleanup_jobs()

    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job:
            return dict(job)

    disk_job = _load_job_from_disk(job_id)
    if disk_job:
        with JOBS_LOCK:
            JOBS[job_id] = disk_job
        return dict(disk_job)
    return None


def get_read(job_id: str) -> Optional[List[Dict[str, Any]]]:
    job = get_job(job_id)
    if not job:
        return None
    pages = job.get("read_pages") or []
    if not isinstance(pages, list):
        return []
    return pages


def _render_job_worker(job_id: str, script: Dict[str, Any]) -> None:
    """
    Render both parts sequentially.
    """
    try:
        _job_set(job_id, {"status": "rendering", "error": None})
        logger.info(f"JOB {job_id}: Starting sequential rendering...")
        
        start_time = time.time()
        
        # Render Part 1
        logger.info(f"JOB {job_id}: Rendering Part 1...")
        part1 = render_part_payload(script, 1, job_id=job_id)
        _job_set(job_id, {"part1": part1})
        logger.info(f"JOB {job_id}: Part 1 completed")
        
        # Render Part 2
        logger.info(f"JOB {job_id}: Rendering Part 2...")
        part2 = render_part_payload(script, 2, job_id=job_id)
        _job_set(job_id, {"part2": part2})
        logger.info(f"JOB {job_id}: Part 2 completed")
        
        # ===== ADD: CROSS-PART ALIGNMENT VALIDATION =====
        logger.info(f"JOB {job_id}: Validating cross-part alignment...")
        try:
            # Extract panels from both parts if available
            part1_panels = part1.get("panels_base64", [])
            part2_panels = part2.get("panels_base64", [])
            
            if len(part1_panels) == 9 and len(part2_panels) == 9:
                # Convert base64 to PIL images for dimension comparison
                part1_imgs = []
                part2_imgs = []
                
                for b64_str in part1_panels:
                    if b64_str:
                        try:
                            img_bytes = base64.b64decode(b64_str)
                            img = Image.open(BytesIO(img_bytes))
                            part1_imgs.append(img)
                        except Exception:
                            logger.warning("Failed to decode Part 1 panel base64")
                            part1_imgs = []
                            break
                
                for b64_str in part2_panels:
                    if b64_str:
                        try:
                            img_bytes = base64.b64decode(b64_str)
                            img = Image.open(BytesIO(img_bytes))
                            part2_imgs.append(img)
                        except Exception:
                            logger.warning("Failed to decode Part 2 panel base64")
                            part2_imgs = []
                            break
                
                # Validate alignment if we have all panels
                if len(part1_imgs) == 9 and len(part2_imgs) == 9:
                    is_aligned, mismatches = validate_cross_part_alignment(part1_imgs, part2_imgs)
                    alignment_report = {
                        "job_id": job_id,
                        "is_aligned": is_aligned,
                        "mismatch_count": len(mismatches),
                        "mismatches": mismatches
                    }
                    _job_set(job_id, {"cross_part_validation": alignment_report})
                else:
                    logger.warning(f"JOB {job_id}: Could not extract all panels for cross-part validation")
            else:
                logger.warning(f"JOB {job_id}: Part panels not available for cross-part validation (Part1: {len(part1_panels)}, Part2: {len(part2_panels)})")
        except Exception as e:
            logger.error(f"JOB {job_id}: Cross-part validation error: {e}")
        # ===== END: CROSS-PART ALIGNMENT VALIDATION =====
        
        elapsed = time.time() - start_time
        _job_set(job_id, {"status": "done"})
        logger.info(f"JOB {job_id}: Sequential render DONE in {elapsed:.1f}s")
            
    except Exception as e:
        logger.exception("JOB render failed: %s", job_id)
        _job_set(job_id, {"status": "error", "error": str(e)})


def start_render_all_job(script: Dict[str, Any], job_id: Optional[str] = None) -> str:
    """
    Create a job, precompute read-along pages, then render part1+part2 in background thread.
    Returns job_id.
    """
    cleanup_jobs()
    validate_script_shape(script)

    read_pages = build_read_along_pages(script)

    if not job_id:
        job_id = str(uuid.uuid4())
    
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "created_at": _now(),
            "status": "queued",
            "error": None,
            "part1": None,
            "part2": None,
            "pdf_path": None,
            "script": script,
            "read_pages": read_pages,
        }
        _save_job_to_disk(JOBS[job_id])

    t = threading.Thread(target=_render_job_worker, args=(job_id, script), daemon=True)
    t.start()
    return job_id


# ============================================================
# PDF EXPORT — panel-by-panel (18 pages)
# ============================================================
def write_pdf_panel_by_panel(*, pdf_path: Path, panels_b64_ordered: List[str]) -> None:
    """
    Generate PDF from list of panels.
    Input `panels_b64_ordered` can be:
    - Base64 strings (Legacy)
    - HTTP URLs (New Microservice flow)
    """
    if not panels_b64_ordered:
        raise RuntimeError("No panels provided for PDF export")

    c = None

    for item in panels_b64_ordered:
        img_bytes = None
        
        # Check if URL
        if item.startswith("http://") or item.startswith("https://"):
            try:
                # Download image
                resp = requests.get(item, timeout=30)
                if resp.status_code == 200:
                    img_bytes = resp.content
                else:
                    logger.warning(f"PDF Gen: Failed to download panel {item}: {resp.status_code}")
                    continue
            except Exception as e:
                 logger.warning(f"PDF Gen: Error downloading panel {item}: {e}")
                 continue
        else:
            # Assume Base64
            try:
                img_bytes = base64.b64decode(item)
            except Exception:
               pass
            
        if not img_bytes:
            continue

        try:
            img = Image.open(BytesIO(img_bytes)).convert("RGB")
            w, h = img.size

            if c is None:
                c = canvas.Canvas(str(pdf_path), pagesize=(w, h))
            else:
                c.setPageSize((w, h))

            c.drawImage(
                ImageReader(img),
                0,
                0,
                width=w,
                height=h,
                preserveAspectRatio=True,
                mask="auto",
            )
            c.showPage()
        except Exception as e:
            logger.warning(f"PDF Gen: Failed to process image bytes: {e}")

    if c:
        c.save()


def ensure_job_pdf(job_id: str) -> Path:
    cleanup_jobs()
    job = get_job(job_id)
    if not job:
        raise RuntimeError("job_id not found (expired or invalid)")

    if job.get("status") != "done":
        raise RuntimeError(f"job status is '{job.get('status')}', not done")

    part1 = job.get("part1") or {}
    part2 = job.get("part2") or {}
    panels1 = part1.get("panels") or []
    panels2 = part2.get("panels") or []

    if len(panels1) != 9 or len(panels2) != 9:
        raise RuntimeError("Incomplete panels: expected 9 panels per part")

    existing = job.get("pdf_path")
    if existing:
        p = Path(existing)
        if p.exists():
            return p

    ordered_panels: List[str] = []
    ordered_panels.extend(panels1)
    ordered_panels.extend(panels2)

    pdf_path = EXPORT_DIR / f"nanobanana_comic_panels_{job_id}.pdf"
    write_pdf_panel_by_panel(pdf_path=pdf_path, panels_b64_ordered=ordered_panels)

    _job_set(job_id, {"pdf_path": str(pdf_path)})
    return pdf_path
