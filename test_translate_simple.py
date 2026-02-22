"""
Simple Translation Test - Test Google Translate API directly
No database connection needed
"""

import logging

logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def test_translation():
    print("=" * 80)
    print("GOOGLE TRANSLATE API TEST")
    print("=" * 80)
    
    # Sample Indonesian text from the subtitle
    sample_texts = [
        "Di bawah langit subuh yang biru gelap, Pak Saleh memulai langkahnya dengan doa.",
        "Setiap mangkuk adalah wujud dedikasi selama puluhan tahun.",
        "Pak Saleh: Bismillah, semoga berkah untuk yang makan hari ini.",
    ]
    
    print(f"\n[TEST] Testing translation of {len(sample_texts)} Indonesian texts to English...")
    print(f"\nOriginal texts (Indonesian):")
    for i, text in enumerate(sample_texts):
        print(f"  [{i+1}] {text}")
    
    # Test with translate_batch
    print(f"\n[TRANSLATE] Calling Google Translate API...")
    try:
        from app.utils.translator import translate_batch
        
        translated = translate_batch(
            sample_texts,
            target_lang='en',
            source_lang='id',
            strict=True
        )
        
        print(f"[SUCCESS] Translation successful!")
        print(f"   Received {len(translated)} translations")
        
        print(f"\n[RESULTS] Translation Results:")
        for i, (orig, trans) in enumerate(zip(sample_texts, translated)):
            print(f"\n  [{i+1}] Original (ID): {orig}")
            print(f"      Translated (EN): {trans}")
            
            if orig == trans:
                print(f"      [WARNING] Text unchanged!")
            else:
                print(f"      [OK] Translation worked!")
        
        # Test language detection
        print(f"\n[DETECT] Testing language detection...")
        try:
            from langdetect import detect
            
            for i, text in enumerate(sample_texts[:2]):
                detected = detect(text)
                print(f"  [{i+1}] Detected: {detected} - {text[:50]}...")
            
            for i, text in enumerate(translated[:2]):
                detected = detect(text)
                print(f"  [{i+1}] Detected: {detected} - {text[:50]}...")
                
        except Exception as e:
            print(f"  [ERROR] Language detection failed: {e}")
        
    except Exception as e:
        print(f"[ERROR] Translation failed: {e}")
        import traceback
        traceback.print_exc()
    
    print(f"\n" + "=" * 80)
    print("TEST COMPLETE")
    print("=" * 80)

if __name__ == "__main__":
    test_translation()
