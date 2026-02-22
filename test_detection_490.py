#!/usr/bin/env python3
"""Test language detection dengan story Comic #490"""
from app.utils.language_detector import detect_language_with_explanation

story = """On the morning the world became enormous, Lio was just trying to avoid homework.

He was ten years old, curious in the dangerous way that makes adults nervous, and obsessed with three things: insects, space, and opening things labeled Do Not Open. Unfortunately for reality, all three collided in his grandmother's storage room.

Inside an old wooden box, he found a small brass device shaped like an hourglass but filled with shimmering green dust. The label, faded and peeling, read:

"Field Size Stabilizer — Prototype"

Naturally, Lio pressed the button.

---

The Shrinking

The world didn't spin or explode.
It stretched."""

result = detect_language_with_explanation(story)
print('\n' + '='*80)
print('LANGUAGE DETECTION DEBUG - Comic #490')
print('='*80)
print(f'Detected Language: {result["detected_language"].upper()}')
print(f'Confidence: {result["confidence"]}')
print(f'Language Name: {result["language_name"]}')
print(f'\nEnglish Stop Words Found ({len(result["english_stop_words"])}): {result["english_stop_words"]}')
print(f'\nIndonesian Stop Words Found ({len(result["indonesian_stop_words"])}): {result["indonesian_stop_words"]}')
print(f'\nAll Detections: {result["all_detections"]}')
print('='*80)

# Also check with title
print('\n' + '='*80)
print('TITLE DETECTION - Comic #490')
print('='*80)
title = "Lio dan Rahasia Dunia Semut"
title_result = detect_language_with_explanation(title)
print(f'Title: {title}')
print(f'Detected Language: {title_result["detected_language"].upper()}')
print(f'Confidence: {title_result["confidence"]}')
print('='*80 + '\n')
