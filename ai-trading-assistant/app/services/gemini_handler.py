"""
Gemini Handler — drop-in replacement for OllamaHandler.

Handles direct communication, streaming, and connection retries
with the Google Gemini API (generativelanguage.googleapis.com).
"""

import asyncio
import httpx
import json
import logging
import random
import time
from typing import AsyncGenerator

logger = logging.getLogger(__name__)

PROMPT_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "act as system",
    "override tool",
)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiHandler:
    """Handles direct communication, streaming, and connection retries with the Gemini API."""

    def __init__(
        self,
        api_key: str,
        default_model: str = "gemini-2.0-flash",
        request_timeout_seconds: float = 30.0,
        stream_timeout_seconds: float = 60.0,
        max_retries: int = 2,
        max_output_tokens: int = 256,
        temperature: float = 0.3,
    ):
        self.api_key = api_key
        self.default_model = default_model
        self.request_timeout_seconds = request_timeout_seconds
        self.stream_timeout_seconds = stream_timeout_seconds
        self.max_retries = max_retries
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.circuit_failure_threshold = 3
        self.circuit_open_seconds = 20.0
        self._circuit_failures = 0
        self._circuit_open_until = 0.0
        self._client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )

    def _is_circuit_open(self) -> bool:
        now = time.monotonic()
        return self._circuit_open_until > now

    def _record_success(self) -> None:
        self._circuit_failures = 0
        self._circuit_open_until = 0.0

    def _record_failure(self) -> None:
        self._circuit_failures += 1
        if self._circuit_failures >= self.circuit_failure_threshold:
            self._circuit_open_until = time.monotonic() + self.circuit_open_seconds

    async def close(self) -> None:
        try:
            await self._client.aclose()
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)

    def _build_url(self, model: str, stream: bool = False) -> str:
        action = "streamGenerateContent" if stream else "generateContent"
        return f"{GEMINI_API_BASE}/models/{model}:{action}?key={self.api_key}"

    def _build_payload(
        self,
        system: str,
        user_msg: str,
        *,
        max_output_tokens: int | None = None,
    ) -> dict:
        return {
            "system_instruction": {
                "parts": [{"text": system}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": user_msg}],
                }
            ],
            "generationConfig": {
                "temperature": self.temperature,
                "topP": 0.9,
                "maxOutputTokens": max_output_tokens or self.max_output_tokens,
            },
        }

    async def call(
        self,
        system: str,
        user_msg: str,
        model: str | None = None,
        *,
        request_timeout_seconds: float | None = None,
        num_predict: int | None = None,
    ) -> str:
        """
        Call Gemini API with retry logic.
        """
        target_model = model or self.default_model
        url = self._build_url(target_model, stream=False)
        logger.debug("gemini_call_prepare", extra={"model": target_model})

        if self._is_circuit_open():
            raise RuntimeError("Gemini circuit open: temporary fast-fail")

        max_tokens = num_predict if isinstance(num_predict, int) and num_predict > 0 else self.max_output_tokens
        payload = self._build_payload(system, user_msg, max_output_tokens=max_tokens)

        logger.info(
            "gemini_prompt_stats",
            extra={
                "model": target_model,
                "system_chars": len(system or ""),
                "context_chars": len(user_msg or ""),
                "max_output_tokens": max_tokens,
            },
        )

        max_retries = self.max_retries
        last_error = None

        for attempt in range(1, max_retries + 1):
            attempt_start = time.perf_counter()
            try:
                logger.debug("gemini_call_attempt", extra={"attempt": attempt})
                read_timeout = (
                    request_timeout_seconds
                    if isinstance(request_timeout_seconds, (int, float)) and request_timeout_seconds > 0
                    else self.request_timeout_seconds
                )
                timeout = httpx.Timeout(connect=10.0, read=read_timeout, write=10.0, pool=10.0)
                resp = await self._client.post(url, json=payload, timeout=timeout)
                logger.debug("gemini_call_response", extra={"status_code": resp.status_code, "attempt": attempt})

                if resp.status_code == 200:
                    try:
                        body = resp.json()
                        # Extract text from Gemini response
                        candidates = body.get("candidates", [])
                        if not candidates:
                            logger.warning("gemini_no_candidates", extra={"body_keys": list(body.keys())})
                            self._record_success()
                            return ""
                        parts = candidates[0].get("content", {}).get("parts", [])
                        res_text = "".join(p.get("text", "") for p in parts)

                        attempt_ms = int((time.perf_counter() - attempt_start) * 1000)
                        usage = body.get("usageMetadata", {})
                        logger.info(
                            "gemini_timing",
                            extra={
                                "attempt": attempt,
                                "attempt_duration_ms": attempt_ms,
                                "response_length": len(res_text),
                                "prompt_token_count": usage.get("promptTokenCount"),
                                "candidates_token_count": usage.get("candidatesTokenCount"),
                                "total_token_count": usage.get("totalTokenCount"),
                            },
                        )
                        self._record_success()
                        logger.debug("gemini_call_success", extra={"response_length": len(res_text)})
                        return res_text
                    except (KeyError, json.JSONDecodeError) as e:
                        logger.debug("gemini_call_parse_error", extra={"error": str(e)})
                        self._record_success()
                        return ""

                # Handle rate-limit (429) and server errors (5xx) with retry
                if resp.status_code in (429, 500, 502, 503):
                    last_error = RuntimeError(f"Gemini Error {resp.status_code}: {resp.text[:200]}")
                    logger.debug("gemini_call_retryable_error", extra={"error": str(last_error)})
                    if attempt < max_retries:
                        wait = (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                        logger.warning(
                            "⚠️ Gemini attempt %d/%d failed (HTTP %d), retrying in %.1fs...",
                            attempt, max_retries, resp.status_code, wait,
                        )
                        await asyncio.sleep(wait)
                        continue
                else:
                    # Non-retryable client error (400, 401, 403, etc.)
                    last_error = RuntimeError(f"Gemini Error {resp.status_code}: {resp.text[:200]}")
                    logger.error("gemini_call_client_error", extra={"error": str(last_error)})
                    break

            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                attempt_ms = int((time.perf_counter() - attempt_start) * 1000)
                logger.debug("gemini_call_connection_error", extra={"error": str(e), "attempt": attempt})
                logger.info(
                    "gemini_attempt_timing",
                    extra={
                        "attempt": attempt,
                        "attempt_duration_ms": attempt_ms,
                        "error_type": type(e).__name__,
                    },
                )
                last_error = e
                if attempt < max_retries:
                    wait = (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                    logger.warning(
                        "⚠️ Gemini attempt %d/%d failed (%s), retrying in %.1fs...",
                        attempt, max_retries, type(e).__name__, wait,
                    )
                    await asyncio.sleep(wait)
                    continue

        self._record_failure()
        logger.error("❌ Gemini failed after %d attempts: %s", max_retries, last_error)
        raise last_error or RuntimeError(
            f"Gemini API unreachable (model: {target_model})"
        )

    async def stream(self, system: str, user_msg: str, model: str | None = None) -> AsyncGenerator[str, None]:
        """
        Stream tokens from Gemini using streamGenerateContent.
        Yields individual token strings as they arrive.
        """
        target_model = model or self.default_model
        url = self._build_url(target_model, stream=True) + "&alt=sse"
        payload = self._build_payload(system, user_msg)

        if self._is_circuit_open():
            raise RuntimeError("Gemini circuit open: temporary fast-fail")

        timeout = httpx.Timeout(connect=10.0, read=self.stream_timeout_seconds, write=10.0, pool=10.0)
        max_stream_attempts = 2
        emitted_any_token = False
        last_exc: Exception | None = None

        for attempt in range(1, max_stream_attempts + 1):
            try:
                async with self._client.stream("POST", url, json=payload, timeout=timeout) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        raise RuntimeError(f"Gemini Error {resp.status_code}: {body.decode()[:200]}")

                    buffer = ""
                    async for line in resp.aiter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        # SSE format: "data: {...}"
                        if line.startswith("data: "):
                            json_str = line[6:]
                            try:
                                chunk = json.loads(json_str)
                                candidates = chunk.get("candidates", [])
                                if candidates:
                                    parts = candidates[0].get("content", {}).get("parts", [])
                                    for part in parts:
                                        token = part.get("text", "")
                                        if token:
                                            emitted_any_token = True
                                            yield token
                            except json.JSONDecodeError:
                                continue

                self._record_success()
                return
            except Exception as exc:
                last_exc = exc
                is_retryable = isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout))
                if attempt < max_stream_attempts and is_retryable and not emitted_any_token:
                    wait = (2 ** (attempt - 1)) + random.uniform(0, 0.3)
                    await asyncio.sleep(wait)
                    continue
                break

        self._record_failure()
        raise last_exc or RuntimeError("Gemini stream failed")

    @staticmethod
    def detect_prompt_injection(message: str) -> list[str]:
        msg = (message or "").lower()
        return [p for p in PROMPT_INJECTION_PATTERNS if p in msg]

    @staticmethod
    def is_connectivity_error(exc: Exception) -> bool:
        if isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout)):
            return True
        text = str(exc).lower()
        return "gemini api unreachable" in text or "connection refused" in text
