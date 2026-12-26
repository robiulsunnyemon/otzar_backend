import unittest
from unittest.mock import patch

from app.services.cloud_ai_service import (
    CloudAIConfigError,
    MINERAL_LABELS,
    accept_specimen_label,
    detect_image_mime,
    identify_with_gemini,
    normalize_identification,
    public_ai_error,
    _extract_json_object,
    _match_known_label,
)


class CloudAIParsingTests(unittest.TestCase):
    def test_label_list_matches_on_device_model(self):
        self.assertEqual(len(MINERAL_LABELS), 112)
        self.assertEqual(MINERAL_LABELS[0], "actinolite")
        self.assertEqual(MINERAL_LABELS[-1], "zircon")

    def test_known_label_is_normalized(self):
        self.assertEqual(_match_known_label("Yellow Diamond"), "diamond")
        self.assertEqual(_match_known_label("quartz"), "quartz")
        self.assertEqual(_match_known_label("lapis lazuli"), "lapis_lazuli")

    def test_online_identification_accepts_rocks_outside_the_tflite_list(self):
        self.assertEqual(accept_specimen_label("Kimberlite"), "kimberlite")
        self.assertEqual(accept_specimen_label("kimberlite with yellow crystal"), "kimberlite")
        self.assertEqual(accept_specimen_label("basalt"), "basalt")
        self.assertNotIn("kimberlite", MINERAL_LABELS)

    def test_generic_vision_words_are_not_specimens(self):
        self.assertIsNone(accept_specimen_label("keyboard"))
        self.assertIsNone(accept_specimen_label("Rock"))
        self.assertIsNone(accept_specimen_label("Crystal"))
        self.assertIsNone(accept_specimen_label("Mineral"))
        self.assertIsNone(accept_specimen_label("Gemstone"))
        self.assertIsNone(_match_known_label("keyboard"))
        self.assertIsNone(_match_known_label("Rock"))

    def test_kimberlite_is_kept_when_evidence_is_diagnostic(self):
        result = normalize_identification(
            {
                "specimen_type": "rock",
                "mineral_label": "kimberlite",
                "confidence": 0.82,
                "diagnostic_features": True,
                "alternatives": [{"label": "lamproite", "confidence": 0.11}],
                "description": "Dark ultramafic volcanic rock.",
                "identification_tips": "Confirm with petrography.",
                "chemical_formula": "Silicate Rock",
                "mohs_hardness": "5.0 - 6.0",
            }
        )
        self.assertEqual(result["mineral_label"], "kimberlite")
        self.assertEqual(result["specimen_type"], "rock")
        self.assertGreaterEqual(result["confidence"], 0.70)
        self.assertEqual(result["properties"]["chemical_formula"], "Silicate Rock")
        self.assertEqual(result["properties"]["mohs_hardness"], "5.0 - 6.0")

    def test_diamond_from_a_rock_photo_is_rejected(self):
        result = normalize_identification(
            {
                "specimen_type": "rock",
                "mineral_label": "diamond",
                "confidence": 0.91,
                "diagnostic_features": True,
                "alternatives": [],
            }
        )
        self.assertEqual(result["mineral_label"], "unknown")
        self.assertLess(result["confidence"], 0.70)

    def test_precious_guess_without_diagnostic_features_stays_low_confidence(self):
        result = normalize_identification(
            {
                "specimen_type": "mineral",
                "mineral_label": "diamond",
                "confidence": 0.93,
                "diagnostic_features": False,
                "alternatives": [],
            }
        )
        self.assertEqual(result["mineral_label"], "diamond")
        self.assertLess(result["confidence"], 0.70)

    def test_png_bytes_are_detected_even_when_declared_as_jpeg(self):
        png = b"\x89PNG\r\n\x1a\n" + b"rest"
        self.assertEqual(detect_image_mime(png, "image/jpeg"), "image/png")

    def test_quota_errors_are_safe_for_the_app(self):
        message = public_ai_error(RuntimeError("gemini-2.5-flash HTTP 429: RESOURCE_EXHAUSTED quota"))
        self.assertIn("quota", message.lower())
        self.assertIn("could not be identified", message.lower())
        self.assertNotIn("AIza", message)

    def test_fenced_json_is_extracted(self):
        parsed = _extract_json_object('```json\n{"mineral_label": "quartz", "confidence": 0.8}\n```')
        self.assertEqual(parsed["mineral_label"], "quartz")
        self.assertEqual(parsed["confidence"], 0.8)


class CloudAIConfigTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_gemini_key_is_rejected(self):
        with patch("app.services.cloud_ai_service.settings") as mocked:
            mocked.GEMINI_API_KEY = "  "
            with self.assertRaises(CloudAIConfigError):
                await identify_with_gemini(b"fake-image", "image/jpeg", {})


if __name__ == "__main__":
    unittest.main()
