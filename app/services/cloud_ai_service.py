import asyncio
import base64
import json
import logging
import re
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger("cloud_ai_service")

# Offline TFLite class list. Online Gemini identification is not limited to this list.
MINERAL_LABELS = [
    "actinolite", "aegirine", "agate", "albite", "almandine", "amazonite", "amber",
    "amethyst", "andalusite", "andradite", "anorthite", "apatite", "arfvedsonite",
    "arsenopyrite", "azurite", "barite", "bastnasite", "beryl", "biotite", "bornite",
    "calcite", "carnelian", "carrollite", "cassiterite", "celestine", "cerussite",
    "chalcedony", "chalcocite", "chalcopyrite", "chromite", "chrysoberyl", "chrysoprase",
    "cobaltite", "columbite", "copper", "corundum", "cuprite", "diamond", "diopside",
    "dolomite", "epidote", "eudialyte", "fluorapatite", "fluorite", "galena", "garnet",
    "goethite", "gold", "graphite", "grossular", "gypsum", "halite", "hausmannite",
    "hematite", "hemimorphite", "ilmenite", "jasper", "kaolinite", "kyanite",
    "labradorite", "lapis_lazuli", "lepidolite", "magnetite", "malachite", "manganite",
    "microcline", "molybdenite", "monazite", "muscovite", "natrolite", "nepheline",
    "oligoclase", "opal", "orthoclase", "peridot", "platinum", "pollucite", "prehnite",
    "pyrite", "pyrolusite", "pyrrhotite", "quartz", "rhodochrosite", "riebeckite",
    "rutile", "scheelite", "serpentine", "siderite", "sillimanite", "silver",
    "smithsonite", "sodalite", "sphalerite", "spinel", "spodumene", "sulfur", "talc",
    "tantalite", "tanzanite", "titanite", "topaz", "tourmaline", "tremolite",
    "uraninite", "vanadinite", "vermiculite", "vesuvian", "vivianite", "willemite",
    "wolframite", "wollastonite", "zircon",
]

ROCK_LABELS = {
    "andesite", "basalt", "breccia", "chalk", "chert", "conglomerate", "dacite",
    "diorite", "dolerite", "dolostone", "eclogite", "gabbro", "gneiss", "granite",
    "granodiorite", "hornblendite", "kimberlite", "lamproite", "laterite",
    "limestone", "marble", "mudstone", "obsidian", "pegmatite", "peridotite",
    "phyllite", "pumice", "quartzite", "rhyolite", "sandstone", "schist",
    "serpentinite", "shale", "siltstone", "slate", "tuff",
}

GENERIC_LABELS = {
    "unknown", "rock", "stone", "crystal", "mineral", "gem", "gemstone",
    "ore", "specimen", "material", "object", "geology", "geological",
    "metal", "plastic", "glass", "bottle", "container",
    "keyboard", "photo", "image", "background", "table", "hand",
}

PRECIOUS_LABELS = {"diamond", "gold", "silver", "platinum", "emerald", "ruby"}

PRIMARY_GEMINI_MODEL = "gemini-flash-latest"

FALLBACK_GEMINI_MODELS = (
    PRIMARY_GEMINI_MODEL,
    "gemini-3-flash-preview",
    "gemini-pro-latest",
    "gemini-flash-lite-latest",
)

RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class CloudAIConfigError(RuntimeError):
    """Raised when a required online AI key is missing on the server."""


def detect_image_mime(image_bytes: bytes, declared: str = "") -> str:
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    declared = (declared or "").lower().strip()
    if declared in {"image/jpeg", "image/png", "image/webp"}:
        return declared
    return "image/jpeg"


def public_ai_error(exc: Exception) -> str:
    text = str(exc or "").strip()
    lowered = text.lower()
    if "quota" in lowered or "resource_exhausted" in lowered:
        return (
            "Gemini quota is exhausted. This scan could not be identified because the Google AI request limit was reached. "
            "Enable billing or wait for the quota to reset, then scan again."
        )
    if "high demand" in lowered or "unavailable" in lowered or "http 503" in lowered:
        return "Gemini is temporarily overloaded. Wait a minute and scan again."
    if "timed out" in lowered or "timeout" in lowered:
        return "Gemini timed out while identifying the specimen. Scan again."
    if "not configured" in lowered:
        return text
    if text:
        return f"Online analysis failed: {text[:220]}"
    return "Online analysis failed."


