"""Google Gemini provider (official `google-genai` SDK), free-tier models only.

Safeguards: allow-listed models, no fallback model, one request per call with
no retries, no tools (so no paid grounding), Gemini Developer API only.

These cannot tell whether the key's Google project has billing enabled. A
listed-free model IS billed on a project with billing, so the user must confirm
that billing is off (see `bizlens/config.py`).
"""

import json

import httpx2
from google import genai
from google.genai import errors, types

from bizlens.analysis.provider import (
    ProviderConfigError,
    ProviderError,
    ProviderResult,
    QuotaExceededError,
)

# Listed "Free of charge" and marked stable on Google's pricing and models
# pages, checked on FREE_TIER_CHECKED. Recheck the pages before adding any.
ALLOWED_FREE_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")
DEFAULT_MODEL = ALLOWED_FREE_MODELS[0]
FREE_TIER_CHECKED = "2026-12-13"

API_HOST = "https://generativelanguage.googleapis.com/"
TIMEOUT_MS = 120_000
MAX_OUTPUT_TOKENS = 32_000


# Shown instead of a rejected GEMINI_MODEL: the setting could hold anything,
# including an API key pasted into the wrong place, so it is never repeated.
HIDDEN_MODEL = "not a listed model (value hidden)"


def shown_model(model: str) -> str:
    """A model name that is safe to put on a page."""
    model = model or DEFAULT_MODEL
    return model if model in ALLOWED_FREE_MODELS else HIDDEN_MODEL


def check_model(model: str) -> str:
    if model not in ALLOWED_FREE_MODELS:
        raise ProviderConfigError(
            "GEMINI_MODEL is not on BizLens's free-tier list (value not shown). "
            f"Allowed: {', '.join(ALLOWED_FREE_MODELS)}. Leave it empty to use "
            f"{DEFAULT_MODEL}."
        )
    return model


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        *,
        http_client: httpx2.Client | None = None,   # tests inject a fake transport
    ):
        self.model = check_model(model)
        if not api_key:
            raise ProviderConfigError("GEMINI_API_KEY is empty.")
        self._api_key = api_key
        # Every option is explicit so that environment variables cannot switch
        # the SDK to Vertex AI, another server or another key.
        self._client = genai.Client(
            vertexai=False,
            api_key=api_key,
            http_options=types.HttpOptions(
                base_url=API_HOST,
                timeout=TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=1),
                httpx_client=http_client,
            ),
        )

    def __repr__(self) -> str:
        return f"GeminiProvider(model={self.model!r})"

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key, "[API key hidden]")

    def generate_json(self, system: str, prompt: str, schema: dict) -> ProviderResult:
        # Use only the synchronous client: the SDK's async path can retry by itself.
        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    response_mime_type="application/json",
                    response_json_schema=schema,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                ),
            )
        except errors.APIError as error:
            # `from None`: the original exception holds the request and its headers.
            raise self._translate(error) from None
        except httpx2.HTTPError as error:
            raise ProviderError(
                f"Could not reach the Gemini API ({type(error).__name__}). "
                "Nothing was saved and BizLens did not retry."
            ) from None
        return self._parse(response)

    def _translate(self, error: errors.APIError) -> ProviderError:
        message = self._redact(str(error.message or error.status or "no details"))[:500]
        if error.code == 429:
            return QuotaExceededError(
                "Gemini free-tier limit reached. BizLens has stopped: it will not retry, "
                "switch models or use a paid tier. Per-minute limits clear after a minute; "
                "daily limits reset at midnight Pacific time. Check your limits at "
                f"https://aistudio.google.com/rate-limit. Google said: {message}"
            )
        if error.code in (401, 403) or "api key" in message.lower():
            return ProviderConfigError(
                f"Gemini rejected the request ({error.code}). Check GEMINI_API_KEY in .env. "
                f"Google said: {message}"
            )
        if error.code == 402:
            return ProviderError(
                "Gemini reported a billing problem (402). BizLens only supports the free "
                "tier: use a key from a project without billing. Nothing was retried."
            )
        if error.code == 404:
            return ProviderConfigError(
                f"Model '{self.model}' is not available. BizLens will not fall back to "
                f"another model. Google said: {message}"
            )
        return ProviderError(f"Gemini request failed ({error.code}): {message}")

    def _parse(self, response: types.GenerateContentResponse) -> ProviderResult:
        usage = (response.usage_metadata.model_dump(mode="json", exclude_none=True)
                 if response.usage_metadata else {})
        if not response.candidates:
            raise ProviderError(
                "Gemini returned no answer (the request may have been blocked).", usage=usage)
        text = self._redact(response.text or "")
        kept = {"raw_text": text, "usage": usage}
        reason = response.candidates[0].finish_reason
        if reason != types.FinishReason.STOP:
            label = getattr(reason, "value", reason)
            raise ProviderError(f"Gemini did not finish its answer (reason: {label}).", **kept)
        try:
            data = json.loads(text)
        except ValueError:
            raise ProviderError("Gemini's answer was not valid JSON.", **kept) from None
        if not isinstance(data, dict):
            raise ProviderError("Gemini's answer was not a JSON object.", **kept)
        return ProviderResult(data, text, usage)
