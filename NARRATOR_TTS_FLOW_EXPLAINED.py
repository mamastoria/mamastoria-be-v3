"""
NARRATOR TTS LANGUAGE FLOW - COMPLETE EXPLANATION
========================================================

Bagaimana proses narrator dalam menghasilkan video dengan narasi dalam bahasa yang benar (English/Indonesian).

"""

FLOW_DIAGRAM = """
┌─────────────────────────────────────────────────────────────────────────────┐
│                    USER CREATES COMIC WITH LANGUAGE                         │
├─────────────────────────────────────────────────────────────────────────────┤

STEP 1: USER INTERFACE - Create Comic
────────────────────────────────────────
┌──────────────────────────────┐
│ Frontend Mobile App / Web    │
│                              │
│ User Input:                  │
│  - Story idea                │
│  - Page count                │
│  - Genre                     │
│  - Style                     │
│  ✓ Language: [EN / ID]      │  ← CRITICAL: User MUST select language here
│                              │
└──────────────────────────────┘
         │
         │ POST /comics/story-idea
         │ Content-Type: application/json
         │ {
         │   "story_idea": "...",
         │   "language": "en",     ← EN or ID
         │   "genre_ids": [1, 2],
         │   "style_id": 1,
         │   "page_count": 5
         │ }
         ▼
┌──────────────────────────────┐
│   API Layer                  │
│   app/api/comics.py          │
│   create_story_and_attributes│
│                              │
│   Validation:                │
│   - language IN ['en', 'id'] │  ← Schema REQUIRES language
│   - min_length, etc          │
│                              │
└──────────────────────────────┘
         │
         │ ✓ Language validated
         ▼
STEP 2: SAVE TO DATABASE
────────────────────────────────────────
┌──────────────────────────────┐
│ Database: PostgreSQL         │
│ Table: comics                │
│                              │
│ Record Created:              │
│ {                            │
│   id: 123                    │
│   user_id: 1                 │
│   story_idea: "..."          │
│   language: "en"             │  ← STORED in DB
│   draft_job_status: PENDING  │
│   created_at: now            │
│ }                            │
│                              │
└──────────────────────────────┘
         │
         │ Comic created with language='en'
         │ Log: "🌐 Comic narrator language: EN (will auto-apply to TTS narrator voice)"
         ▼

┌─────────────────────────────────────────────────────────────────────────────┐
│                   USER CLICKS "GENERATE COMIC" (RENDER PANELS)              │
├─────────────────────────────────────────────────────────────────────────────┤

STEP 3: RENDER PANELS (AI generates images + narration text)
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ Job Processor / Worker       │
│ worker/main.py               │
│                              │
│ Action:                      │
│ 1. Fetch comic #123          │
│ 2. Generate images for each  │
│    panel (via Vertex AI)     │
│ 3. Generate narration text   │
│    for each panel (AI)       │
│ 4. Store in ComicPanel table │
│                              │
│ Status: PENDING → PROCESSING │
│ ↓                            │
│ Status: RENDERING → READY    │
│                              │
└──────────────────────────────┘

Result: Comic panels dengan:
- panel.image_url (image file di GCS)
- panel.narration (text narasi dalam language user)
- panel.page_number, panel.panel_number


┌─────────────────────────────────────────────────────────────────────────────┐
│              USER CLICKS "GENERATE VIDEO WITH NARRATION"                    │
├─────────────────────────────────────────────────────────────────────────────┤

STEP 4: USER REQUESTS VIDEO GENERATION
────────────────────────────────────────
┌──────────────────────────────┐
│ Frontend                     │
│                              │
│ User clicks: Generate Video  │
│ POST /comics/123/generate    │
│                              │
└──────────────────────────────┘
         │
         ▼
STEP 5: API FETCHES COMIC + LANGUAGE
────────────────────────────────────────
┌──────────────────────────────┐
│ API: generate_comic_video()  │
│ app/api/comics.py            │
│                              │
│ 1. Fetch comic #123 from DB  │
│ 2. Extract: comic.language   │
│    Result: "en"              │  ← KEY: Language from DB
│ 3. Fetch panels with images  │
│ 4. Build panel_data array    │
│                              │
│ panel_data = [               │
│   {                          │
│     image_url: "...",        │
│     narration: "Once upon...",
│     dialogue: [...],         │
│     description: "..."       │
│   },                         │
│   ...                        │
│ ]                            │
│                              │
└──────────────────────────────┘
         │
         │ ✓ Language extracted: "en"
         │ Log: "🎬 Queuing video generation for comic 123 with narrator language: EN"
         ▼

STEP 6: QUEUE TO CLOUD TASKS (Video Worker)
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ Google Cloud Tasks           │
│ (Task Queue System)          │
│                              │
│ Create Task:                 │
│ {                            │
│   comic_id: 123,             │
│   user_id: 1,                │
│   language: "en",            │  ← PASS language in payload
│   panels: [...],             │
│   callback_url: "..."        │
│ }                            │
│                              │
│ Target URL:                  │
│ https://video-worker.../     │
│ generate                     │
│                              │
└──────────────────────────────┘
         │
         │ ✓ Task queued with language="en"
         │ Log: "✓ Video generation queued to Cloud Tasks"
         ▼

STEP 7: VIDEO WORKER RECEIVES TASK
────────────────────────────────────────
┌──────────────────────────────┐
│ Video Worker Service         │
│ (Cloud Run: video-worker)    │
│                              │
│ Endpoint: POST /generate     │
│                              │
│ Receives:                    │
│ {                            │
│   comic_id: 123,             │
│   language: "en",            │  ← Extract language
│   panels: [...]              │
│ }                            │
│                              │
│ Action:                      │
│ language = request.language  │  ← "en"
│                              │
└──────────────────────────────┘
         │
         │ ✓ Language received: "en"
         │ Log: "📍 Language received: en"
         ▼

STEP 8: CALL VIDEO GENERATOR WITH LANGUAGE
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ video_generator.py           │
│ generate_video_for_comic()   │
│                              │
│ Call:                        │
│ generate_video_for_comic(    │
│   comic_id=123,              │
│   panels=panels,             │
│   language="en"              │  ← PASS language
│ )                            │
│                              │
└──────────────────────────────┘
         │
         │ Iterate through each panel
         ▼

STEP 9: GENERATE TTS AUDIO FOR EACH PANEL
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ video_generator.py           │
│ generate_tts_audio()         │
│                              │
│ For each panel:              │
│ narration_text = "Once..."   │
│                              │
│ Call:                        │
│ generate_tts_audio(          │
│   text="Once...",            │
│   language="en"              │  ← Language parameter
│ )                            │
│                              │
│ Inside function:             │
│ ┌────────────────────────────┐
│ │ if language == 'en':       │
│ │   voice_name =             │
│ │   "en-US-Neural2-C"        │  ← English voice
│ │   language_code = "en-US"  │
│ │                            │
│ │ else:  # 'id'              │
│ │   voice_name =             │
│ │   "id-ID-Wavenet-A"        │  ← Indonesian voice
│ │   language_code = "id-ID"  │
│ └────────────────────────────┘
│                              │
└──────────────────────────────┘
         │
         │ language == 'en' → Use ENGLISH voice
         │ Log: "✓ TTS Language: ENGLISH | Voice: en-US-Neural2-C (Professional & Clear)"
         ▼

STEP 10: CALL GOOGLE CLOUD TEXT-TO-SPEECH API
────────────────────────────────────────────────────────────
┌──────────────────────────────────────┐
│ Google Cloud Text-to-Speech API      │
│ https://texttospeech.googleapis.com/  │
│                                       │
│ Request:                              │
│ {                                     │
│   input: {                            │
│     text: "Once upon a time..."       │
│   },                                  │
│   voice: {                            │
│     language_code: "en-US",           │
│     name: "en-US-Neural2-C",          │  ← ENGLISH voice
│     ssmlGender: "MALE"                │
│   },                                  │
│   audioConfig: {                      │
│     audioEncoding: "MP3",             │
│     pitch: 0.0,                       │
│     speakingRate: 1.0                 │
│   }                                   │
│ }                                     │
│                                       │
│ Response:                             │
│ {                                     │
│   audioContent: <MP3 bytes>           │  ← Audio dalam ENGLISH
│ }                                     │
│                                       │
└──────────────────────────────────────┘
         │
         │ ✓ Audio generated in English narrator voice
         ▼

STEP 11: UPLOAD AUDIO TO GOOGLE CLOUD STORAGE
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ Google Cloud Storage (GCS)   │
│ Bucket: nanobanana-storage   │
│                              │
│ Upload:                      │
│ gs://nanobanana-storage/     │
│   videos/narration_          │
│   123_panel_1.mp3            │
│                              │
│ Audio in: ENGLISH            │
│ Narrator: en-US-Neural2-C    │
│                              │
└──────────────────────────────┘
         │
         │ ✓ Audio uploaded and public URL generated
         ▼

STEP 12: ASSEMBLE VIDEO WITH KEN BURNS + NARRATION
────────────────────────────────────────────────────────────
┌──────────────────────────────────┐
│ FFmpeg Processing                │
│ (via video_generator.py)         │
│                                  │
│ For each panel:                  │
│ 1. Load panel image              │
│ 2. Apply Ken Burns effect        │
│    (zoom/pan animation)          │
│ 3. Apply fade transitions        │
│ 4. Overlay narration audio       │
│    (in ENGLISH voice)            │
│ 5. Encode to MP4                 │
│                                  │
│ Output: Video file (9:16)        │
│ With: English narration ✓        │
│                                  │
└──────────────────────────────────┘
         │
         ▼

STEP 13: UPLOAD VIDEO TO GCS & UPDATE DATABASE
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ Database Update              │
│ Table: comics                │
│                              │
│ Update comic #123:           │
│ {                            │
│   preview_video_url:         │
│   "gs://nanobanana.../       │
│    videos/123_video.mp4",    │
│   draft_job_status:          │
│   "COMPLETED",               │
│   updated_at: now            │
│ }                            │
│                              │
│ Status: PROCESSING →         │
│         COMPLETED            │
│                              │
└──────────────────────────────┘
         │
         ▼

STEP 14: ANDROID APP FETCHES VIDEO & PLAYS
────────────────────────────────────────────────────────────
┌──────────────────────────────┐
│ Android App                  │
│ (User's Device)              │
│                              │
│ Polls: /comics/123/status    │
│ Every 2-3 seconds            │
│                              │
│ Receives:                    │
│ {                            │
│   preview_video_url:         │
│   "gs://..../video.mp4",     │
│   status: "COMPLETED"        │
│ }                            │
│                              │
│ Action:                      │
│ 1. Download video from URL   │
│ 2. Play in video player      │
│ 3. Narrator speaks in        │
│    ENGLISH voice ✓           │
│                              │
└──────────────────────────────┘

"""

