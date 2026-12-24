# OTZAR Field Intelligence API

FastAPI backend for the OTZAR Flutter app.

The mobile app uses on-device TFLite when offline. When the operator is online and signed in, specimen photos are sent to this API. Gemini identifies the mineral. Cloud Vision supplies supporting labels and OCR. API keys stay in server environment variables and are never shipped in the Flutter app.

## Online analysis

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/ai/analyze-specimen` | Bearer token | Identify a specimen photo |
| POST | `/api/v1/ai/assist` | Bearer token | Field geology Q&A |
| GET | `/api/v1/ai/model-status` | Public | Read `isModelActive` |
| POST | `/api/v1/ai/model-status` | Bearer token | Set `isModelActive` true or false |
| GET | `/api/v1/ai/neural-model-latest` | Public | TFLite OTA metadata |
| POST | `/api/v1/ai/publish-model-files` | Bearer token | Publish a new TFLite model |
| GET | `/health` | Public | Health check |

The on-device TFLite model is never used for online scans.

- `isModelActive=true`: offline scans use TFLite. Online scans use Gemini + Cloud Vision.
- `isModelActive=false`: TFLite is not used. Online scans use Cloud Vision only.

```bash
curl -X POST https://api.otzar.maktechapp.cloud/api/v1/ai/model-status \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"isModelActive\": false}"
```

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