def _normalize_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _match_known_label(value: str) -> Optional[str]:
    """Match a name against the offline TFLite mineral list."""
    normalized = _normalize_label(value)
    if not normalized:
        return None
    if normalized in MINERAL_LABELS:
        return normalized
    tokens = set(normalized.split("_"))
    for label in MINERAL_LABELS:
        if label in tokens:
            return label
        if "_" in label and label in normalized:
            return label
    return None


def accept_specimen_label(value: str) -> Optional[str]:
    """Accept a geological rock or mineral name for online identification."""
    normalized = _normalize_label(value)
    if not normalized or normalized in GENERIC_LABELS:
        return None

    tokens = [token for token in normalized.split("_") if token]
    rock_hits = [token for token in tokens if token in ROCK_LABELS]
    if normalized in ROCK_LABELS:
        return normalized
    if rock_hits:
        return rock_hits[0]

    if normalized in MINERAL_LABELS:
        return normalized
    if normalized in PRECIOUS_LABELS:
        return normalized

    mineral_hits = [label for label in MINERAL_LABELS if label in tokens or ("_" in label and label in normalized)]
    if len(mineral_hits) == 1:
        return mineral_hits[0]
    if len(mineral_hits) > 1:
        return None

    if re.fullmatch(r"[a-z][a-z0-9_]{1,40}", normalized) and 1 <= len(tokens) <= 3:
        if any(token in GENERIC_LABELS for token in tokens):
            return None
        return normalized
    return None


def normalize_identification(parsed: dict[str, Any]) -> dict[str, Any]:
    raw_label = str(parsed.get("mineral_label") or parsed.get("specimen_label") or "unknown")
    specimen_type = str(parsed.get("specimen_type") or "").strip().lower()
    accepted = accept_specimen_label(raw_label)
    confidence = float(parsed.get("confidence") or 0)
    confidence = max(0.0, min(confidence, 1.0))
    diagnostic = parsed.get("diagnostic_features")
    evidence_ok = diagnostic is True or str(diagnostic).strip().lower() in {"true", "yes", "1"}

    if accepted in PRECIOUS_LABELS and specimen_type != "mineral":
        accepted = None
        evidence_ok = False
    if accepted and not evidence_ok:
        confidence = min(confidence, 0.69)
    if accepted in PRECIOUS_LABELS:
        confidence = min(confidence, 0.85)
    if not accepted:
        accepted = "unknown"
        confidence = min(confidence, 0.69)

    alternatives = []
    for item in parsed.get("alternatives") or []:
        if not isinstance(item, dict):
            continue
        alt_label = accept_specimen_label(str(item.get("label") or ""))
        if not alt_label or alt_label == accepted:
            continue
        alt_conf = max(0.0, min(float(item.get("confidence") or 0), 1.0))
        if not evidence_ok:
            alt_conf = min(alt_conf, 0.69)
        alternatives.append({"label": alt_label, "confidence": alt_conf})
        if len(alternatives) >= 4:
            break

    if specimen_type not in {"rock", "mineral", "unknown"}:
        if accepted in ROCK_LABELS:
            specimen_type = "rock"
        elif accepted == "unknown":
            specimen_type = "unknown"
        else:
            specimen_type = "mineral"

    property_keys = (
        "chemical_formula",
        "mineral_group",
        "color",
        "mohs_hardness",
        "crystal_system",
        "luster",
        "streak",
        "cleavage",
        "specific_gravity",
        "rarity_tier",
        "economic_value",
        "toxicity",
    )
    properties = {
        key: str(parsed[key]).strip()
        for key in property_keys
        if parsed.get(key) is not None and str(parsed.get(key)).strip()
    }

    return {
        "mineral_label": accepted,
        "specimen_type": specimen_type,
        "confidence": confidence,
        "alternatives": alternatives,
        "description": str(parsed.get("description") or "").strip(),
        "identification_tips": str(parsed.get("identification_tips") or "").strip(),
        "diagnostic_features": evidence_ok,
        "properties": properties,
    }


