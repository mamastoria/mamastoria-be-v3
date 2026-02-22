# Language Field Deployment Guide - SAFE EXECUTION

## Status
- ✅ Comic model updated with `language` field
- ✅ Migration file created with safe defaults
- ✅ Safe initialization script created
- ⏳ Ready for deployment

---

## Problem We're Solving

Previous attempts to add `language` field to `comics` table failed because:

**Root Cause**: Adding `NOT NULL` column to existing table without values
```sql
-- This FAILS on existing table:
ALTER TABLE comics ADD COLUMN language VARCHAR(10) NOT NULL;
-- Error: column cannot contain null values
```

**Solution**: Used `server_default='id'` so existing rows automatically get default value

---

## Deployment Checklist

### Pre-Deployment (Local Dev)

```bash
# 1. Verify model has language field
cd c:\Mamastoria\ 1.4\BE-MamaStoriaComics_v3\BE-MamaStoriaComics_v3
grep -n "language" app/models/comic.py
# Expected: language = Column(String(10), default='id', ...)

# 2. Verify migration is correct
grep -A 2 "def upgrade" alembic/versions/20260207200000_add_language_to_comics.py
# Expected: server_default='id' present

# 3. Test locally (if you have local DB)
python scripts/safe_language_migration.py
# Expected: ✅ Migration completed successfully!
```

---

## Cloud Run Deployment Steps

### Option A: Using Alembic (Recommended)

```bash
# 1. Deploy code first
cd /path/to/BE-MamaStoriaComics_v3
gcloud run deploy mamastoria-backend --source . --region us-central1

# 2. After deployment, run migration
# SSH into container or use Cloud Shell:
gcloud run exec mamastoria-backend --region us-central1 --command="/bin/bash"

# Inside container:
cd /app
python -m alembic upgrade head

# Verify:
SELECT * FROM comics LIMIT 1 \gset
# Should see 'language' column
```

### Option B: Using Safe Script (If Alembic fails)

```bash
# Inside Cloud Run container:
cd /app
python scripts/safe_language_migration.py

# Output should show:
# ✅ Migration completed successfully!
# Language distribution:
#    - id: 500 comics
```

### Option C: Direct SQL (Emergency - if scripts fail)

```bash
# Connect to Cloud SQL
gcloud sql connect nanobananacomic-482111:asia-southeast2:cloudsql-nanobanana-us

# Run these commands:
ALTER TABLE comics ADD COLUMN language VARCHAR(10) DEFAULT 'id' NOT NULL;

-- Verify
SELECT COUNT(*) as total, COUNT(language) as with_lang FROM comics;
-- Should show: total=with_lang (all have values)

-- Check distribution
SELECT language, COUNT(*) FROM comics GROUP BY language;
```

---

## What Happens During Deployment

```
[1] PostgreSQL receives: ADD COLUMN language ... server_default='id'
    ↓
[2] For every existing row without a value:
    → PostgreSQL automatically sets language='id'
    ↓
[3] New rows will always have language field
    → Either from API parameter or default 'id'
    ↓
[4] Result: ZERO NULL values, all comics have language='id' or 'en'
```

---

## Verification Queries

Run these after migration to confirm success:

```sql
-- 1. Column exists and has correct type
SELECT column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_name='comics' AND column_name='language';
-- Expected: language | character varying | NO | 'id'::character varying

-- 2. No NULL values exist
SELECT COUNT(*) as null_count FROM comics WHERE language IS NULL;
-- Expected: 0

-- 3. Distribution by language
SELECT language, COUNT(*) as count
FROM comics
GROUP BY language
ORDER BY count DESC;
-- Expected: id: XXX comics (all existing comics default to 'id')

-- 4. Sample data
SELECT id, language, title, created_at
FROM comics
ORDER BY created_at DESC
LIMIT 5;
-- Expected: All rows show language='id' or 'en'
```

---

## Type of Issues & Solutions

### Issue 1: "Column already exists"
```
Error: column "language" of relation "comics" already exists
Solution: This is OK! Means migration already partially ran.
Command: SELECT COUNT(*) FROM comics; -- Verify no NULL values
```

### Issue 2: "Cannot add NOT NULL column"
```
Error: column "language" contains null values
Solution: This SHOULDN'T happen with our script (server_default handles it)
If it does: UPDATE comics SET language='id' WHERE language IS NULL;
```

### Issue 3: Migration times out
```
Error: Operation timed out
Reason: Large table + setting defaults takes time on older hardware
Solution: Just retry, it's idempotent (won't duplicate column)
```

### Issue 4: Application won't start
```
Error: hasattr(comic_record, 'language') returns False
Solution: Ensure model has language field (already done)
Check: grep language app/models/comic.py
```

---

## Rollback Plan

If something goes wrong:

```bash
# Option 1: Alembic rollback
python -m alembic downgrade -1
# Removes language column from table

# Option 2: Manual SQL rollback
ALTER TABLE comics DROP COLUMN language;

# Option 3: Code rollback
# Revert deployment to previous revision
gcloud run deploy mamastoria-backend --image gcr.io/.../backend:previous-tag
```

---

## Post-Deployment Testing

After migration succeeds, test these:

```bash
# 1. Test English comic creation
curl -X POST http://localhost:8000/api/v1/comics/story-idea \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "story_idea": "Test English comic",
    "page_count": 8,
    "genre_ids": [1],
    "style_id": 1,
    "language": "en"
  }'
# Expected: comic.language = "en"

# 2. Test Indonesian comic creation  
# Same as above but language="id"
# Expected: comic.language = "id"

# 3. Test video generation
# For English comic, narrator should be en-US-Neural2-C (clear voice)
# For Indonesian comic, narrator should be id-ID-Wavenet-A (soft voice)

# 4. Check database directly
SELECT id, language, title FROM comics ORDER BY created_at DESC LIMIT 3;
```

---

## Timeline

```
Step 1: Code deployment        → 5-10 minutes
Step 2: Run migration          → 2-5 minutes (depends on table size)
Step 3: Verification queries   → 1 minute
Step 4: Test features          → 5-10 minutes
Total: 13-26 minutes
```

---

## Support

If issues occur:

1. **Check logs**: `gcloud logging read "resource.type=cloud_run_revision"`
2. **Check schema**: `\d comics` in psql (confirms language column)
3. **Check data**: Run verification queries above
4. **Ask Copilot**: "Why did language migration fail?" with error message

---

## Files Modified

- ✅ `app/models/comic.py` - Added language field
- ✅ `alembic/versions/20260207200000_add_language_to_comics.py` - Safe migration
- ✅ `scripts/safe_language_migration.py` - Safe initialization script

Ready to deploy! 🚀
