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


def _ns_to_ms(value: object) -> int | None:
    """Convert Ollama nanosecond metrics to milliseconds."""
    if isinstance(value, (int, float)):
        return int(value / 1_000_000)
    return None

class OllamaHandler:
    """Handles direct communication, streaming, and connection retries with a local Ollama instance."""
    
    def __init__(
        self,
        ollama_url: str,
        default_model: str,
        request_timeout_seconds: float = 30.0,
        stream_timeout_seconds: float = 60.0,
        max_retries: int = 2,
        num_predict: int = 256,
        num_ctx: int = 4096,
    ):
        self.ollama_url = ollama_url
        self.default_model = default_model
        self.request_timeout_seconds = request_timeout_seconds
        self.stream_timeout_seconds = stream_timeout_seconds
        self.max_retries = max_retries
        self.num_predict = num_predict
        self.num_ctx = num_ctx

    async def call(self, system: str, user_msg: str, model: str | None = None) -> str:
        """
        Call local Ollama API with retry logic.
        """
        url = f"{self.ollama_url}/api/generate"
        target_model = model or self.default_model
        logger.debug("ollama_call_prepare", extra={"url": url, "model": target_model})
        prompt = f"{system}\n\n{user_msg}"
        
        payload = {
            "model": target_model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.3,
                "num_predict": self.num_predict,
                "num_ctx": self.num_ctx,
                "top_p": 0.9,
                "repeat_penalty": 1.1,
            }
        }
        logger.info(
            "ollama_prompt_stats",
            extra={
                "model": target_model,
                "system_chars": len(system or ""),
                "context_chars": len(user_msg or ""),
                "prompt_chars": len(prompt),
                "num_predict": payload["options"]["num_predict"],
            },
        )
        if len(prompt) > 10000:
            logger.warning(
                "ollama_prompt_large",
                extra={
                    "model": target_model,
                    "prompt_chars": len(prompt),
                    "system_chars": len(system or ""),
                    "context_chars": len(user_msg or ""),
                },
            )

        max_retries = self.max_retries
        last_error = None

        for attempt in range(1, max_retries + 1):
            attempt_start = time.perf_counter()
            try:
                logger.debug("ollama_call_attempt", extra={"attempt": attempt, "url": url})
                timeout = httpx.Timeout(connect=5.0, read=self.request_timeout_seconds, write=10.0, pool=5.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(url, json=payload)
                    logger.debug("ollama_call_response", extra={"status_code": resp.status_code, "attempt": attempt})
                    if resp.status_code == 200:
                        try:
                            body = resp.json()
                            res_text = body["response"]
                            attempt_ms = int((time.perf_counter() - attempt_start) * 1000)
                            logger.info(
                                "ollama_timing",
                                extra={
                                    "attempt": attempt,
                                    "attempt_duration_ms": attempt_ms,
                                    "response_length": len(res_text),
                                    "prompt_eval_count": body.get("prompt_eval_count"),
                                    "eval_count": body.get("eval_count"),
                                    "total_duration_ms": _ns_to_ms(body.get("total_duration")),
                                    "load_duration_ms": _ns_to_ms(body.get("load_duration")),
                                    "prompt_eval_duration_ms": _ns_to_ms(body.get("prompt_eval_duration")),
                                    "eval_duration_ms": _ns_to_ms(body.get("eval_duration")),
                                },
                            )
                            logger.debug("ollama_call_success", extra={"response_length": len(res_text)})
                            return res_text
                        except (KeyError, json.JSONDecodeError) as e:
                            logger.debug("ollama_call_parse_error", extra={"error": str(e)})
                            return ""
                    
                    last_error = RuntimeError(f"Ollama Error {resp.status_code}: {resp.text}")
                    logger.debug("ollama_call_server_error", extra={"error": str(last_error)})

            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                attempt_ms = int((time.perf_counter() - attempt_start) * 1000)
                logger.debug("ollama_call_connection_error", extra={"error": str(e), "attempt": attempt})
                logger.info(
                    "ollama_attempt_timing",
                    extra={
                        "attempt": attempt,
                        "attempt_duration_ms": attempt_ms,
                        "error_type": type(e).__name__,
                    },
                )
                last_error = e
                if attempt < max_retries:
                    wait = (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                    logger.warning("⚠️ Ollama attempt %d/%d failed (%s), retrying in %.1fs...", attempt, max_retries, type(e).__name__, wait)
                    import asyncio
                    await asyncio.sleep(wait)
                    continue

            # Non-retryable server error
            if last_error and not isinstance(last_error, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout)):
                break

        logger.error("❌ Ollama failed after %d attempts: %s", max_retries, last_error)
        raise last_error or RuntimeError(
            f"Ollama offline or unreachable at {self.ollama_url} (model: {target_model})"
        )

    async def stream(self, system: str, user_msg: str, model: str | None = None) -> AsyncGenerator[str, None]:
        """
        Stream tokens from Ollama using stream=True (NDJSON).
        Yields individual token strings as they arrive.
        """
        url = f"{self.ollama_url}/api/generate"
        target_model = model or self.default_model
        payload = {
            "model": target_model,
            "prompt": f"{system}\n\n{user_msg}",
            "stream": True,
            "options": {
                "temperature": 0.3,
                "num_predict": self.num_predict,
                "num_ctx": self.num_ctx,
                "top_p": 0.9,
                "repeat_penalty": 1.1,
            },
        }
        timeout = httpx.Timeout(connect=5.0, read=self.stream_timeout_seconds, write=10.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, json=payload) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    raise RuntimeError(f"Ollama Error {resp.status_code}: {body.decode()[:200]}")
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                        token = chunk.get("response", "")
                        if token:
                            yield token
                        if chunk.get("done", False):
                            return
                    except json.JSONDecodeError:
                        continue

    @staticmethod
    def detect_prompt_injection(message: str) -> list[str]:
        msg = (message or "").lower()
        return [p for p in PROMPT_INJECTION_PATTERNS if p in msg]

    @staticmethod
    def is_connectivity_error(exc: Exception) -> bool:
        if isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout)):
            return True
        text = str(exc).lower()
        return "ollama offline or unreachable" in text or "connection refused" in text