print(FLOW_DIAGRAM)

CRITICAL_POINTS = """

╔═══════════════════════════════════════════════════════════════════════════╗
║                      CRITICAL POINTS FOR SUCCESS                          ║
╚═══════════════════════════════════════════════════════════════════════════╝

1. USER SELECTION IS KEY
   ✓ Language MUST be selected when creating comic (required field)
   ✓ If user doesn't select: Request will be REJECTED (400 Bad Request)
   
   Before Fix: language had default='id' → Always Indonesian even if user wanted English
   After Fix:  language is REQUIRED → Must explicitly select EN or ID

2. DATABASE STORAGE
   ✓ Language saved in comics.language field
   ✓ All subsequent operations fetch this field
   ✓ If old comics don't have language: defaults to 'id' (acceptable)

3. CHAIN OF CUSTODY
   ✓ Comic creator selects language
   ✓ Language stored in DB
   ✓ API fetches language when generating video
   ✓ Language passed to queue payload
   ✓ Video worker extracts language from payload
   ✓ TTS function receives language parameter
   ✓ Google Cloud TTS API uses language to select voice
   ✓ Audio generated in correct language
   ✓ Video includes correct narration
   
   If ANY step misses language → Indonesian (default fallback)

4. VALIDATION & FALLBACKS
   ✓ Schema validates language IN ['en', 'id']
   ✓ API validates and sanitizes language
   ✓ Video queue validates language
   ✓ TTS function validates language
   ✓ Default fallback is 'id' if invalid

5. LOGGING FOR DEBUGGING
   ✓ Comic creation: "🌐 Comic narrator language: EN (will auto-apply to TTS narrator voice)"
   ✓ Video queue: "🎬 Queuing video generation for comic 123 with narrator language: EN"
   ✓ Video queue payload: "📍 Queuing video for comic 123 with language='en'"
   ✓ Video worker: "📍 Language received: en"
   ✓ TTS: "✓ TTS Language: ENGLISH | Voice: en-US-Neural2-C (Professional & Clear)"
   ✓ API response: "narrator_language": "ENGLISH"

"""

