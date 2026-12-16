import json
import re
import time
from typing import Any, Dict, Generator, Optional, Union

import httpx
import requests

from news_collector.infrastructure.llm.errors import (  # noqa: F401  (re-export)
    RateLimitError,
)
from news_collector.infrastructure.llm.rate_limiter import (
    LLMRateLimiter,
    exponential_backoff,
    parse_retry_after,
    redact_message,
)
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("infrastructure.llm.gemini_provider")


class GeminiProvider:
    """
    Unified client for Google AI Studio (Gemini) API.
    Provides identical interface to OllamaProvider.

    Rate-limit aware:
    - Integrates with LLMRateLimiter for concurrency control.
    - Distinguishes 429 from other errors; feeds circuit breaker.
    - Never logs the API key.
    """

    @property
    def _breaker_key(self) -> str:
        """Identity of this provider's own circuit breaker (never shared)."""
        return str("gemini")

    _VALID_THINKING_LEVELS = ("MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH")

    def __init__(
        self,
        api_key: str,
        model: Optional[str] = None,
        timeout: int = 300,
        max_retries: int = 3,
        thinking_level: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ):
        self.api_key = api_key
        self.model = (self._safe_model_name(model) if model else None) or (
            "gemini-2.5-flash"
        )
        self.timeout = timeout
        self.max_retries = max_retries
        self.thinking_level = self._normalize_thinking_level(thinking_level)
        self.max_tokens = (
            int(max_tokens)
            if isinstance(max_tokens, int)
            and not isinstance(max_tokens, bool)
            and max_tokens > 0
            else None
        )

        self._base_api_url = "https://generativelanguage.googleapis.com/v1beta"
        self.async_client = httpx.AsyncClient(timeout=timeout)

    async def close(self):
        await self.async_client.aclose()

    # ---- URL & auth helpers (key travels via header, never URL query string) ----

    def _auth_headers(self) -> Dict[str, str]:
        return {"x-goog-api-key": self.api_key}

    def _endpoint_url(self, model: str, endpoint: str = "generateContent") -> str:
        return f"{self._base_api_url}/models/{model}:{endpoint}"

    @staticmethod
    def _safe_model_name(model: str) -> str | None:
        """Accept only Gemini-family names (Ollama-style tags stripped).

        The chain forwards the caller's model override to every provider; a name
        that belongs to another provider ("nvidia/nemotron-...", "qwen3-next:80b-a3b-instruct-q4_K_M") would
        404 here, so anything that is not Gemini/Gemma falls back to ``self.model``.
        """
        name = model.lower().removeprefix("models/")
        if not name.startswith(("gemini", "gemma")):
            return None  # caller should fall back to self.model
        return model.split(":")[0] if ":" in model else model

    def _resolve_model(self, model: Optional[str]) -> str:
        if model:
            safe = self._safe_model_name(model)
            if safe:
                return safe
        safe = self._safe_model_name(self.model)
        return safe or self.model

    @classmethod
    def _normalize_thinking_level(cls, level: Optional[str]) -> Optional[str]:
        if not isinstance(level, str):
            return None
        normalized = level.strip().upper()
        if not normalized:
            return None
        if normalized not in cls._VALID_THINKING_LEVELS:
            raise ValueError(
                f"Invalid thinking_level '{level}'. Expected one of "
                + ", ".join(cls._VALID_THINKING_LEVELS)
            )
        return normalized

    @staticmethod
    def _supports_thinking(model: str) -> bool:
        name = model.lower().removeprefix("models/")
        return not name.startswith("gemma")

    @staticmethod
    def _extract_parts_text(parts: Any) -> str:
        if not isinstance(parts, list):
            return ""
        chunks = [
            str(part.get("text", ""))
            for part in parts
            if isinstance(part, dict) and not part.get("thought") and part.get("text")
        ]
        return "".join(chunks)

    @staticmethod
    def _supports_system_instruction(model: str) -> bool:
        """Gemma models reject Gemini's native systemInstruction field."""
        name = model.lower().removeprefix("models/")
        return not name.startswith("gemma")

    def _prepare_payload(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        model: Optional[str] = None,
        thinking_level: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Dict[str, Any]:
        resolved_model = self._resolve_model(model)
        use_native_system = bool(system) and self._supports_system_instruction(
            resolved_model
        )

        contents = []
        if system and not use_native_system:
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {"text": f"System Instruction: {system}\n\nUser: {prompt}"}
                    ],
                }
            )
        else:
            contents.append({"role": "user", "parts": [{"text": prompt}]})

        generation_config: Dict[str, Any] = {}
        if json_mode:
            generation_config["responseMimeType"] = "application/json"

        effective_max_tokens = max_tokens if max_tokens is not None else self.max_tokens
        if (
            isinstance(effective_max_tokens, int)
            and not isinstance(effective_max_tokens, bool)
            and effective_max_tokens > 0
        ):
            generation_config["maxOutputTokens"] = effective_max_tokens

        effective_level = (
            self._normalize_thinking_level(thinking_level) or self.thinking_level
        )
        if effective_level and self._supports_thinking(resolved_model):
            generation_config["thinkingConfig"] = {"thinkingLevel": effective_level}

        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": generation_config,
        }
        if use_native_system and system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        return payload

    # ---- Retry helpers ----

    @staticmethod
    def _backoff_delay(
        attempt: int, base: float = 2.0, cap: float = 30.0, jitter: float = 2.0
    ) -> float:
        return exponential_backoff(attempt, base=base, cap=cap, jitter=jitter)

    @staticmethod
    def _is_non_retryable_4xx(exc: BaseException) -> bool:
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
        return isinstance(status, int) and status in (400, 401, 403, 404, 422)

    @staticmethod
    def _is_429(exc: BaseException) -> bool:
        return (
            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
        ) or (
            isinstance(exc, requests.HTTPError)
            and exc.response is not None
            and exc.response.status_code == 429
        )

    @staticmethod
    def _get_retry_after_from_exc(exc: BaseException) -> Optional[float]:
        resp = getattr(exc, "response", None)
        if resp is None:
            return None
        header = None
        if isinstance(resp, httpx.Response):
            header = resp.headers.get("retry-after")
        elif isinstance(resp, requests.Response):
            header = resp.headers.get("Retry-After")
        return parse_retry_after(header)

    # ---- ASYNC API ----

    async def generate_async(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
        thinking_level: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Union[str, Dict[str, Any]]:

        use_model = self._resolve_model(model)
        use_timeout = timeout or self.timeout
        payload = self._prepare_payload(
            prompt,
            system,
            json_mode,
            model=use_model,
            thinking_level=thinking_level,
            max_tokens=max_tokens,
        )
        url = self._endpoint_url(use_model)

        limiter = LLMRateLimiter.get_instance()
        breaker = limiter.breaker_for(self._breaker_key)

        for attempt_num in range(1, self.max_retries + 1):
            acquired = await limiter.acquire_async(breaker)
            if not acquired:
                raise RateLimitError("LLM circuit breaker is open — skipping request")

            try:
                logger.debug(
                    "Sending async prompt to Gemini ({}) (timeout={}s, attempt={}/{})",
                    use_model,
                    use_timeout,
                    attempt_num,
                    self.max_retries,
                )
                start = time.time()
                response = await self.async_client.post(
                    url,
                    headers=self._auth_headers(),
                    json=payload,
                    timeout=use_timeout,
                )
                response.raise_for_status()

                data = response.json()
                text = ""
                if "candidates" in data and len(data["candidates"]) > 0:
                    candidate = data["candidates"][0]
                    parts = candidate.get("content", {}).get("parts", [])
                    text = self._extract_parts_text(parts)
                    self._log_truncation_if_max_tokens(
                        candidate,
                        data,
                        model=use_model,
                        max_tokens=payload.get("generationConfig", {}).get(
                            "maxOutputTokens"
                        ),
                    )

                logger.debug("Async Gemini complete in {:.2f}s", time.time() - start)

                breaker.record_success()

                if json_mode:
                    return self._extract_json(text)
                return text

            except (httpx.RequestError, httpx.HTTPStatusError) as e:
                safe_msg = redact_message(str(e))
                is_rate_limit = self._is_429(e)

                if is_rate_limit:
                    retry_after = self._get_retry_after_from_exc(e)
                    breaker.record_rate_limit(retry_after)
                    logger.warning(
                        "Gemini 429 (attempt {}/{}): {}",
                        attempt_num,
                        self.max_retries,
                        safe_msg,
                    )
                    if attempt_num < self.max_retries and not breaker.is_open:
                        delay = retry_after or self._backoff_delay(attempt_num)
                        await __import__("asyncio").sleep(delay)
                        continue
                    raise RateLimitError(safe_msg, retry_after=retry_after) from e
                else:
                    breaker.record_error()
                    logger.error(
                        "Async Gemini error (attempt {}/{}): {}",
                        attempt_num,
                        self.max_retries,
                        safe_msg,
                    )
                    if self._is_non_retryable_4xx(e):
                        raise
                    if attempt_num < self.max_retries:
                        delay = self._backoff_delay(attempt_num)
                        await __import__("asyncio").sleep(delay)
                        continue
                    raise
            finally:
                limiter.release_async()

        raise RuntimeError("Async retry loop exited without producing a response")

    # ---- SYNC API ----

    def generate_sync(  # noqa: C901
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        stream: bool = False,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
        log_errors_as_warning: bool = False,
        thinking_level: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Union[str, Dict[str, Any], Generator[str, None, None]]:

        use_model = self._resolve_model(model)
        use_timeout = timeout or self.timeout
        payload = self._prepare_payload(
            prompt,
            system,
            json_mode,
            model=use_model,
            thinking_level=thinking_level,
            max_tokens=max_tokens,
        )

        endpoint = "streamGenerateContent" if stream else "generateContent"
        url = self._endpoint_url(use_model, endpoint)
        if stream:
            url += "?alt=sse"

        from news_collector.config import settings

        if not settings.LLM_SYSTEM_AVAILABLE:
            raise ValueError("LLM System is marked as unavailable (Disabled).")

        limiter = LLMRateLimiter.get_instance()
        breaker = limiter.breaker_for(self._breaker_key)

        for attempt_num in range(1, self.max_retries + 1):
            acquired = limiter.acquire_sync(breaker)
            if not acquired:
                raise RateLimitError("LLM circuit breaker is open — skipping request")

            try:
                logger.debug(
                    "Sending sync prompt to Gemini ({}) (timeout={}s, attempt={}/{})",
                    use_model,
                    use_timeout,
                    attempt_num,
                    self.max_retries,
                )
                response = requests.post(
                    url,
                    headers=self._auth_headers(),
                    json=payload,
                    stream=stream,
                    timeout=use_timeout,
                )
                response.raise_for_status()

                if stream:
                    return self._stream_generator(response)

                data = response.json()
                text = ""
                if "candidates" in data and len(data["candidates"]) > 0:
                    candidate = data["candidates"][0]
                    parts = candidate.get("content", {}).get("parts", [])
                    text = self._extract_parts_text(parts)
                    self._log_truncation_if_max_tokens(
                        candidate,
                        data,
                        model=use_model,
                        max_tokens=payload.get("generationConfig", {}).get(
                            "maxOutputTokens"
                        ),
                    )

                breaker.record_success()

                if json_mode:
                    return self._extract_json(text)
                return text

            except requests.RequestException as e:
                safe_msg = redact_message(str(e))
                is_rate_limit = self._is_429(e)

                if is_rate_limit:
                    retry_after = self._get_retry_after_from_exc(e)
                    breaker.record_rate_limit(retry_after)
                    log_fn = logger.warning
                else:
                    breaker.record_error()
                    log_fn = logger.warning if log_errors_as_warning else logger.error

                log_fn(
                    "Sync Gemini {} (attempt {}/{}): {}",
                    "429" if is_rate_limit else "error",
                    attempt_num,
                    self.max_retries,
                    safe_msg,
                )

                if is_rate_limit and breaker.is_open:
                    raise RateLimitError(safe_msg, retry_after=retry_after) from e

                if not is_rate_limit and self._is_non_retryable_4xx(e):
                    raise

                if attempt_num < self.max_retries:
                    if is_rate_limit:
                        delay = retry_after or self._backoff_delay(attempt_num)
                    else:
                        delay = self._backoff_delay(attempt_num)
                    time.sleep(delay)
                    continue
                raise
            finally:
                limiter.release_sync()

        raise RuntimeError("Retry loop exited without producing a response")

    def check_health(self, timeout_seconds: float = 5.0) -> tuple[bool, str]:
        url = f"{self._base_api_url}/models/{self.model}"
        try:
            response = requests.get(
                url, headers=self._auth_headers(), timeout=timeout_seconds
            )
            if response.status_code == 200:
                return True, "ok"
            return False, f"http_{response.status_code}"
        except requests.RequestException as exc:
            return False, redact_message(str(exc))

    def _stream_generator(
        self, response: requests.Response
    ) -> Generator[str, None, None]:
        for line in response.iter_lines():
            line_str = line.decode("utf-8")
            if line_str.startswith("data: "):
                data_str = line_str[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    if "candidates" in data and len(data["candidates"]) > 0:
                        parts = (
                            data["candidates"][0].get("content", {}).get("parts", [])
                        )
                        chunk = self._extract_parts_text(parts)
                        if chunk:
                            yield chunk
                except json.JSONDecodeError:
                    continue

    # --- HELPERS ---

    @staticmethod
    def _log_truncation_if_max_tokens(
        candidate: Dict[str, Any],
        data: Dict[str, Any],
        *,
        model: str,
        max_tokens: Any,
    ) -> None:
        if candidate.get("finishReason") != "MAX_TOKENS":
            return
        usage = data.get("usageMetadata") or {}
        logger.warning(
            "Gemini response hit MAX_TOKENS (model={}, maxOutputTokens={}, "
            "thoughtsTokenCount={}, candidatesTokenCount={}, totalTokenCount={})",
            model,
            max_tokens,
            usage.get("thoughtsTokenCount"),
            usage.get("candidatesTokenCount"),
            usage.get("totalTokenCount"),
        )

    @staticmethod
    def _try_parse_json_dict(candidate: str) -> tuple[bool, Dict[str, Any]]:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return False, {}
        if isinstance(parsed, dict):
            return True, {str(key): value for key, value in parsed.items()}
        return True, {}

    @staticmethod
    def _extract_braced_segment(text: str) -> Optional[str]:
        start_idx = text.find("{")
        if start_idx == -1:
            return None
        nesting = 0
        for i, char in enumerate(text[start_idx:], start=start_idx):
            if char == "{":
                nesting += 1
            elif char == "}":
                nesting -= 1
            if nesting == 0:
                return text[start_idx : i + 1]
        return None

    def _extract_json(self, text: str) -> Dict[str, Any]:
        """Robust JSON extraction from mixed text."""
        text = text.strip()
        parsed_ok, parsed_json = self._try_parse_json_dict(text)
        if parsed_ok:
            return parsed_json
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            parsed_ok, parsed_json = self._try_parse_json_dict(match.group(0))
            if parsed_ok:
                return parsed_json
        bracket_segment = self._extract_braced_segment(text)
        if bracket_segment:
            parsed_ok, parsed_json = self._try_parse_json_dict(bracket_segment)
            if parsed_ok:
                return parsed_json
        logger.warning("Failed to extract JSON from: {}...", text[:100])
        return {}
