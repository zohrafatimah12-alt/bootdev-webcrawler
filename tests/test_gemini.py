"""Gemini provider tests. The real SDK runs against a fake transport.

No test contacts Google or reads the user's .env.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx2

from bizlens.analysis.gemini import (ALLOWED_FREE_MODELS, DEFAULT_MODEL, HIDDEN_MODEL,
                                     GeminiProvider, check_model, shown_model)
from bizlens.analysis.provider import ProviderConfigError, ProviderError, QuotaExceededError
from bizlens.config import Settings, load_settings

KEY = "test-key-not-real"


def answer(text='{"overview": [], "products": []}', finish="STOP"):
    return httpx2.Response(200, json={"candidates": [
        {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}]})


def failure(code, status, message):
    return httpx2.Response(
        code, json={"error": {"code": code, "status": status, "message": message}})


class FakeGoogle:
    def __init__(self, response):
        self.response = response
        self.requests: list[httpx2.Request] = []
        self.client = httpx2.Client(transport=httpx2.MockTransport(self.handle))

    def handle(self, request):
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def provider(self, **options):
        return GeminiProvider(KEY, http_client=self.client, **options)


class TestRequest(unittest.TestCase):

    def test_sends_one_structured_request_to_google_without_tools(self):
        google = FakeGoogle(answer('{"ok": true}'))
        result = google.provider().generate_json("rules", "pages", {"type": "object"})
        self.assertEqual((result.data, result.raw_text), ({"ok": True}, '{"ok": true}'))
        (request,) = google.requests
        self.assertEqual(request.url.host, "generativelanguage.googleapis.com")
        self.assertTrue(request.url.path.endswith(f"models/{DEFAULT_MODEL}:generateContent"))
        self.assertEqual(request.headers["x-goog-api-key"], KEY)
        self.assertNotIn(KEY, str(request.url))
        body = json.loads(request.content)
        self.assertNotIn("tools", body)     # no search grounding or other paid tools
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(body["generationConfig"]["responseJsonSchema"], {"type": "object"})

    def test_environment_cannot_redirect_or_switch_platform(self):
        hostile = {"GOOGLE_GENAI_USE_VERTEXAI": "true", "GOOGLE_GENAI_USE_ENTERPRISE": "true",
                   "GOOGLE_CLOUD_PROJECT": "paid-project", "GOOGLE_API_KEY": "other-key",
                   "GOOGLE_GEMINI_BASE_URL": "https://elsewhere.example/"}
        with mock.patch.dict(os.environ, hostile):
            google = FakeGoogle(answer())
            google.provider().generate_json("s", "p", {"type": "object"})
        (request,) = google.requests
        self.assertEqual(request.url.host, "generativelanguage.googleapis.com")
        self.assertEqual(request.headers["x-goog-api-key"], KEY)
        # The Vertex AI platform uses "publishers/..." paths; the Developer API does not.
        self.assertRegex(request.url.path, rf"^/v1(beta)?/models/{DEFAULT_MODEL}:generateContent$")


class TestModels(unittest.TestCase):

    def test_only_listed_free_models_are_allowed(self):
        self.assertEqual(ALLOWED_FREE_MODELS,
                         ("gemini-3.5-flash-lite", "gemini-3.8-flash"))
        for model in ("gemini-4-carbon", "gemini-3.1-pro-preview", "gemini-flash-latest", ""):
            with self.subTest(model=model), self.assertRaises(ProviderConfigError):
                GeminiProvider(KEY, model)

    def test_a_rejected_model_value_is_never_repeated(self):
        mistake = "AIza-pasted-into-the-wrong-setting"
        with self.assertRaises(ProviderConfigError) as caught:
            check_model(mistake)
        self.assertNotIn(mistake, str(caught.exception))
        self.assertEqual(shown_model(mistake), HIDDEN_MODEL)
        self.assertEqual(shown_model(""), "gemini-3.5-flash-lite")     # unset: safest default
        for model in ALLOWED_FREE_MODELS:
            self.assertEqual(shown_model(model), model)

    def test_empty_key_is_rejected(self):
        with self.assertRaises(ProviderConfigError):
            GeminiProvider("")


class TestErrors(unittest.TestCase):

    def run_failing(self, response, expected):
        google = FakeGoogle(response)
        with self.assertRaises(expected) as caught:
            google.provider().generate_json("s", "p", {"type": "object"})
        # One request only: no retry and no second model.
        self.assertEqual(len(google.requests), 1)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        return str(caught.exception)

    def test_quota_stops_immediately_with_clear_message(self):
        message = self.run_failing(
            failure(429, "RESOURCE_EXHAUSTED", "Quota exceeded"), QuotaExceededError)
        self.assertIn("free-tier limit reached", message)
        self.assertIn("will not retry", message)

    def test_server_errors_are_not_retried(self):
        for code in (500, 503, 504):
            with self.subTest(code=code):
                self.run_failing(failure(code, "UNAVAILABLE", "busy"), ProviderError)

    def test_bad_key_and_missing_model(self):
        self.run_failing(failure(400, "INVALID_ARGUMENT", f"API key not valid: {KEY}"),
                         ProviderConfigError)
        self.run_failing(failure(403, "PERMISSION_DENIED", "denied"), ProviderConfigError)
        message = self.run_failing(failure(404, "NOT_FOUND", "gone"), ProviderConfigError)
        self.assertIn("will not fall back", message)

    def test_billing_error(self):
        message = self.run_failing(failure(402, "X", "payment required"), ProviderError)
        self.assertIn("only supports the free tier", message)

    def test_network_failure_is_not_retried(self):
        self.run_failing(httpx2.ConnectError("down"), ProviderError)

    def test_unfinished_blocked_and_invalid_answers(self):
        for response in (answer(finish="MAX_TOKENS"), answer(finish="SAFETY"),
                         answer("not json"), answer("[1]"), httpx2.Response(200, json={})):
            with self.subTest(body=response.content):
                self.run_failing(response, ProviderError)

    def test_reply_and_usage_are_kept_for_history(self):
        response = httpx2.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": "not json"}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 11, "totalTokenCount": 15}})
        with self.assertRaises(ProviderError) as caught:
            FakeGoogle(response).provider().generate_json("s", "p", {"type": "object"})
        self.assertEqual(caught.exception.raw_text, "not json")
        self.assertEqual(caught.exception.usage["prompt_token_count"], 11)

    def test_key_is_not_in_repr(self):
        self.assertNotIn(KEY, repr(FakeGoogle(answer()).provider()))
        self.assertNotIn(KEY, repr(Settings(gemini_api_key=KEY)))


class TestSettings(unittest.TestCase):

    def test_env_file_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            path.write_text('﻿# note\nGEMINI_API_KEY="from-file"\n'
                            "export GEMINI_FREE_TIER_CONFIRMED=yes\nOTHER=1\n", encoding="utf-8")
            settings = load_settings(path, {})
            self.assertEqual(settings.gemini_api_key, "from-file")
            self.assertTrue(settings.free_tier_confirmed)
            self.assertEqual(
                load_settings(path, {"GEMINI_API_KEY": "from-env"}).gemini_api_key, "from-env")

    def test_defaults_are_unconfirmed_and_empty(self):
        settings = load_settings(Path("/nonexistent/.env"), {})
        self.assertEqual((settings.gemini_api_key, settings.free_tier_confirmed), ("", False))


if __name__ == "__main__":
    unittest.main()
