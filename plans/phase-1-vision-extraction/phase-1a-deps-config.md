# Phase 1a — Dependencies + Config

**Effort:** S · **Blocked by:** none · **Blocks:** 1c (import), 1e

## Files owned

- `requirements.txt` (add)
- `bot/config.py` (add one setting)
- `.env.example` (add one optional documented var)

## Steps

1. **`requirements.txt`** — add the Anthropic SDK. No OCR/image library is needed:
   Claude's native multimodal input reads the photo directly (base64 image block).
   ```
   anthropic>=0.40
   ```
   > Verify the current SDK major and the vision model ID at implement time (knowledge
   > cutoff Jan 2026). If the SDK's async client import path differs, adjust Phase 1c.

2. **`bot/config.py`** — add `VISION_MODEL` to `Settings` (keep existing style, no
   reformatting of other lines):
   ```python
   VISION_MODEL: str = "claude-sonnet-4-5"  # D1 — verify exact ID at implement time
   ```
   `extra="ignore"` is already set, so an unknown env var won't break; the default makes
   the var optional.

3. **`.env.example`** — add a commented, optional line (keep placeholder style, no real value):
   ```
   # VISION_MODEL=claude-sonnet-4-5
   ```
   `ANTHROPIC_API_KEY` is already present — do not touch it.

## Verification

```bash
uv pip install -r requirements.txt          # anthropic resolves & installs
python -c "from bot.config import settings; print(settings.VISION_MODEL)"
```

Pass: install succeeds; prints the model id (or the `.env` override).

## Rollback

Revert the three added lines. Nothing imports `anthropic` until Phase 1c.
