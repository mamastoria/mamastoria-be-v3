# Language Selection Bug Fix - Complete Documentation

## Problem Statement

**Issue**: When users selected English as their preferred language during comic creation, the generated comic would still be in Indonesian.

**User Reported**: "I selected English but why is the comic output in Indonesian?"

**Root Cause**: The system was attempting to **auto-detect** language from the story input instead of **respecting the user's explicit language selection**. There was:
- ❌ No language field in Comic model
- ❌ No language parameter in API request schema  
- ❌ No way to store user's language preference
- ❌ Prompts tried to detect language from story content (unreliable)

---

## Solution Overview

Implemented a complete language selection system with **4-layer approach**:

1. **Database Layer**: Added `language` column to `comics` table
2. **API Layer**: Added `language` parameter to comic creation endpoint
3. **Model Layer**: Modified Comic ORM model to store language
4. **Generation Layer**: Updated AI prompts to **enforce** user's language choice

### Architecture

```
User API Request
    ↓
+-- language: "en" (explicit choice)
│
Comic Model (stored)
    ↓
+-- language: "en" (persistent)
│
Job Processor
    ↓
+-- Reads comic.language: "en"
│
Script Generation (core.py)
    ↓
+-- Pass language to make_two_part_script()
│
Prompts (LLM)
    ↓
+-- MANDATORY: All output in English (LOCKED)
│
Comic Output
    ↓
+-- ✅ 100% English (respects user choice)
```

---

## Implementation Details

### 1. Database Migration

**File**: `alembic/versions/20260207200000_add_language_to_comics.py`

```python
def upgrade():
    op.add_column('comics', sa.Column('language', sa.String(length=10), 
                  nullable=False, server_default='id'))
```

**Details**:
- Column: `language` (VARCHAR 10)
- Values: `'en'` (English) or `'id'` (Indonesian)
- Default: `'id'` (Indonesian - backwards compatible)
- Required: NOT NULL

**Run Migration**:
```bash
alembic upgrade head
```

---

### 2. Model Updates

**File**: `app/models/comic.py`

```python
class Comic(Base):
    ...
    # Stage 2: Style Data
    style = Column(String, nullable=True)
    mood = Column(String, nullable=True)
    page_count = Column(Integer, nullable=True)
    language = Column(String, default='id', nullable=False)  # NEW
    
    # Stage 3: Character & Background Selection
    ...
```

---

### 3. API Schema Updates

**File**: `app/schemas/comic.py`

```python
class CreateStoryIdea(BaseModel):
    """Schema for creating comic story idea (Step 1)"""
    story_idea: str = Field(..., min_length=10)
    page_count: int = Field(..., ge=1, le=25)
    genre_ids: List[int] = Field(..., min_items=1)
    style_id: int = Field(...)
    language: str = Field('id', description="'en' (English) or 'id' (Indonesian)", 
                          pattern="^(en|id)$")  # NEW
```

**Valid Values**:
- `'en'` - English
- `'id'` - Indonesian (default)

---

### 4. Comic Service Updates

**File**: `app/services/comic_service.py`

```python
@staticmethod
def create_comic_from_story_idea(
    db: Session,
    user: User,
    story_idea: str,
    page_count: int,
    genre_ids: List[int],
    style_id: int,
    language: str = 'id'  # NEW
) -> Comic:
    """Create new comic with language preference stored"""
    ...
    comic = Comic(
        ...
        language=language,  # Store user's language choice
        ...
    )
```

---

### 5. API Endpoint Updates

**File**: `app/api/comics.py`

```python
@router.post("/comics/story-idea", response_model=dict)
async def create_story_and_attributes(
    story_data: CreateStoryIdea,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    comic = ComicService.create_comic_from_story_idea(
        db=db,
        user=current_user,
        story_idea=story_data.story_idea,
        page_count=story_data.page_count,
        genre_ids=story_data.genre_ids,
        style_id=story_data.style_id,
        language=story_data.language  # Pass user's choice
    )
```

**Request Example**:
```json
{
  "story_idea": "A boy discovers magic",
  "page_count": 18,
  "genre_ids": [1, 2],
  "style_id": 5,
  "language": "en"
}
```

---

### 6. Core Script Generation Updates

**File**: `core.py`

#### Function: `make_two_part_script()`

```python
def make_two_part_script(
    user_story: str, 
    style_id: Optional[str], 
    nuances: Optional[List[str]] = None,
    language: str = 'id'  # NEW
) -> Dict[str, Any]:
    """
    Generate two-part comic script with ENFORCED language
    """
    # Validate language
    language = language.lower() if language else 'id'
    if language not in ('en', 'id'):
        language = 'id'
    
    lang_name = 'ENGLISH' if language == 'en' else 'INDONESIAN'
    lang_marker = 'Inggris' if language == 'en' else 'Indonesia'
    
    prompt = f"""
LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is FIXED to: {lang_name}
- ALL narration, dialogues, and text descriptions MUST be in {lang_name}
- Do NOT auto-detect or change language
- Do NOT use mixed languages
- The user has explicitly requested {lang_name} output

...
"""
```

#### Function: `_build_single_part_prompt()`

