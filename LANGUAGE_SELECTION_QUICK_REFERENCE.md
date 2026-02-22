# Language Selection Bug Fix - Quick Reference

## What Was Fixed

**Problem**: Users could not set comics to English - they always came out in Indonesian.

**Solution**: Added explicit language selection that is enforced throughout the generation pipeline.

---

## Files Modified

### 1. Database & Migrations
- `alembic/versions/20260207200000_add_language_to_comics.py` - **NEW**
  - Adds `language` column to `comics` table
  - Default: `'id'` (Indonesian)

### 2. Models
- `app/models/comic.py`
  - Added: `language = Column(String, default='id', nullable=False)`

### 3. Schemas
- `app/schemas/comic.py`
  - Updated: `CreateStoryIdea` with `language` field
  - Values: `'en'` (English) or `'id'` (Indonesian)

### 4. Services
- `app/services/comic_service.py`
  - Updated: `create_comic_from_story_idea()` to accept and store `language`

### 5. API
- `app/api/comics.py`
  - Updated: `/comics/story-idea` endpoint to pass `language` to service

### 6. Core Generation
- `core.py` - **MAJOR UPDATES**
  - Updated: `make_two_part_script()` - now accepts `language` parameter
  - Updated: `_build_single_part_prompt()` - now accepts `language` parameter
  - Changed: Prompts now **enforce** language instead of **detecting** it
  - Added: Multiple language lock reminders in prompts

### 7. Job Processing
- `app/services/job_processor.py`
  - Updated: `process_script_jobs()` - passes `comic.language` to `make_two_part_script()`

---

## How It Works

```
1. User creates comic with language="en"
   ↓
2. Comic saved in DB with language='en'
   ↓
3. Job processor reads comic.language='en'
   ↓
4. Calls core.make_two_part_script(..., language='en')
   ↓
5. LLM receives ENFORCED instruction: "Output MUST be 100% English"
   ↓
6. Generated script is 100% English ✅
```

---

## Testing

### API Request (English)
```bash
POST /comics/story-idea
{
  "story_idea": "A brave knight's adventure",
  "page_count": 18,
  "genre_ids": [1, 2],
  "style_id": 5,
  "language": "en"
}
```

### API Request (Indonesian)
```bash
POST /comics/story-idea
{
  "story_idea": "Petualangan seorang ksatria yang berani",
  "page_count": 18,
  "genre_ids": [1, 2],
  "style_id": 5,
  "language": "id"
}
```

### API Request (Default = Indonesian)
```bash
POST /comics/story-idea
{
  "story_idea": "A story",
  "page_count": 18,
  "genre_ids": [1],
  "style_id": 5
  /* language not provided → defaults to 'id' */
}
```

---

## Deployment Steps

1. **Backup database**
   ```bash
   pg_dump nanobanana_db > backup_$(date +%Y%m%d).sql
   ```

2. **Run migration**
   ```bash
   cd /path/to/BE-MamaStoriaComics_v3
   alembic upgrade head
   ```

3. **Verify migration**
   ```sql
   SELECT * FROM comics LIMIT 1 \d+
   /* Confirm 'language' column exists */
   ```

4. **Deploy updated code** to Cloud Run
   ```bash
   gcloud run deploy nanobanana-backend-us --source .
   ```

5. **Test new functionality**
   - Create English comic via API
   - Verify output is 100% English
   - Create Indonesian comic via API
   - Verify output is 100% Indonesian

---

## Verification Queries

```sql
-- Check column exists
SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS 
WHERE TABLE_NAME='comics' AND COLUMN_NAME='language';

-- Check default value
SELECT * FROM comics LIMIT 1;

-- Group by language
SELECT language, COUNT(*) as count FROM comics GROUP BY language;

-- Find English comics
SELECT id, title, language FROM comics WHERE language='en';
```

---

## Logs to Watch

### Successful Language Enforcement
```
[job-worker-1] Language: en
[job-worker-1] Calling core.make_two_part_script()...
[job-worker-1] TEXT: build 2-part script via gemini-2.5-pro (style=cartoon, nuances=[...], language=en)
[job-worker-1] TEXT: Generating Part 1 in parallel thread (language=en)...
[job-worker-1] TEXT: Part 1 | Detected Language: en | Panels: 9
```

### Error to Avoid
```
[job-worker-1] Language: None  ❌ Should not be None
```

---

## Backwards Compatibility

✅ **Fully backwards compatible**
- Existing comics: Have `language='id'` (default)
- Existing code: Works without changes
- Old API calls: Still work (language defaults to `'id'`)
- No data migration needed

---

## Future Work

- [ ] Add language UI selector in frontend
- [ ] Support more languages (Malay, Tagalog, Thai)
- [ ] Store user's preferred language in User profile
- [ ] Add language filter to marketplace search
- [ ] Track language metadata in analytics

---

## Troubleshooting

### Issue: Migration fails
```
Solution: Check if column already exists
SELECT * FROM INFORMATION_SCHEMA.COLUMNS 
WHERE TABLE_NAME='comics' AND COLUMN_NAME='language';
```

### Issue: Comics still in wrong language
```
Solution: 
1. Verify comic.language is stored correctly:
   SELECT id, language FROM comics WHERE id=<comic_id>;
   
2. Check job processor logs for language parameter:
   grep "Language:" /var/log/...
   
3. Verify prompts contain language enforcement:
   grep "LANGUAGE INSTRUCTION" core.py
```

### Issue: API rejects language parameter
```
Solution: Ensure API is redeployed and uses updated schema:
   grep "language" app/schemas/comic.py
```

---

## Support

Contact: Backend team
Version: v3.0 (Language Selection System)
Date: 2026-02-07
