import sys
sys.path.insert(0, '.')

from google.cloud import translate_v2 as translate

print("Testing Google Translate API directly...")
print("=" * 60)

client = translate.Client()

# Test 1: Without source language
text = "Halo dunia, selamat pagi"
print(f"\n[Test 1] Translate WITHOUT source_lang")
print(f"Text: {text}")

result1 = client.translate(text, target_language='en')
print(f"Result: {result1}")
print(f"Translated: {result1.get('translatedText')}")
print(f"Detected source: {result1.get('detectedSourceLanguage')}")

# Test 2: With source language
print(f"\n[Test 2] Translate WITH source_lang='id'")
result2 = client.translate(text, target_language='en', source_language='id')
print(f"Result: {result2}")
print(f"Translated: {result2.get('translatedText')}")

# Test 3: Batch translation
texts = [
    "Di bawah langit subuh yang biru gelap",
    "Pak Saleh memulai langkahnya dengan doa"
]
print(f"\n[Test 3] Batch translate")
results = client.translate(texts, target_language='en', source_language='id')
print(f"Results count: {len(results)}")
for i, r in enumerate(results):
    print(f"  [{i}] {r.get('translatedText')}")

print("\n" + "=" * 60)
print("Test complete")
