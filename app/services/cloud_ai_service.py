import base64
import json
import logging
import re
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger("cloud_ai_service")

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


class CloudAIConfigError(RuntimeError):
    """Raised when a required online AI key is missing on the server."""


def _normalize_label(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def _match_known_label(value: str) -> Optional[str]:
    normalized = _normalize_label(value)
    if not normalized:
        return None
    if normalized in MINERAL_LABELS:
        return normalized
    for label in MINERAL_LABELS:
        if label in normalized or normalized in label:
            return label
    return None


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


async def annotate_with_cloud_vision(image_bytes: bytes) -> dict[str, Any]:
    api_key = settings.GOOGLE_CLOUD_VISION_API_KEY.strip()
    if not api_key:
        return {"labels": [], "ocr_text": "", "safe_search": {}}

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
        logger.warning("Cloud Vision request failed with status %s", response.status_code)
        return {"labels": [], "ocr_text": "", "safe_search": {}}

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
        "You are a field geology assistant for the OTZAR mineral scanner. "
        "Identify the rock or mineral in the photo. "
        "Choose mineral_label only from this list: "
        f"{', '.join(MINERAL_LABELS)}. "
        "If the photo is not a mineral specimen, set mineral_label to unknown and confidence below 0.70. "
        "Use Cloud Vision only as supporting context, never as the final mineral name. "
        f"Cloud Vision labels: {vision_labels}. "
        f"OCR text: {ocr_text}. "
        "Return JSON with keys: mineral_label, confidence, alternatives, description, identification_tips. "
        "confidence is a float from 0 to 1. alternatives is a list of objects with label and confidence."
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
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    model = settings.GEMINI_MODEL.strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    async with httpx.AsyncClient(timeout=40.0) as client:
        response = await client.post(url, headers=headers, json=payload)
    if response.status_code >= 400:
        logger.warning("Gemini request failed with status %s", response.status_code)
        raise RuntimeError("Gemini analysis failed.")

    body = response.json()
    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini returned no candidates.")
    parts = (((candidates[0] or {}).get("content") or {}).get("parts") or [])
    text = "".join(str(part.get("text") or "") for part in parts).strip()
    parsed = _extract_json_object(text)

    raw_label = str(parsed.get("mineral_label") or "unknown")
    matched = _match_known_label(raw_label)
    confidence = float(parsed.get("confidence") or 0)
    confidence = max(0.0, min(confidence, 1.0))
    alternatives = []
    for item in parsed.get("alternatives") or []:
        if not isinstance(item, dict):
            continue
        alt_label = _match_known_label(str(item.get("label") or ""))
        if not alt_label or alt_label == matched:
            continue
        alt_conf = max(0.0, min(float(item.get("confidence") or 0), 1.0))
        alternatives.append({"label": alt_label, "confidence": alt_conf})
        if len(alternatives) >= 4:
            break

    return {
        "mineral_label": matched or "unknown",
        "confidence": confidence if matched else min(confidence, 0.69),
        "alternatives": alternatives,
        "description": str(parsed.get("description") or "").strip(),
        "identification_tips": str(parsed.get("identification_tips") or "").strip(),
    }


def identify_from_vision_labels(vision_context: dict[str, Any]) -> dict[str, Any]:
    ranked: list[tuple[str, float]] = []
    seen: set[str] = set()
    for item in vision_context.get("labels") or []:
        matched = _match_known_label(str(item.get("description") or ""))
        if not matched or matched in seen:
            continue
        seen.add(matched)
        ranked.append((matched, max(0.0, min(float(item.get("score") or 0), 1.0))))

    if not ranked:
        return {
            "mineral_label": "unknown",
            "confidence": 0.0,
            "alternatives": [],
            "description": "Cloud Vision did not match this photo to a known mineral label.",
            "identification_tips": "Retake the photo in better light, or turn the on-device model back on for offline use.",
        }

    top_label, top_score = ranked[0]
    alternatives = [
        {"label": label, "confidence": score}
        for label, score in ranked[1:5]
    ]
    return {
        "mineral_label": top_label,
        "confidence": top_score,
        "alternatives": alternatives,
        "description": f"Cloud Vision matched this specimen to {top_label.replace('_', ' ')}.",
        "identification_tips": "Confirm with streak, hardness, and a fresh surface before logging.",
    }


async def analyze_specimen_image(image_bytes: bytes, mime_type: str) -> dict[str, Any]:
    vision_context = await annotate_with_cloud_vision(image_bytes)
    gemini_result = await identify_with_gemini(image_bytes, mime_type, vision_context)
    return {
        **gemini_result,
        "vision_labels": vision_context.get("labels") or [],
        "ocr_text": vision_context.get("ocr_text") or "",
        "execution_mode": "Gemini + Cloud Vision",
    }


async def analyze_specimen_with_cloud_vision(image_bytes: bytes) -> dict[str, Any]:
    if not settings.GOOGLE_CLOUD_VISION_API_KEY.strip():
        raise CloudAIConfigError("GOOGLE_CLOUD_VISION_API_KEY is not configured on the backend.")
    vision_context = await annotate_with_cloud_vision(image_bytes)
    vision_result = identify_from_vision_labels(vision_context)
    return {
        **vision_result,
        "vision_labels": vision_context.get("labels") or [],
        "ocr_text": vision_context.get("ocr_text") or "",
        "execution_mode": "Cloud Vision",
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
    model = settings.GEMINI_MODEL.strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(url, headers=headers, json=payload)
    if response.status_code >= 400:
        logger.warning("Gemini assist request failed with status %s", response.status_code)
        raise RuntimeError("Gemini assistant failed.")
    body = response.json()
    candidates = body.get("candidates") or []
    parts = ((((candidates[0] if candidates else {}) or {}).get("content") or {}).get("parts") or [])
    text = "".join(str(part.get("text") or "") for part in parts).strip()
    if not text:
        raise RuntimeError("Gemini assistant returned an empty answer.")
    return text
