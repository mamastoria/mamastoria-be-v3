#!/usr/bin/env python3
"""
Test TTS language selection end-to-end
"""
import sys
import os
from pathlib import Path

# Add root to path
ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR))

import video_generator

def test_tts_language():
    """Test TTS audio generation with different languages"""
    
    work_dir = "/tmp/tts_test"
    os.makedirs(work_dir, exist_ok=True)
    
    test_cases = [
        ("en", "Hello, this is a test in English"),
        ("id", "Halo, ini adalah test dalam bahasa Indonesia"),
    ]
    
    for lang, text in test_cases:
        output_path = os.path.join(work_dir, f"test_tts_{lang}.mp3")
        
        print(f"\n{'='*60}")
        print(f"Testing TTS with language: {lang}")
        print(f"Text: {text}")
        print(f"Output: {output_path}")
        print('='*60)
        
        duration = video_generator.generate_tts_audio(text, output_path, language=lang)
        
        if duration:
            print(f"✅ SUCCESS: Generated audio ({duration:.1f}s)")
            print(f"   File size: {os.path.getsize(output_path)} bytes")
            
            # Check file exists
            if os.path.exists(output_path):
                print(f"   ✅ File exists at {output_path}")
            else:
                print(f"   ❌ File NOT found!")
        else:
            print(f"❌ FAILED: Could not generate TTS audio")
    
    print(f"\n{'='*60}")
    print("Test complete!")
    print(f"{'='*60}\n")

if __name__ == "__main__":
    test_tts_language()
