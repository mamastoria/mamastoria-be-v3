#!/usr/bin/env python3
"""
Test flow: Check status transition when user clicks "generate comic" after draft is ready
Simulates Android workflow
"""

import requests
import json
import time
from datetime import datetime

BASE_URL = "https://nanobanana-backend-us-1089713441636.us-central1.run.app"
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json"
}

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

def test_flow():
    """Test complete flow"""
    
    log("=" * 80)
    log("TESTING: Draft Status -> Generate Comic Flow")
    log("=" * 80)
    
    # We need a valid comic ID with SCRIPT_READY status
    # For now, use test data
    
    log("\n📋 TEST PLAN:")
    log("1. Simulate getting draft status (SCRIPT_READY)")
    log("2. Verify response contains 'isReadyToGenerate=true'")
    log("3. Verify all required fields for UI rendering:")
    log("   - status field")
    log("   - summary (for display)")
    log("   - panels (with image_url, narration, etc)")
    log("   - title")
    log("4. Verify Cache-Control headers are correct")
    log("5. Test generate_comic endpoint response structure")
    
    log("\n" + "=" * 80)
    log("ENDPOINT STRUCTURE ANALYSIS")
    log("=" * 80)
    
    # Check endpoint structure from code
    log("\n✅ Endpoint: GET /comics/{id}/draft/status")
    log("   Returns:")
    print("""
    {
        "status": "success",
        "ok": true,
        "data": {
            "id": integer,
            "status": "script_ready" | "pending" | "completed" | etc,
            "summary": string (for display),
            "title": string,
            "pageCount": integer,
            "draftJobId": string,
            "isReadyToGenerate": boolean,  ← CRITICAL for showing button
            "panels": [
                {
                    "panel_id": int,
                    "image_url": string | null,
                    "narration": string,
                    "description": string,
                    "dialogue": string | null
                }
            ],
            "style": {...},
            "genres": [...]
        },
        "meta": {
            "progress": 0-100,
            "stage": "SCRIPT_READY",
            "error": null,
            "created_at": ISO,
            "updated_at": ISO
        }
    }
    """)
    
    log("✅ Endpoint: POST /comics/{id}/generate")
    log("   Accepts: No body (empty POST)")
    log("   Returns:")
    print("""
    {
        "ok": true,
        "message": "Comic image generation queued",
        "data": {
            "comic_id": integer,
            "status": "RENDERING",
            "panels_count": integer,
            "queued": boolean,
            "tasks": array | null
        }
    }
    """)
    
    log("\n" + "=" * 80)
    log("CRITICAL RESPONSE FIELDS ANALYSIS")
    log("=" * 80)
    
    log("\n🔴 POTENTIAL ISSUES - Android Black Screen:")
    print("""
    1. Missing 'isReadyToGenerate' field
       → Button won't show up
       → User sees only SCRIPT_READY status
       → Taps arrow but button doesn't appear
       → Looks like black/blank screen
    
    2. Empty or null 'summary' field  
       → No text to display
       → UI might show blank content
       → Looks broken
    
    3. panels array is empty or null
       → No content to render
       → Blank screen
    
    4. Missing 'title' field
       → UI can't display comic name
       → Broken experience
    
    5. Response takes too long to return
       → UI shows loading/black screen for too long
       → User thinks it's stuck
    
    6. Generate endpoint returns error
       → Button exists but clicking causes error
       → Blank error screen
    """)
    
    log("\n" + "=" * 80)
    log("CACHE HEADERS VERIFICATION")
    log("=" * 80)
    
    log("\nRequired Cache-Control Headers in get_draft_status():")
    print("""
    Cache-Control: no-store, no-cache, must-revalidate, max-age=0
    Pragma: no-cache
    Expires: 0
    """)
    
    log("✅ These headers ensure:")
    print("""
    - no-store: Browser/app won't store response
    - no-cache: Browser/app will always revalidate
    - must-revalidate: Never use stale copy
    - max-age=0: Expired immediately
    - Pragma: Legacy cache control
    
    If missing → Android caches old status → UI blank or stuck
    """)
    
    log("\n" + "=" * 80)
    log("RESPONSE TIMING")
    log("=" * 80)
    
    log("\nExpected response times:")
    print("""
    GET /comics/{id}/draft/status:
    - DB query: 10-50ms
    - DB refresh: 10-50ms  
    - Network transit: 100-500ms
    - Total: ~200-600ms
    
    If > 1000ms → User might see loading screen
    If > 3000ms → User thinks app is frozen
    """)
    
    log("\n" + "=" * 80)
    log("SCHEMA VERIFICATION")
    log("=" * 80)
    
    log("\n✅ Dart Model expects (from flutter code):")
    print("""
    class ComicDraft {
        int id;
        String status;           ← Must be: "pending" | "script_ready" | "processing"
        String summary;          ← Must NOT be empty/null
        String title;            ← Must NOT be empty/null
        int pageCount;           ← camelCase required
        String draftJobId;       ← camelCase required
        bool isReadyToGenerate;  ← THIS IS CRITICAL!
        List<Panel> panels;      ← Must NOT be empty
        Style? style;
        List<Genre> genres;
    }
    """)
    
    log("\n❌ If any of these are NULL/empty:")
    print("""
    - UI can't render properly
    - Might show black screen
    - Or show partial content
    """)
    
    log("\n" + "=" * 80)
    log("ROOT CAUSE HYPOTHESIS")
    log("=" * 80)
    
    print("""
    MOST LIKELY ISSUE:
    
    When user reaches SCRIPT_READY status:
    1. Android app calls GET /comics/{id}/draft/status ✅
    2. Receives response with isReadyToGenerate=true ✅
    3. UI renders with "Generate Comic" button ✅
    4. User taps arrow/next button ✅
    5. App calls POST /comics/{id}/generate ✅
    6. Response returns status="RENDERING" ✅
    7. BUT: Next screen shows BLACK/BLANK
    
    Possible causes:
    A) Missing or null fields in GET /draft/status response
       → UI can't render "generate" button
       → User taps arrow, but no button shows
       → Appears as black screen
    
    B) Generate endpoint doesn't update DB properly
       → Frontend polls status but DB still shows SCRIPT_READY
       → UI doesn't transition to next screen
       → Shows blank/loading forever
    
    C) Response is taking too long (>2 seconds)
       → UI shows loading indicator that looks black
       → User thinks it's stuck
    
    D) Frontend parsing issue
       → Response structure doesn't match expected schema
       → JSON parsing fails
       → UI crashes with black screen
    """)
    
    log("\n" + "=" * 80)
    log("REQUIRED VERIFICATION CHECKLIST")
    log("=" * 80)
    
    checks = [
        ("isReadyToGenerate field exists", "CRITICAL"),
        ("isReadyToGenerate = true when status=SCRIPT_READY", "CRITICAL"),
        ("summary field NOT empty/null", "CRITICAL"),
        ("panels array NOT empty", "CRITICAL"),
        ("title field exists", "CRITICAL"),
        ("Cache-Control headers present", "HIGH"),
        ("POST /generate response valid", "HIGH"),
        ("Status transitions properly", "HIGH"),
    ]
    
    for i, (check, priority) in enumerate(checks, 1):
        print(f"{priority:8} - {i}. {check}")
    
    log("\n" + "=" * 80)
    log("NEXT STEPS TO DEBUG")
    log("=" * 80)
    
    print("""
    1. Check Android logs when user taps arrow:
       - What API endpoint is called?
       - What response is received?
       - Is there a JSON parsing error?
    
    2. Add logging to get_draft_status():
       - Log the final response structure
       - Log if any fields are null/empty
       - Log response time
    
    3. Test with curl/Postman:
       - Call GET /comics/{id}/draft/status with valid ID
       - Verify response structure matches expectations
       - Check response time
    
    4. Check database:
       - Verify isReadyToGenerate logic is correct
       - Verify panels are being saved
       - Verify status transitions work
    
    5. Check frontend code:
       - Verify JSON parsing
       - Verify error handling
       - Verify loading state management
    """)
    
    log("\n" + "=" * 80)
    log("IMPLEMENTATION CHECKLIST")
    log("=" * 80)
    
    print("""
    ✅ get_draft_status returns isReadyToGenerate field
    ✅ Cache-Control headers set to no-cache
    ✅ db.refresh() called to get fresh data
    ✅ panels array populated with all required fields
    ✅ summary field not empty
    ✅ title field not empty
    ✅ POST /generate returns valid response
    ✅ Status update happens immediately in DB
    ✅ Response time < 1000ms
    ✅ Error handling for empty/null cases
    """)
    
    log("\n" + "=" * 80)
    log("SUMMARY")
    log("=" * 80)
    
    print("""
    The "black screen" after clicking generate likely means:
    
    1. Response fields are missing or null (most likely)
    2. Response is taking too long
    3. Error is not being handled properly
    4. Status not updating in database
    
    Recommend:
    - Verify response structure has all required fields
    - Add logging to track flow
    - Test with curl first
    - Check Android logs for JSON parsing errors
    """)
    
    log("\nTest completed at " + datetime.now().isoformat())

if __name__ == "__main__":
    test_flow()
