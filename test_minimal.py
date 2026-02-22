import sys
sys.path.insert(0, '.')

# Test 1: Import translator
print("[1] Importing translator...")
try:
    from app.utils.translator import translate_batch
    print("[OK] Translator imported")
except Exception as e:
    print(f"[ERROR] Failed to import: {e}")
    sys.exit(1)

# Test 2: Simple translation
print("\n[2] Testing translation...")
texts = ["Halo dunia", "Selamat pagi"]
print(f"Original: {texts}")

try:
    result = translate_batch(texts, 'en', 'id', strict=False)
    print(f"Translated: {result}")
    
    if result[0] == texts[0]:
        print("[WARNING] Translation did not change text!")
    else:
        print("[OK] Translation worked!")
        
except Exception as e:
    print(f"[ERROR] Translation failed: {e}")
    import traceback
    traceback.print_exc()

print("\n[DONE]")
