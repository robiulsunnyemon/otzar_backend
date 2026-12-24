# OTZAR Field Intelligence API

FastAPI backend for the OTZAR Flutter app.

The mobile app uses on-device TFLite when offline. When the operator is online and signed in, specimen photos are sent to this API. Gemini identifies the mineral. Cloud Vision supplies supporting labels and OCR. API keys stay in server environment variables and are never shipped in the Flutter app.

## Online analysis

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/ai/analyze-specimen` | Bearer token | Identify a specimen photo |
| POST | `/api/v1/ai/assist` | Bearer token | Field geology Q&A |
| GET | `/api/v1/ai/neural-model-latest` | Public | TFLite OTA metadata |
| POST | `/api/v1/ai/publish-model-files` | Bearer token | Publish a new TFLite model |
| GET | `/health` | Public | Health check |

If `GEMINI_API_KEY` is missing, analyze and assist return `503`. The app then falls back to TFLite.

## Environment

Copy `.env.example` to `.env` for local runs, or set the same names in Coolify:

```env
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
GOOGLE_CLOUD_VISION_API_KEY=
AI_MAX_IMAGE_BYTES=4194304
```

`GEMINI_API_KEY` is required for online identification. `GOOGLE_CLOUD_VISION_API_KEY` is optional; without it Gemini still runs, with less supporting context.

## Local run

```bash
uv sync
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

API docs: `http://localhost:8000/docs`

## Tests

```bash
uv run python -m unittest discover -s tests -v
```