print(CRITICAL_POINTS)

VOICES_MAPPING = """

╔═══════════════════════════════════════════════════════════════════════════╗
║                     VOICE MAPPING REFERENCE                              ║
╚═══════════════════════════════════════════════════════════════════════════╝

ENGLISH (language='en'):
   language_code: "en-US"
   voice_name: "en-US-Neural2-C"
   Gender: MALE
   Style: Professional & Clear
   Use Case: Corporate, educational, storytelling
   
INDONESIAN (language='id'):
   language_code: "id-ID"
   voice_name: "id-ID-Wavenet-A"
   Gender: FEMALE
   Style: Soft & Storytelling
   Use Case: Narrative, gentle, traditional storytelling

"""

print(VOICES_MAPPING)

TROUBLESHOOTING = """

╔═══════════════════════════════════════════════════════════════════════════╗
║                    TROUBLESHOOTING NARRATOR LANGUAGE                      ║
╚═══════════════════════════════════════════════════════════════════════════╝

PROBLEM: Video still has Indonesian narrator even though user selected English

ROOT CAUSES & CHECKS:

1. ✓ FRONTEND NOT SENDING LANGUAGE
   Check: Browser Developer Tools → Network tab
   Look for: POST /comics/story-idea request
   Expected: "language": "en" in request body
   Fix: Update frontend to capture and send language selection

2. ✓ DATABASE NOT STORING LANGUAGE
   Check: SELECT language FROM comics WHERE id = 123;
   Expected: "en" or "id"
   Expected NOT: NULL
   Fix: Ensure migration was applied and new comics set language

3. ✓ LANGUAGE NOT IN VIDEO QUEUE PAYLOAD
   Check: Cloud Tasks queue payload logs
   Look for: "language": "en" in task
   Fix: Verify generate_comic_video endpoint extracts comic.language

4. ✓ VIDEO WORKER NOT READING LANGUAGE
   Check: Video worker logs
   Look for: "📍 Language received: en"
   Fix: Verify video worker reads language from request.language

5. ✓ TTS NOT USING LANGUAGE PARAMETER
   Check: Video generator logs
   Look for: "✓ TTS Language: ENGLISH"
   Fix: Verify language parameter is passed to generate_tts_audio()

6. ✓ OLD COMICS DEFAULT TO INDONESIAN
   Expected behavior: Comics created before language feature = 'id' default
   Fix: User must regenerate video OR manually update language in DB

"""

print(TROUBLESHOOTING)

SUMMARY = """

╔═══════════════════════════════════════════════════════════════════════════╗
║                          SUMMARY                                         ║
╚═══════════════════════════════════════════════════════════════════════════╝

HOW NARRATOR LANGUAGE WORKS:

1. User selects language (EN/ID) when creating comic
   ↓
2. Language stored in database
   ↓
3. When user generates video:
   - API fetches language from database
   - Language passed to video queue
   - Video worker receives language
   - TTS selects voice based on language
   ↓
4. Audio generated in correct language
   ↓
5. Video includes narration in user's selected language

KEY: Language flows automatically through entire pipeline once user selects it.
No manual selection needed - it's AUTOMATIC from that point forward.

VOICE SELECTION:
- "en" → en-US-Neural2-C (English male narrator)
- "id" → id-ID-Wavenet-A (Indonesian female narrator)

"""

print(SUMMARY)
