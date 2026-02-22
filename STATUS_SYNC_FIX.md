# Status Job Sync Fix - Android ↔ Cloud

**Problem**: Status job di Android tidak selalu sync dengan status di Cloud. Kadang Android menunjukkan status "PENDING" sementara di Cloud sudah "COMPLETED".

**Root Cause**: 
1. SQLAlchemy session caching - entity dalam session tidak di-refresh
2. Response HTTP tidak memiliki Cache-Control headers - browser/client bisa cache response lama
3. API endpoints tidak force fetch dari database terbaru

**Solution**: Added database refresh dan Cache-Control headers di endpoints yang critical untuk status updates

---

## Changes Made

### 1. **Import Response** (Line 6)
```python
from fastapi import APIRouter, Depends, HTTPException, status, Query, UploadFile, File, BackgroundTasks, Response
```

**Impact**: Memungkinkan kita untuk modify HTTP response headers

---

### 2. **Endpoint: `/comics/show/{comic_id}`** (get_comic_detail)

**Before**:
```python
async def get_comic_detail(comic_id: int, db: Session = Depends(get_db), ...):
    comic = db.query(Comic).options(joinedload(Comic.user), joinedload(Comic.panels)).first()
    # Returns stale data from session
```

**After**:
```python
async def get_comic_detail(comic_id: int, response: Response, db: Session = Depends(get_db), ...):
    comic = db.query(Comic).options(...).first()
    
    # CRITICAL: Force refresh dari database
    db.refresh(comic)
    if comic.panels:
        for panel in comic.panels:
            db.refresh(panel)
    
    # Disable caching di client
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
```

**Impact**: 
- ✅ Always get fresh data from database
- ✅ Browser tidak akan cache response lama
- ✅ Android akan selalu fetch status terbaru

---

### 3. **Endpoint: `/comics/{id}/draft/status`** (get_draft_status) 

**CRITICAL ENDPOINT** - Digunakan Android untuk polling status job

**Before**:
```python
async def get_draft_status(id: int, current_user: User = Depends(...), db: Session = Depends(...)):
    comic = db.query(Comic).options(joinedload(Comic.panels)).first()
    # Return data possibly dari cache
    return { ... }
```

**After**:
```python
async def get_draft_status(id: int, response: Response, current_user: User = Depends(...), db: Session = Depends(...)):
    comic = db.query(Comic).options(joinedload(Comic.panels)).first()
    
    # CRITICAL: Refresh all data
    db.refresh(comic)
    if comic.panels:
        for panel in comic.panels:
            db.refresh(panel)
    
    # Build response
    result = { ... }
    
    # NO CACHE - Force fresh data every time
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    
    return result
```

**Impact**: 
- ✅ Status selalu terbaru dari database
- ✅ Android akan melihat update real-time
- ✅ No stale status cached

---

### 4. **Endpoint: `/comics/{id}/panels`** (get_comic_panels)

**Before**:
```python
async def get_comic_panels(id: int, db: Session = Depends(...), ...):
    comic = db.query(Comic).filter(Comic.id == id).first()
    # Possibly stale data
```

**After**:
```python
async def get_comic_panels(id: int, response: Response, db: Session = Depends(...), ...):
    comic = db.query(Comic).filter(Comic.id == id).first()
    
    # Refresh to get latest images
    db.refresh(comic)
    
    # Build response...
    
    # Disable caching
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
```

**Impact**: 
- ✅ Latest panel images always returned
- ✅ No caching of image URLs

---

## How It Works

### Before Fix
```
Android requests status
    ↓
API returns stale data (from session cache)
    ↓
Android shows old status (e.g., "PENDING")
    ↓
Meanwhile in Cloud: Status already "COMPLETED" (updated by worker)
    ↓
❌ STATUS MISMATCH
```

### After Fix
```
Android requests status
    ↓
API queries database fresh (db.refresh)
    ↓
API returns latest status from Cloud database
    ↓
HTTP headers tell client: NO CACHE, always fetch fresh
    ↓
Android shows correct status (e.g., "COMPLETED")
    ✅ STATUS SYNCED
```

---

## Technical Details

### Cache-Control Headers
```
Cache-Control: no-store, no-cache, must-revalidate, max-age=0
```
- `no-store` - Don't store response
- `no-cache` - Always revalidate with server
- `must-revalidate` - Must check with origin server
- `max-age=0` - Response expired immediately

### DB Refresh
```python
db.refresh(comic)  # Force fetch from database
```
- Bypasses SQLAlchemy session cache
- Gets absolute latest data from PostgreSQL
- Applied to comic AND panels

---

## Testing

### Test Android Status Sync

1. **Create English Comic**
   - App shows: "PENDING"
   - Check `/comics/{id}/draft/status` in browser
   - Should show real-time status updates

2. **Monitor status progression**
   - PENDING → GENERATING_SCRIPT → SCRIPT_READY → PROCESSING → COMPLETED
   - Each status should be visible in Android within 1-2 seconds

3. **Verify no cache**
   - Open same URL twice in quick succession
   - Should show same latest status
   - Not showing old cached data

### Check Response Headers
```bash
curl -i http://api/comics/123/draft/status

# Should show:
Cache-Control: no-store, no-cache, must-revalidate, max-age=0
Pragma: no-cache
Expires: 0
```

---

## Status Values

| Status | Meaning | Duration |
|--------|---------|----------|
| PENDING | Waiting to start | Few seconds |
| GENERATING_SCRIPT | AI generating script | 30-60 seconds |
| SCRIPT_READY | Ready for approval | User action |
| PROCESSING | Rendering images + video | 2-5 minutes |
| RENDERING | Rendering in progress | 1-3 minutes |
| COMPLETED | Done ✅ | Stable |
| FAILED | Error occurred | Need retry |

---

## Files Modified

- `app/api/comics.py` - Added refresh logic and cache headers to 3 endpoints

---

## Deployment

No database changes required. Just deploy the updated backend code.

### Steps
1. Deploy updated backend to Cloud Run
2. Test Android app status updates
3. Monitor logs for any errors
4. Verify status sync in real-time

---

## Monitoring

### Check Logs for Refresh Operations
```
Search for: "db.refresh"
Should be called every time status endpoint is hit
```

### Performance Impact
- Minimal - refresh is fast operation
- DB query is cached by PostgreSQL anyway
- Network latency is main factor

---

## Future Improvements

1. **WebSocket Support**: Real-time status push instead of polling
2. **Server-Sent Events**: Stream status updates to Android
3. **Query Optimization**: Index on `user_id + draft_job_status`
4. **Caching Strategy**: Cache with short TTL + invalidation events

---

## Troubleshooting

### Android still shows old status
- Check browser cache (hard refresh: Ctrl+Shift+R)
- Verify response headers have no-cache
- Check app is making network request (not using app-level cache)

### Status not updating
- Check Cloud database has latest status
- Verify worker is updating database correctly
- Check API logs for refresh operations

### Performance issue
- Monitor database query time
- Consider adding indexes
- Profile db.refresh impact
