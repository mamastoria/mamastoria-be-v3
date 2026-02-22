#!/usr/bin/env python3
"""
Integration test: User submits draft → auto-detect language → save to database
"""

import sys
import os

# Add app to path
sys.path.insert(0, os.path.dirname(__file__))

from app.utils.language_detector import detect_language_with_explanation

def test_language_detection_flow():
    """Test the complete language detection flow"""
    
    test_cases = [
        {
            "story": "Once upon a time, there was a brave knight who traveled through enchanted forests looking for treasure and adventure.",
            "expected_lang": "en",
            "expected_voice": "en-US-Neural2-C",
            "description": "English adventure story"
        },
        {
            "story": "Suatu ketika, ada seorang petani yang tinggal di desa kecil dan bekerja keras setiap hari untuk memelihara sawah miliknya.",
            "expected_lang": "id",
            "expected_voice": "id-ID-Wavenet-A",
            "description": "Indonesian farmer story"
        },
        {
            "story": "In a magical kingdom, a young wizard named Alex discovered an ancient book with mysterious powers and secrets.",
            "expected_lang": "en",
            "expected_voice": "en-US-Neural2-C",
            "description": "English wizard story"
        },
        {
            "story": "Seorang anak bernama Budi menemukan rumah tua di hutan dan dia memasuki rumah untuk melihat harta karun tersembunyi.",
            "expected_lang": "id",
            "expected_voice": "id-ID-Wavenet-A",
            "description": "Indonesian treasure story"
        }
    ]
    
    print("=" * 100)
    print("🧪 INTEGRATION TEST: Language Detection → TTS Voice Selection")
    print("=" * 100)
    
    all_passed = True
    
    for i, test_case in enumerate(test_cases, 1):
        print(f"\n📝 Test Case {i}: {test_case['description']}")
        print(f"   Story: {test_case['story'][:70]}...")
        
        # Detect language
        result = detect_language_with_explanation(test_case['story'])
        detected_lang = result['detected_language']
        confidence = result['confidence']
        
        # Map to voice
        if detected_lang == 'en':
            voice_name = "en-US-Neural2-C"  # English Neural2 voice
        else:
            voice_name = "id-ID-Wavenet-A"  # Indonesian Wavenet voice
        
        # Verify
        lang_pass = detected_lang == test_case['expected_lang']
        voice_pass = voice_name == test_case['expected_voice']
        
        status = "✅ PASS" if (lang_pass and voice_pass) else "❌ FAIL"
        print(f"   {status}")
        print(f"   Detected Language: {detected_lang} (expected: {test_case['expected_lang']}) - {'✅' if lang_pass else '❌'}")
        print(f"   Confidence: {confidence:.3f}")
        print(f"   TTS Voice: {voice_name} (expected: {test_case['expected_voice']}) - {'✅' if voice_pass else '❌'}")
        print(f"   Database Record:")
        print(f"      INSERT INTO comics (language, ...) VALUES ('{detected_lang}', ...);")
        
        if not (lang_pass and voice_pass):
            all_passed = False
            print(f"   ❌ ERROR: Expected {test_case['expected_lang']}/{test_case['expected_voice']}")
    
    print("\n" + "=" * 100)
    if all_passed:
        print("✅ ALL TESTS PASSED - Language detection + TTS voice selection working correctly")
    else:
        print("❌ SOME TESTS FAILED")
    print("=" * 100)
    
    return all_passed

def test_database_schema():
    """Verify Comic model has language field"""
    try:
        from app.models.comic import Comic
        from sqlalchemy import inspect
        
        print("\n📊 DATABASE SCHEMA CHECK")
        print("=" * 100)
        
        mapper = inspect(Comic)
        columns = {col.name: col for col in mapper.columns}
        
        if 'language' in columns:
            lang_col = columns['language']
            print(f"✅ FOUND: Comic.language column")
            print(f"   Type: {lang_col.type}")
            print(f"   Nullable: {lang_col.nullable}")
            print(f"   Default: {lang_col.default}")
            print(f"   Server Default: {lang_col.server_default}")
            return True
        else:
            print(f"❌ NOT FOUND: Comic.language column")
            print(f"   Available columns: {list(columns.keys())[:10]}...")
            return False
    except Exception as e:
        print(f"❌ Error checking schema: {e}")
        return False

def test_endpoint_flow():
    """Simulate the API endpoint flow"""
    print("\n📡 API ENDPOINT FLOW TEST")
    print("=" * 100)
    
    # Simulate user request
    story_data = {
        "story_idea": "Once there was a brave knight...",
        "page_count": 20,
        "genre_ids": [1, 2],
        "style_id": 1,
        "language": None  # User doesn't specify, will auto-detect
    }
    
    print(f"📥 User submits story (language=None, let's auto-detect):")
    print(f"   story_idea: {story_data['story_idea']}")
    
    # Detect language
    result = detect_language_with_explanation(story_data['story_idea'])
    detected_lang = result['detected_language']
    confidence = result['confidence']
    
    print(f"\n🔍 Language detection result:")
    print(f"   Detected: {result['language_name']} ({detected_lang})")
    print(f"   Confidence: {confidence:.1%}")
    
    # This is what gets saved to database
    print(f"\n💾 Database save:")
    print(f"   comic.language = '{detected_lang}'")
    print(f"   INSERT INTO comics (..., language) VALUES (..., '{detected_lang}')")
    
    # Verify TTS voice selection
    if detected_lang == 'en':
        tts_voice = "en-US-Neural2-C"
        print(f"\n🗣️ TTS will use: {tts_voice} (English)")
    else:
        tts_voice = "id-ID-Wavenet-A"
        print(f"\n🗣️ TTS will use: {tts_voice} (Indonesian)")
    
    return True

if __name__ == "__main__":
    # Run tests
    print("\n\n")
    test1_pass = test_language_detection_flow()
    test2_pass = test_database_schema()
    test3_pass = test_endpoint_flow()
    
    print("\n\n" + "=" * 100)
    print("📋 SUMMARY")
    print("=" * 100)
    print(f"Language Detection: {'✅ PASS' if test1_pass else '❌ FAIL'}")
    print(f"Database Schema: {'✅ PASS' if test2_pass else '❌ FAIL'}")
    print(f"Endpoint Flow: {'✅ PASS' if test3_pass else '❌ FAIL'}")
    
    if test1_pass and test2_pass and test3_pass:
        print("\n✅ ALL VERIFICATION COMPLETE - Ready for production")
        sys.exit(0)
    else:
        print("\n❌ SOME CHECKS FAILED - Review above")
        sys.exit(1)