def _gemini_models() -> list[str]:
    return list(FALLBACK_GEMINI_MODELS)


def _google_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            message = str(error.get("message") or "").strip()
            status = str(error.get("status") or "").strip()
            combined = " ".join(part for part in (status, message) if part)
            if combined:
                return combined[:240]
    except Exception:
        pass
    return (response.text or "").strip()[:240]


async def _gemini_generate(payload: dict[str, Any], timeout: float) -> tuple[dict[str, Any], str]:
    api_key = settings.GEMINI_API_KEY.strip()
    if not api_key:
        raise CloudAIConfigError("GEMINI_API_KEY is not configured on the backend.")

    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    last_error = "Gemini request failed."
    async with httpx.AsyncClient(timeout=timeout) as client:
        for model in _gemini_models():
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            for attempt in range(2):
                try:
                    response = await client.post(url, headers=headers, json=payload)
                except httpx.TimeoutException as exc:
                    last_error = f"{model} timed out"
                    logger.warning("Gemini request failed: %s", last_error)
                    if attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    break
                except httpx.HTTPError as exc:
                    last_error = f"{model} request error: {exc.__class__.__name__}"
                    logger.warning("Gemini request failed: %s", last_error)
                    break

                if response.status_code < 400:
                    return response.json(), model

                last_error = f"{model} HTTP {response.status_code}: {_google_error_message(response)}"
                logger.warning("Gemini request failed: %s", last_error)
                quota_exhausted = response.status_code == 429 and (
                    "quota" in last_error.lower() or "resource_exhausted" in last_error.lower()
                )
                if quota_exhausted:
                    break
                if response.status_code in RETRYABLE_STATUS and attempt == 0:
                    await asyncio.sleep(1.2)
                    continue
                if response.status_code in RETRYABLE_STATUS or response.status_code in {400, 404}:
                    break
                raise RuntimeError(last_error)
    raise RuntimeError(last_error)


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned).strip()
        cleaned = re.sub(r"```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        raise ValueError("Gemini response did not contain JSON.")
    parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise ValueError("Gemini JSON payload was not an object.")
    return parsed


def _candidate_text(body: dict[str, Any]) -> str:
    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = (((candidates[0] or {}).get("content") or {}).get("parts") or [])
    text = "".join(str(part.get("text") or "") for part in parts).strip()
    if not text:
        raise RuntimeError("Gemini returned an empty identification.")
    return text


async def annotate_with_cloud_vision(image_bytes: bytes) -> dict[str, Any]:
    api_key = settings.GOOGLE_CLOUD_VISION_API_KEY.strip()
    if not api_key:
        raise CloudAIConfigError("GOOGLE_CLOUD_VISION_API_KEY is not configured on the backend.")

    payload = {
        "requests": [
            {
                "image": {"content": base64.b64encode(image_bytes).decode("ascii")},
                "features": [
                    {"type": "LABEL_DETECTION", "maxResults": 10},
                    {"type": "TEXT_DETECTION", "maxResults": 5},
                    {"type": "SAFE_SEARCH_DETECTION"},
                ],
            }
        ]
    }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            "https://vision.googleapis.com/v1/images:annotate",
            headers=headers,
            json=payload,
        )
    if response.status_code >= 400:
        detail = _google_error_message(response)
        logger.warning("Cloud Vision request failed with status %s: %s", response.status_code, detail)
        raise RuntimeError(f"Cloud Vision HTTP {response.status_code}: {detail}")

    body = response.json()
    annotation = (body.get("responses") or [{}])[0]
    labels = [
        {
            "description": item.get("description", ""),
            "score": float(item.get("score") or 0),
        }
        for item in annotation.get("labelAnnotations") or []
        if item.get("description")
    ]
    ocr_text = ""
    text_annotations = annotation.get("textAnnotations") or []
    if text_annotations:
        ocr_text = str(text_annotations[0].get("description") or "").strip()
    return {
        "labels": labels,
        "ocr_text": ocr_text[:500],
        "safe_search": annotation.get("safeSearchAnnotation") or {},
    }


