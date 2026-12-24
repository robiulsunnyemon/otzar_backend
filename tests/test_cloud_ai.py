import unittest
from unittest.mock import patch

from app.services.cloud_ai_service import (
    CloudAIConfigError,
    MINERAL_LABELS,
    _extract_json_object,
    _match_known_label,
    identify_from_vision_labels,
    identify_with_gemini,
)


class CloudAIParsingTests(unittest.TestCase):
    def test_label_list_matches_on_device_model(self):
        self.assertEqual(len(MINERAL_LABELS), 112)
        self.assertEqual(MINERAL_LABELS[0], "actinolite")
        self.assertEqual(MINERAL_LABELS[-1], "zircon")

    def test_known_label_is_normalized(self):
        self.assertEqual(_match_known_label("Yellow Diamond"), "diamond")
        self.assertEqual(_match_known_label("quartz"), "quartz")

    def test_unknown_label_returns_none(self):
        self.assertIsNone(_match_known_label("keyboard"))

    def test_fenced_json_is_extracted(self):
        parsed = _extract_json_object('```json\n{"mineral_label": "quartz", "confidence": 0.8}\n```')
        self.assertEqual(parsed["mineral_label"], "quartz")
        self.assertEqual(parsed["confidence"], 0.8)

    def test_cloud_vision_labels_map_to_known_minerals(self):
        result = identify_from_vision_labels(
            {
                "labels": [
                    {"description": "Rock", "score": 0.91},
                    {"description": "Malachite", "score": 0.84},
                    {"description": "Quartz", "score": 0.41},
                ]
            }
        )
        self.assertEqual(result["mineral_label"], "malachite")
        self.assertEqual(result["alternatives"][0]["label"], "quartz")


class CloudAIConfigTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_gemini_key_is_rejected(self):
        with patch("app.services.cloud_ai_service.settings") as mocked:
            mocked.GEMINI_API_KEY = "  "
            with self.assertRaises(CloudAIConfigError):
                await identify_with_gemini(b"fake-image", "image/jpeg", {})


if __name__ == "__main__":
    unittest.main()
