"""
Translation utility using Google Cloud Translation API
"""
import logging
from typing import Optional, List

logger = logging.getLogger(__name__)

def translate_text(text: str, target_lang: str, source_lang: Optional[str] = None) -> str:
    """
    Translate text to target language using Google Cloud Translate.
    """
    if not text or not text.strip():
        return text
        
    # If source and target are the same, return as is
    if source_lang and source_lang.lower() == target_lang.lower():
        return text
    
    # Malaysia (ms) and Indonesia (id) are very similar, but users might want specific spelling
    # If source is id and target is ms, we might still want to translate
    
    try:
        from google.cloud import translate_v2 as translate
        
        client = translate.Client()
        
        # Determine language codes (handle common variants)
        # ms -> Malay, ar -> Arabic
        
        result = client.translate(
            text,
            target_language=target_lang,
            source_language=source_lang
        )
        
        translated_text = result.get('translatedText', text)
        logger.debug(f"Translated '{text[:20]}...' to '{translated_text[:20]}...' ({target_lang})")
        return translated_text
        
    except ImportError:
        logger.warning("google-cloud-translate not installed. Returning original text.")
        return text
    except Exception as e:
        logger.error(f"Translation failed: {e}")
        return text

def translate_batch(texts: List[str], target_lang: str, source_lang: Optional[str] = None, strict: bool = False) -> List[str]:
    """
    Translate a batch of texts to target language.
    """
    if not texts:
        return []
        
    try:
        from google.cloud import translate_v2 as translate
        
        client = translate.Client()
        
        results = client.translate(
            texts,
            target_language=target_lang,
            source_language=source_lang
        )
        
        # Robustly handle result format
        if isinstance(results, dict):
            return [results.get('translatedText', texts[0])]
            
        translated = []
        if isinstance(results, list):
            for i, r in enumerate(results):
                if isinstance(r, dict):
                    translated.append(r.get('translatedText', texts[i]))
                else:
                    translated.append(str(r))
        return translated
        
    except ImportError:
        if strict:
            raise ImportError("google-cloud-translate not installed")
        return texts
    except Exception as e:
        logger.error(f"Batch translation failed: {e}")
        if strict:
            raise e
        return texts