```python
def _build_single_part_prompt(
    user_story: str, 
    part_no: int, 
    style_id: str, 
    chosen_nuances: List[str], 
    nuance_summary: str,
    language: str = 'id'  # NEW
) -> str:
    """Build prompt with ENFORCED language (not detected)"""
    
    # Validate & normalize
    language = language.lower() if language else 'id'
    if language not in ('en', 'id'):
        language = 'id'
    
    lang_name = 'ENGLISH' if language == 'en' else 'INDONESIAN'
    
    prompt = f"""
LANGUAGE INSTRUCTION (MANDATORY - ENFORCED):
Output language is FIXED to: {lang_name}
- ALL narration, dialogues MUST be in {lang_name}
- Do NOT attempt language detection
- User explicitly chose {lang_name}

CRITICAL REMINDER:
- Output LANGUAGE is LOCKED to {lang_name}
- Do NOT attempt language detection
- Do NOT mix languages
"""
```

**Key Changes**:
- ✅ Language is **enforced** in prompt, not detected
- ✅ Prompt explicitly forbids language detection
- ✅ Multiple reminders that language is LOCKED
- ✅ Detailed instructions for maintaining consistency

---

### 7. Job Processor Updates

**File**: `app/services/job_processor.py`

```python
def process_script_jobs(db: Session) -> Dict[str, Any]:
    ...
    # Generate script
    logger.info(f"[{worker_id}] Language: {comic.language}")
    
    script = core.make_two_part_script(
        comic.story_idea or "A short comic story",
        mapped_style_id,
        mapped_genres,
        language=comic.language or 'id'  # Pass stored language
    )
```

---

## Testing

### Manual Test Cases

#### Test 1: English Comic Creation

```bash
curl -X POST http://localhost:8000/api/v1/comics/story-idea \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{
    "story_idea": "An adventure in London",
    "page_count": 18,
    "genre_ids": [1],
    "style_id": 1,
    "language": "en"
  }'
```

**Expected**:
- ✅ Comic saved with `language='en'`
- ✅ Script generated entirely in English
- ✅ All panels in English
- ✅ Narration in English
- ✅ Dialogues in English

#### Test 2: Indonesian Comic Creation

```bash
curl -X POST http://localhost:8000/api/v1/comics/story-idea \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{
    "story_idea": "Petualangan di Jakarta",
    "page_count": 18,
    "genre_ids": [1],
    "style_id": 1,
    "language": "id"
  }'
```

**Expected**:
- ✅ Comic saved with `language='id'`
- ✅ Script generated entirely in Indonesian
- ✅ All panels in Indonesian

#### Test 3: Default Language

```bash
curl -X POST http://localhost:8000/api/v1/comics/story-idea \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <token>" \
  -d '{
    "story_idea": "Some story",
    "page_count": 18,
    "genre_ids": [1],
    "style_id": 1
  }'
```

**Expected**:
- ✅ Comic saved with `language='id'` (default)
- ✅ Script generated in Indonesian

### Validation Queries

```sql
-- Check language column exists
SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS 
WHERE TABLE_NAME='comics' AND COLUMN_NAME='language';

-- Check existing comics (should all have 'id' default)
SELECT id, language, title FROM comics LIMIT 10;

-- Check specific language distribution
SELECT language, COUNT(*) FROM comics GROUP BY language;
```

---

## Benefits

### ✅ User Preferences Respected
- Users now have full control over comic language
- Selection is stored and enforced throughout generation

### ✅ Reliability
- No more language guessing from story content
- Explicit, not implicit language handling
- Language cannot be accidentally changed

### ✅ Backwards Compatible
- Default is Indonesian (`'id'`)
- Existing comics work without changes
- API accepts language parameter (optional)

### ✅ Maintainability
- Clear language flow from API → Storage → Generation
- Single source of truth (Comic.language)
- Easy to extend to more languages (e.g., 'ms', 'tl', 'th')

---

## Deployment Checklist

- [ ] Run migration: `alembic upgrade head`
- [ ] Deploy updated backend code
- [ ] Test English comic creation
- [ ] Test Indonesian comic creation
- [ ] Verify database column exists
- [ ] Check logs for language parameter in job processor
- [ ] Verify generated comics have correct language output

---

## Rollback Plan

If issues occur:

```bash
# Rollback migration
alembic downgrade -1

# Or manual SQL (if needed):
ALTER TABLE comics DROP COLUMN language;
```

---

## Future Enhancements

1. **Frontend**: Add language selector UI (radio buttons: English / Indonesian)
2. **More Languages**: Add support for Malay, Tagalog, Thai, etc.
3. **User Preferences**: Store user's default language in User profile
4. **Language Metadata**: Track language in comic metadata API response
5. **Search**: Filter comics by language in marketplace

---

## API Documentation Update

### POST /comics/story-idea

**Request Body**:
```json
{
  "story_idea": "string (required, min 10 chars)",
  "page_count": "integer (required, 1-25)",
  "genre_ids": "array of integers (required)",
  "style_id": "integer (required)",
  "language": "string (optional, 'en' or 'id', default 'id')"
}
```

**Response**:
```json
{
  "status": "success",
  "ok": true,
  "data": {
    "id": 123,
    "language": "en",
    "title": "Generated Title",
    "draft_job_status": "PENDING",
    ...
  }
}
```

---

## Contact & Support

For issues or questions:
- Check database migration status
- Verify Comic model language field exists
- Check job processor logs for language parameter
- Ensure prompts contain language enforcement text
