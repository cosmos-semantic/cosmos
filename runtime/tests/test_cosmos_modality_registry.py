"""Unit tests for Cosmos Model Modality Registry (AC-024)."""

import unittest
from tools.cosmos_modality_registry import (
    get_model_profile,
    list_models,
    supports_modality,
    validate_input_payload,
)


class TestCosmosModalityRegistry(unittest.TestCase):
    def test_list_models(self):
        models = list_models()
        self.assertGreaterEqual(len(models), 4)
        model_ids = [m["model_id"] for m in models]
        self.assertIn("deepseek-v4-pro", model_ids)
        self.assertIn("claude-3-7-sonnet", model_ids)
        self.assertIn("gemini-2-5-flash", model_ids)

    def test_deepseek_text_only(self):
        self.assertTrue(supports_modality("deepseek-v4-pro", "text"))
        self.assertFalse(supports_modality("deepseek-v4-pro", "image"))
        self.assertFalse(supports_modality("deepseek-v4-pro", "audio"))

        ok, err = validate_input_payload("deepseek-v4-pro", ["text"])
        self.assertTrue(ok)
        self.assertIsNone(err)

        ok, err = validate_input_payload("deepseek-v4-pro", ["image"])
        self.assertFalse(ok)
        self.assertIn("does not support modality: image", err)

    def test_claude_vision(self):
        self.assertTrue(supports_modality("claude-3-7-sonnet", "text"))
        self.assertTrue(supports_modality("claude-3-7-sonnet", "image"))
        self.assertFalse(supports_modality("claude-3-7-sonnet", "audio"))

        ok, err = validate_input_payload("claude-3-7-sonnet", ["text", "image"])
        self.assertTrue(ok)

    def test_gemini_multimodal(self):
        self.assertTrue(supports_modality("gemini-2-5-flash", "text"))
        self.assertTrue(supports_modality("gemini-2-5-flash", "image"))
        self.assertTrue(supports_modality("gemini-2-5-flash", "audio"))

        ok, err = validate_input_payload("gemini-2-5-flash", ["text", "image", "audio"])
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