async def identify_with_gemini(
    image_bytes: bytes,
    mime_type: str,
    vision_context: dict[str, Any],
) -> dict[str, Any]:
    api_key = settings.GEMINI_API_KEY.strip()
    if not api_key:
        raise CloudAIConfigError("GEMINI_API_KEY is not configured on the backend.")

    vision_labels = ", ".join(
        f"{item['description']} ({item['score']:.2f})"
        for item in vision_context.get("labels") or []
    ) or "none"
    ocr_text = vision_context.get("ocr_text") or "none"
    prompt = (
        "You are a professional field geologist identifying one photographed specimen for OTZAR. "
        "Name the MAIN object in the photo. "
        "If the main object is a rock, name the rock, for example kimberlite, basalt, granite, sandstone, or limestone. "
        "Do not rename a rock after a single crystal sitting on or inside it. "
        "If the main object is a mineral crystal or ore mineral, name that mineral. "
        "Use a standard geological name in lowercase English. "
        "Online identification is not limited to any on-device model class list. Rocks are valid answers. "
        "Photo identification is not a laboratory assay. "
        "Set diagnostic_features to true only when visible habit, texture, matrix, or crystal form is diagnostic. "
        "If diagnostic features are missing, set mineral_label to unknown, diagnostic_features to false, and confidence below 0.70. "
        "Never assign diamond, gold, silver, or platinum from color alone. "
        "A yellow crystal is not diamond unless the specimen itself is a crystal with diagnostic diamond habit. "
        "If the main object is a rock, the description must name the rock. "
        "Describe any attached crystal by color and shape only. Do not call that crystal diamond in the description. "
        "If the photo shows a bottle, plastic, metal tool, food, keyboard, or any non-geological object, return unknown. "
        "Cloud Vision labels are weak supporting context only. "
        "Ignore generic Vision labels such as Rock, Crystal, Mineral, Gemstone, Silver, or Gold. "
        f"Cloud Vision labels: {vision_labels}. "
        f"OCR text: {ocr_text}. "
        "Return JSON with keys: specimen_type, mineral_label, confidence, diagnostic_features, alternatives, description, identification_tips, "
        "chemical_formula, mineral_group, color, mohs_hardness, crystal_system, luster, streak, cleavage, specific_gravity, rarity_tier, economic_value, toxicity. "
        "specimen_type is rock, mineral, or unknown. "
        "confidence is a float from 0 to 1. Use 0.70 or higher only when diagnostic_features is true. "
        "alternatives is a list of objects with label and confidence. "
        "For the geological property fields, provide concise accurate values for the identified rock or mineral (e.g. mohs_hardness as a range like '6.0 - 7.0', crystal_system like 'Hexagonal' or 'Igneous Rock' for rocks)."
    )
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    body, model = await _gemini_generate(payload, timeout=70.0)
    parsed = _extract_json_object(_candidate_text(body))
    result = normalize_identification(parsed)
    result["gemini_model"] = model
    return result


async def analyze_specimen_image(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    detected_mime = detect_image_mime(image_bytes, mime_type)
    try:
        vision_context = await annotate_with_cloud_vision(image_bytes)
    except Exception as exc:
        logger.warning("Cloud Vision annotation skipped: %s", exc)
        vision_context = {"labels": [], "ocr_text": "", "safe_search": {}}
    gemini_result = await identify_with_gemini(image_bytes, detected_mime, vision_context)
    model = gemini_result.pop("gemini_model", PRIMARY_GEMINI_MODEL)
    return {
        **gemini_result,
        "vision_labels": vision_context.get("labels") or [],
        "ocr_text": vision_context.get("ocr_text") or "",
        "execution_mode": f"Gemini {model} + Cloud Vision",
    }


async def answer_field_question(question: str) -> str:
    api_key = settings.GEMINI_API_KEY.strip()
    if not api_key:
        raise CloudAIConfigError("GEMINI_API_KEY is not configured on the backend.")

    prompt = (
        "You are the OTZAR field geology assistant. Answer briefly and practically "
        "for a mineral exploration operator. If the question is unrelated to geology, "
        "minerals, field tests, or this app, say you can only help with field geology. "
        f"Question: {question.strip()}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3},
    }
    body, _model = await _gemini_generate(payload, timeout=45.0)
    text = _candidate_text(body)
    return text
