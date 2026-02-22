# Fix Story Generation Incompleteness

## Issue Analysis
The user reported that generated stories are sometimes incomplete, showing "Cerita berlanjut..." in the last panels.

**Cause:**
The AI model sometimes generates fewer than the required 9 panels per part (e.g., stopping at panel 5 or 6). The system detects this and fills the remaining panels (up to 9) with fallback content:
- Narration: "Cerita berlanjut..."
- Panel Context: Based on the last valid panel + " - kelanjutan"

This fallback mechanism is defined in `core.py` (`normalize_panels` function) and `app/services/job_processor.py`.

## Solution Applied
We have strengthened the prompt constraints in `core.py` to strictly enforce the generation of exactly 9 panels per part.

**Changes in `core.py`:**
1.  **Strict 9-Panel Rule:** enhanced the "RULES KETAT" in `_build_single_part_prompt` to explicitly demand exactly 9 panels ("WAJIB MENGHASILKAN TEPAT 9 PANEL").
2.  **Negative Constraint:** Added "DILARANG KERAS berhenti sebelum panel 9" (Strictly forbidden to stop before panel 9).
3.  **Fallback Prioritization:** Added instruction to prioritize JSON structure completeness over text length if output is cut off.
4.  **Applied to Both Modes:** Updated both the parallel generation prompt and the sequential fallback prompt.

## Verifying the Fix
1.  **Restart the Backend:** Since the backend runs without auto-reload in `run_backend.bat`, you must restart it for changes to take effect.
    ```powershell
    # Stop the current backend (Ctrl+C or close window)
    # Run the start script again
    .\run_backend.bat
    ```
2.  **Generate a New Story:** Try generating a new comic. The AI should now adhere more strictly to the 9-panel requirement, eliminating the "Cerita berlanjut..." fallback.
