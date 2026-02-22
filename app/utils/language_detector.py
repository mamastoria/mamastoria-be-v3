"""
Language detection utility using langdetect library
Automatically detects language of text (English, Indonesian, or other)
"""
from typing import Tuple, Optional
from langdetect import detect, detect_langs, LangDetectException
import logging

logger = logging.getLogger(__name__)

def detect_language(text: str) -> Tuple[str, float]:
    """
    Detect language of text.
    Supports English (en), Indonesian (id), Malay (ms), and Arabic (ar).
    
    Returns:
        Tuple of (language_code, confidence)
    """
    if not text or len(text.strip()) < 5:
        return 'en', 0.5  # Default to English if too short
    
    try:
        # Get language probabilities
        lang_probs = detect_langs(text)
        
        # Primary languages we support
        support_langs = ['en', 'id', 'ms', 'ar']
        
        # Check if the highest probability language is one we support
        best_lang = lang_probs[0].lang
        best_prob = lang_probs[0].prob
        
        if best_lang in support_langs:
            return best_lang, best_prob
            
        # If not, check if any supported language is in the top results
        for lp in lang_probs:
            if lp.lang in support_langs and lp.prob > 0.3:
                return lp.lang, lp.prob
        
        # Final fallback logic
        return best_lang, best_prob
            
    except LangDetectException as e:
        logger.warning(f"Language detection failed: {e}, defaulting to English")
        return 'en', 0.5
    except Exception as e:
        logger.error(f"Unexpected error in language detection: {e}, defaulting to English")
        return 'en', 0.5

def detect_language_with_explanation(text: str) -> dict:
    """
    Detect language with detailed explanation including stop words
    
    Args:
        text: Text to analyze
        
    Returns:
        Dict with language, confidence, explanation and stop words found
    """
    language, confidence = detect_language(text)
    
    # Define common stop words for English and Indonesian
    ENGLISH_STOP_WORDS = {
        'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for',
        'of', 'with', 'by', 'from', 'is', 'are', 'was', 'were', 'be', 'been',
        'being', 'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would',
        'could', 'should', 'may', 'might', 'must', 'can', 'this', 'that',
        'these', 'those', 'i', 'you', 'he', 'she', 'it', 'we', 'they', 'what',
        'which', 'who', 'when', 'where', 'why', 'how', 'all', 'each', 'every',
        'both', 'few', 'more', 'most', 'other', 'some', 'such', 'no', 'nor',
        'not', 'only', 'same', 'so', 'than', 'too', 'very', 'just', 'once',
        'here', 'there', 'as', 'if', 'then', 'because', 'hello', 'hi', 'hey',
        'said', 'say', 'says', 'like', 'want', 'need', 'know', 'think', 'go'
    }
    
    INDONESIAN_STOP_WORDS = {
        'dan', 'atau', 'yang', 'di', 'ke', 'dari', 'untuk', 'pada', 'dengan',
        'adalah', 'ada', 'ada', 'ini', 'itu', 'seorang', 'sebuah', 'sang', 'si',
        'telah', 'sudah', 'akan', 'dapat', 'bisa', 'maka', 'karena', 'namun',
        'tetapi', 'tapi', 'jika', 'kalau', 'ketika', 'saat', 'waktu', 'tempat',
        'mana', 'siapa', 'apa', 'berapa', 'bagaimana', 'mengapa', 'dimana',
        'aku', 'saya', 'kamu', 'anda', 'dia', 'mereka', 'kami', 'kita', 'beliau',
        'ini', 'itu', 'sini', 'situ', 'sana', 'sangat', 'amat', 'sekali', 'selalu',
        'tidak', 'tiada', 'jangan', 'belum', 'baru', 'pula', 'pun', 'hanya',
        'seperti', 'bagai', 'sambil', 'setelah', 'sebelum', 'lalu', 'kemudian',
        'tiba', 'pergi', 'datang', 'sampai', 'tiba', 'ada', 'cerita'
    }
    
    # Count stop words found in text
    text_lower = text.lower()
    english_words_found = []
    indonesian_words_found = []
    
    for word in ENGLISH_STOP_WORDS:
        if f' {word} ' in f' {text_lower} ' or text_lower.startswith(word + ' ') or text_lower.endswith(' ' + word):
            english_words_found.append(word)
    
    for word in INDONESIAN_STOP_WORDS:
        if f' {word} ' in f' {text_lower} ' or text_lower.startswith(word + ' ') or text_lower.endswith(' ' + word):
            indonesian_words_found.append(word)
    
    try:
        all_langs = detect_langs(text)
        lang_details = {}
        for lang_prob in all_langs:
            lang_details[str(lang_prob).split(':')[0]] = float(str(lang_prob).split(':')[1])
    except:
        lang_details = {'en': 0.0, 'id': 0.0}
    
    # Map language codes to names
    LANG_NAMES = {
        'en': 'English',
        'id': 'Indonesian',
        'ms': 'Malay',
        'ar': 'Arabic'
    }
    
    language_name = LANG_NAMES.get(language, 'Unknown')
    
    return {
        'detected_language': language,
        'confidence': round(confidence, 3),
        'language_name': language_name,
        'all_detections': lang_details,
        'text_length': len(text),
        'english_stop_words': english_words_found,
        'indonesian_stop_words': indonesian_words_found,
    }


# Test
if __name__ == "__main__":
    test_stories = [
        "Once upon a time, there was a brave knight who traveled through enchanted forests. The knight met a wise dragon who helped him find the lost treasure.",
        "Dikala zaman dahulu, ada seorang petani yang hidup di desa kecil. Petani itu bekerja keras setiap hari untuk memelihara sawahnya dengan baik.",
        "In the magical kingdom of Eldor, a young wizard named Alex discovered an ancient book with mysterious powers.",
        "Suatu ketika, seorang anak bernama Budi menemukan rumah tua di hutan. Dia memasuki rumah dan menemukan banyak harta karun tersembunyi."
    ]
    
    for story in test_stories:
        result = detect_language_with_explanation(story)
        print(f"\nStory: {story[:60]}...")
        print(f"  Detected: {result['language_name']} (confidence: {result['confidence']})")
        print(f"  All detections: {result['all_detections']}")
