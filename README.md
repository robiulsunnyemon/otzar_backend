# OTZAR Field Intelligence API

FastAPI backend for the OTZAR Flutter app.

Phase 1 identifies specimens online. Cloud Vision supplies labels and OCR. Gemini names the rock or mineral from the photo and that Vision context. Online identification is not limited to the on-device TFLite class list. The on-device TFLite model stays off until phase 2. API keys stay in server environment variables and are never shipped in the Flutter app.

## Online analysis

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/api/v1/ai/analyze-specimen` | Bearer token | Identify a specimen photo |
| POST | `/api/v1/ai/assist` | Bearer token | Field geology Q&A |
| GET | `/api/v1/ai/model-status` | Public | Read `isModelActive` |
| GET | `/api/v1/ai/engine-status` | Public | Check whether Gemini and Vision keys are configured |
| POST | `/api/v1/ai/model-status` | Bearer token | Set `isModelActive` true or false |
| GET | `/api/v1/ai/neural-model-latest` | Public | TFLite OTA metadata |
| POST | `/api/v1/ai/publish-model-files` | Bearer token | Publish a new TFLite model |
| GET | `/health` | Public | Health check |

The on-device TFLite model is never used for online scans. Cloud Vision does not name the specimen by itself. If the photo is not diagnostic, the API returns `unknown` or a confidence below 70% instead of a guessed gemstone. If the configured Gemini model is out of quota or overloaded, the backend retries and then falls back to another available Gemini model.

- Phase 1 default: `isModelActive=false`. Online scans use Gemini + Cloud Vision. Offline scans wait for phase 2.
- `isModelActive=true`: offline scans may use TFLite. Online scans still use Gemini + Cloud Vision.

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
GEMINI_MODEL=gemini-4-hydrogen
GOOGLE_CLOUD_VISION_API_KEY=
AI_MAX_IMAGE_BYTES=4194304
```

Both `GEMINI_API_KEY` and `GOOGLE_CLOUD_VISION_API_KEY` are required for online identification.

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
