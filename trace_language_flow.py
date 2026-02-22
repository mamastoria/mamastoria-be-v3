#!/usr/bin/env python3
"""
Trace language parameter through video generation pipeline
"""
import json
import logging

# Setup logging to see detailed trace
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def trace_language_flow():
    """
    Simulate the flow of language parameter from comic creation to TTS
    """
    
    print("\n" + "="*70)
    print("TRACING LANGUAGE PARAMETER FLOW")
    print("="*70)
    
    # Step 1: User creates comic with language='en'
    print("\n[STEP 1] User creates comic via /comics/story-idea")
    print("-" * 70)
    request_payload = {
        "story_idea": "Test story",
        "page_count": 5,
        "genre_ids": [1],
        "style_id": 1,
        "language": "en"  # User selects English
    }
    print(f"Request payload: {json.dumps(request_payload, indent=2)}")
    
    # Step 2: API creates Comic in DB
    print("\n[STEP 2] API creates Comic record in database")
    print("-" * 70)
    comic = {
        "id": 999,
        "user_id": 1,
        "story_idea": request_payload["story_idea"],
        "page_count": request_payload["page_count"],
        "language": request_payload["language"],  # Should be 'en'
        "draft_job_status": "PENDING"
    }
    print(f"Comic created:")
    print(f"  - ID: {comic['id']}")
    print(f"  - Language field in DB: '{comic['language']}'")
    print(f"  - Status: {comic['draft_job_status']}")
    
    # Step 3: Generate script (AI part)
    print("\n[STEP 3] Job processor generates script")
    print("-" * 70)
    print("Comic ID 999 → Fetch from DB → Get language='en'")
    print("Status update: PENDING → SCRIPT_READY")
    
    # Step 4: When generate_comic is clicked
    print("\n[STEP 4] User clicks 'Generate Comic'")
    print("-" * 70)
    print("API endpoint: POST /comics/999/generate")
    print("Action: Call generate_comic_video_endpoint(comic_id=999)")
    
    # Step 5: Queue video generation
    print("\n[STEP 5] Queue video generation via queue_video_generation()")
    print("-" * 70)
    print("Code path: app/services/comic_service.py line ~1388")
    print("""
    language = comic.language if hasattr(comic, 'language') else 'id'
    queue_video_generation(
        comic_id=999,
        comic=comic,
        user_id=1,
        language=language  # <-- Should be 'en'
    )
    """)
    print("Expected: language='en' is passed to queue_video_generation()")
    
    # Step 6: Create task payload
    print("\n[STEP 6] Create Google Cloud Task payload")
    print("-" * 70)
    task_payload = {
        "comic_id": 999,
        "user_id": 1,
        "language": "en",  # <-- Should be in payload
        "generation_mode": "full",
        "timestamp": "2026-02-07T10:00:00Z"
    }
    print(f"Task payload: {json.dumps(task_payload, indent=2)}")
    print("Expected: language='en' is in task payload")
    
    # Step 7: Video worker receives task
    print("\n[STEP 7] Video worker receives and processes task")
    print("-" * 70)
    print("Code: video_worker/main.py line ~")
    print(f"Task data received: {json.dumps(task_payload, indent=2)}")
    print("Extract language from task: language = task_data.get('language', 'id')")
    
    # Step 8: Generate TTS audio
    print("\n[STEP 8] Generate TTS audio with language")
    print("-" * 70)
    print("Code: video_generator.py")
    print("""
    def generate_tts_audio(text, language='id'):
        if language == 'en':
            language_code = 'en-US'
            voice_name = 'en-US-Neural2-C'
        else:  # Default to Indonesian
            language_code = 'id-ID'
            voice_name = 'id-ID-Wavenet-A'
        
        # Call Google Cloud TTS API with voice_name
    """)
    print(f"Expected: voice_name='en-US-Neural2-C' for English")
    
    # Diagnosis
    print("\n" + "="*70)
    print("POTENTIAL ISSUES TO CHECK")
    print("="*70)
    
    issues = [
        {
            "num": 1,
            "issue": "Frontend not sending language parameter",
            "check": "Check browser Network tab → POST /comics/story-idea → Language field in request",
            "fix": "Ensure frontend sends language when user selects it"
        },
        {
            "num": 2,
            "issue": "Language not fetched from DB when generating video",
            "check": "Check generate_comic_video_endpoint - does it fetch comic.language?",
            "fix": "Ensure comic is refreshed and language field is retrieved"
        },
        {
            "num": 3,
            "issue": "Language not passed to queue_video_generation()",
            "check": "Check app/services/comic_service.py line 1388",
            "fix": "Add logging to confirm language parameter is passed"
        },
        {
            "num": 4,
            "issue": "Language not included in task payload",
            "check": "Check app/services/video_queue.py - does payload include language?",
            "fix": "Add language to task payload dict"
        },
        {
            "num": 5,
            "issue": "Video worker not reading language from task",
            "check": "Check video_worker/main.py - does it extract language from task?",
            "fix": "Add: language = task_data.get('language', 'id')"
        },
        {
            "num": 6,
            "issue": "Language not passed to generate_tts_audio()",
            "check": "Check video_worker/main.py - is language passed to TTS function?",
            "fix": "Add language parameter to generate_tts_audio() call"
        },
        {
            "num": 7,
            "issue": "TTS function ignoring language parameter",
            "check": "Check video_generator.py generate_tts_audio() - does it use language param?",
            "fix": "Add language logic: if language=='en': use English voice"
        }
    ]
    
    for issue in issues:
        print(f"\n[{issue['num']}] {issue['issue']}")
        print(f"    Check: {issue['check']}")
        print(f"    Fix: {issue['fix']}")
    
    print("\n" + "="*70)
    print("MOST LIKELY CULPRITS")
    print("="*70)
    print("""
    1. Frontend not sending language → User selects English but frontend sends default 'id'
    2. Language not in task payload → Worker always defaults to 'id'
    3. Language param not passed to TTS → Even if in task, TTS uses default 'id'
    """)
    
    print("\n✅ Trace complete - Use logging to identify exact failure point\n")

if __name__ == "__main__":
    trace_language_flow()
