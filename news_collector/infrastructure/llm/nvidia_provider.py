"""
NVIDIA NIM Provider — OpenAI-compatible API.

Provides the same interface as OllamaProvider and GeminiProvider so the
factory can swap providers transparently.

Rate-limit aware:
- Integrates with LLMRateLimiter for concurrency control.
- Distinguishes 429 from other errors; feeds circuit breaker.
- Never logs the API key.
"""

import json
import re
import threading
import time
from collections import deque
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

logger = get_logger().create_module_logger("infrastructure.llm.nvidia_provider")

_NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
_CHAT_COMPLETIONS_PATH = "/chat/completions"

# Model names that belong to Ollama (local) and must be replaced by the
# configured NVIDIA model when the NVIDIA provider is active.
_OLLAMA_MODEL_INDICATORS = ("llama", "qwen", "mistral", "phi", "gemma", "deepseek")


class _LabeledLogger:
    """Module logger proxy that renders the provider label in messages.

    Messages are written for "NVIDIA NIM"; OpenAI-compatible subclasses reuse
    them verbatim with their own label. The module-level ``logger`` is looked
    up at call time so tests that patch it keep working.
    """

    _DEFAULT_LABEL = "NVIDIA NIM"

    def __init__(self, label: str) -> None:
        self._label = label

    def __getattr__(self, level: str):
        emit = getattr(logger, level)
        if self._label == self._DEFAULT_LABEL:
            return emit

        def _emit(message: str, *args, **kwargs):
            return emit(
                message.replace(self._DEFAULT_LABEL, self._label), *args, **kwargs
            )

        return _emit


class ProviderDegradedError(RuntimeError):
    """Raised when the provider is inside a degradation window and skipped."""


class _DegradationState:
    """Shared degradation state for one (base_url, model) NVIDIA endpoint.

    Multiple NvidiaProvider instances constructed for the same endpoint
    (PreScorer, CognitiveScorer, Classifier, Council, Auditor, AIEditor each
    build their own via get_provider()) share one of these so degradation
    discovered by one caller is immediately visible to the others.
    """

    def __init__(self, window_size: int) -> None:
        self.lock = threading.Lock()
        self.recent_outcomes: "deque[bool]" = deque(maxlen=window_size)
        self.degraded_until: float = 0.0
        self.degraded_announced: bool = False


_DEGRADATION_REGISTRY: Dict[str, _DegradationState] = {}
_REGISTRY_LOCK = threading.Lock()


def _get_degradation_state(key: str, window_size: int) -> _DegradationState:
    """Return the shared degradation state for an endpoint key.

    Note: if the same (base_url, model) is ever constructed first with
    different window/cooldown values, the first instance wins and later
    instances silently reuse its window size (none of the current callers do
    this — all read from the same global cfg.nvidia).
    """
    with _REGISTRY_LOCK:
        state = _DEGRADATION_REGISTRY.get(key)
        if state is None:
            state = _DegradationState(window_size)
            _DEGRADATION_REGISTRY[key] = state
        return state


class NvidiaProvider:
    """
    Unified client for the NVIDIA NIM API (OpenAI-compatible).

    Features:
    - Sync & Async methods (same interface as GeminiProvider / OllamaProvider)
    - Robust JSON extraction
    - Streaming support (SSE)
    - Configurable timeouts & retries
    - Rate-limiter integration (concurrency + circuit breaker)
    - API key is never emitted to logs
    """

    # Human-readable provider name used in log messages (overridden by
    # OpenAI-compatible subclasses).
    _label: str = "NVIDIA NIM"
    # When True a 429 is raised immediately instead of sleeping through
    # Retry-After: inside a provider chain, failing over is faster.
    _fail_fast_on_429: bool = False

    @property
    def _breaker_key(self) -> str:
        """Identity of this provider's own circuit breaker (never shared)."""
        return str(self.base_url)

    def __init__(
        self,
        api_key: str,
        model: Optional[str] = None,
        base_url: str = _NVIDIA_BASE_URL,
        timeout: int = 300,
        max_retries: int = 3,
        max_tokens: int = 4096,
        degraded_failure_threshold: int = 2,
        degraded_cooldown_seconds: float = 300.0,
        degraded_probe_timeout_seconds: float = 5.0,
        degraded_window_size: int = 5,
        slow_response_seconds: Optional[float] = None,
        extra_body: Optional[Dict[str, Any]] = None,
    ):
        self.api_key = api_key
        if isinstance(extra_body, dict) and extra_body:
            self.extra_body = dict(extra_body)
        elif not hasattr(self, "extra_body"):  # subclasses set it before super()
            self.extra_body = {}
        self._log = _LabeledLogger(self._label)
        self.model = model or "qwen/qwen3-next-80b-a3b-instruct"
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.degraded_failure_threshold = degraded_failure_threshold
        self.degraded_cooldown_seconds = degraded_cooldown_seconds
        self.degraded_probe_timeout_seconds = degraded_probe_timeout_seconds
        # Coerce to a positive int so a non-int value from a mocked/false
        # config (e.g. a MagicMock flowing through get_provider in tests)
        # cannot crash deque(maxlen=...) below.
        self.degraded_window_size = (
            degraded_window_size
            if isinstance(degraded_window_size, int) and degraded_window_size > 0
            else 5
        )
        # Coerce to a positive float; a non-numeric value from a mocked/false
        # config (e.g. a MagicMock flowing through get_provider in tests)
        # disables latency-based degradation instead of crashing comparisons.
        self.slow_response_seconds = (
            slow_response_seconds
            if isinstance(slow_response_seconds, (int, float))
            and slow_response_seconds > 0
            else None
        )

        self._endpoint_url = f"{self.base_url}{_CHAT_COMPLETIONS_PATH}"
        self._async_client: Optional[httpx.AsyncClient] = None
        self._state = _get_degradation_state(
            f"{self.base_url}|{self.model}", self.degraded_window_size
        )

    @property
    def async_client(self) -> httpx.AsyncClient:
        if self._async_client is None or getattr(
            self._async_client, "is_closed", False
        ):
            self._async_client = httpx.AsyncClient(timeout=self.timeout)
        return self._async_client

    @async_client.setter
    def async_client(self, value: Optional[httpx.AsyncClient]) -> None:
        self._async_client = value

    async def close(self) -> None:
        if self._async_client is not None:
            await self._async_client.aclose()
            self._async_client = None

    # ---- Model helpers ----

    def _resolve_model(self, model: Optional[str]) -> str:
        """
        Return the NVIDIA model to use.

        If the caller passes an Ollama-style model (e.g. ``qwen2.5:32b``) or
        any model that clearly targets a local backend, fall back to
        ``self.model`` so the NVIDIA endpoint always receives a valid model ID.
        """
        if model:
            # org/model-slug format (contains '/' but no ':') signals a cloud API model
            # such as "qwen/qwen3-next-80b-a3b-instruct" or "meta/llama-3.1-70b-instruct".
            # Pass these through unchanged; they are already valid NVIDIA NIM identifiers.
            if "/" in model and ":" not in model:
                return model
            # Ollama model tag format (name:tag) or known local model name -> replace
            lower = model.lower()
            is_ollama_local = any(ind in lower for ind in _OLLAMA_MODEL_INDICATORS)
            has_ollama_tag = ":" in model  # e.g. "qwen2.5:32b"
            if is_ollama_local or has_ollama_tag:
                return self.model
            return model
        return self.model

    def list_models(self) -> list[str]:
        """
        Returns the list of models available through this NVIDIA NIM instance.
        At minimum returns the configured model; attempts to query the /models
        endpoint for the full catalog.
        """
        models_url = f"{self.base_url}/models"
        try:
            resp = requests.get(
                models_url,
                headers=self._auth_headers(),
                timeout=5,
            )
            if resp.status_code == 200:
                data = resp.json()
                names = [m.get("id") for m in data.get("data", []) if m.get("id")]
                if names:
                    return names
        except Exception as exc:  # noqa: BLE001
            self._log.debug("Could not fetch NVIDIA model list: {}", exc)
        return [self.model]

    # ---- Request helpers ----

    def _auth_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def _prepare_payload(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        stream: bool = False,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload: Dict[str, Any] = {
            "model": self._resolve_model(model),
            "messages": messages,
            "max_tokens": self.max_tokens,
            "stream": stream,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        for key, value in self.extra_body.items():
            # Provider-specific knobs only: the request skeleton stays ours.
            payload.setdefault(key, value)
        return payload

    # ---- Retry helpers ----

    @staticmethod
    def _backoff_delay(
        attempt: int, base: float = 2.0, cap: float = 30.0, jitter: float = 2.0
    ) -> float:
        return exponential_backoff(attempt, base=base, cap=cap, jitter=jitter)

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

    @staticmethod
    def _should_retry(exc: BaseException) -> bool:
        """Whether a failure is transient and worth a retry attempt.

        Deterministic client errors (any 4xx other than 429, e.g. 410 Gone
        entitlement failures or 403) fail fast instead of burning backoff
        retries. Network-level errors, timeouts, 429, and 5xx remain
        retryable.

        Order matters: httpx.HTTPStatusError subclasses httpx.RequestError and
        requests.HTTPError subclasses requests.RequestException, so the
        status-carrying types must be inspected first.
        """
        if isinstance(exc, httpx.HTTPStatusError):
            status = exc.response.status_code
            return status == 429 or status >= 500
        if isinstance(exc, httpx.RequestError):
            return True
        if isinstance(exc, requests.HTTPError):
            resp = exc.response
            if resp is None:
                return True
            status = resp.status_code
            return status == 429 or status >= 500
        if isinstance(exc, requests.RequestException):
            return True
        return isinstance(exc, TimeoutError)

    # ---- Response helpers ----

    @staticmethod
    def _strip_think_tags(text: str) -> str:
        """Strip <think>...</think> blocks from text.

        Some serving frameworks (SGLang, vLLM) embed reasoning traces inside
        <think>...</think> tags within the content field.  The primary
        mechanism to prevent thinking-trace pollution is to never promote
        reasoning_content to content; this handles the secondary case where
        thinking appears as inline XML tags inside content itself.
        """
        return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)

    @staticmethod
    def _extract_text(data: Dict[str, Any]) -> str:
        choices = data.get("choices", [])
        if not choices:
            return ""
        message = choices[0].get("message", {})
        text = message.get("content", "") or ""
        return NvidiaProvider._strip_think_tags(text)

    @staticmethod
    def _try_parse_json_dict(candidate: str) -> tuple[bool, Dict[str, Any]]:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return False, {}
        if isinstance(parsed, dict):
            return True, {str(k): v for k, v in parsed.items()}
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
        ok, parsed = self._try_parse_json_dict(text)
        if ok:
            return parsed
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            ok, parsed = self._try_parse_json_dict(match.group(0))
            if ok:
                return parsed
        segment = self._extract_braced_segment(text)
        if segment:
            ok, parsed = self._try_parse_json_dict(segment)
            if ok:
                return parsed
        self._log.warning(
            "Failed to extract JSON from NVIDIA response: {}...", text[:100]
        )
        return {}

    # ---- ASYNC API ----

    async def generate_async(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> Union[str, Dict[str, Any]]:
        use_timeout = timeout or self.timeout
        payload = self._prepare_payload(
            prompt, system, json_mode, stream=False, model=model
        )
        use_model = payload["model"]

        self._fail_fast_if_degraded()

        limiter = LLMRateLimiter.get_instance()
        breaker = limiter.breaker_for(self._breaker_key)

        for attempt_num in range(1, self.max_retries + 1):
            acquired = await limiter.acquire_async(breaker)
            if not acquired:
                raise RateLimitError("LLM circuit breaker is open — skipping request")

            try:
                self._log.debug(
                    "Sending async prompt to NVIDIA NIM ({}) (timeout={}s, attempt={}/{})",
                    use_model,
                    use_timeout,
                    attempt_num,
                    self.max_retries,
                )
                start = time.time()
                response = await self.async_client.post(
                    self._endpoint_url,
                    headers=self._auth_headers(),
                    json=payload,
                    timeout=use_timeout,
                )
                response.raise_for_status()

                data = response.json()
                text = self._extract_text(data)

                self._log.debug(
                    "Async NVIDIA NIM complete in {:.2f}s", time.time() - start
                )
                breaker.record_success()
                self._record_success(elapsed=time.time() - start)

                if json_mode:
                    return self._extract_json(text)
                return text

            except (httpx.RequestError, httpx.HTTPStatusError) as e:
                safe_msg = redact_message(str(e))
                is_rate_limit = self._is_429(e)

                if is_rate_limit:
                    retry_after = self._get_retry_after_from_exc(e)
                    breaker.record_rate_limit(retry_after)
                    self._log.warning(
                        "NVIDIA NIM 429 (attempt {}/{}): {}",
                        attempt_num,
                        self.max_retries,
                        safe_msg,
                    )
                    if (
                        attempt_num < self.max_retries
                        and not breaker.is_open
                        and not self._fail_fast_on_429
                    ):
                        delay = retry_after or self._backoff_delay(attempt_num)
                        await __import__("asyncio").sleep(delay)
                        continue
                    raise RateLimitError(safe_msg, retry_after=retry_after) from e
                else:
                    self._record_failure()
                    breaker.record_error()
                    self._log.error(
                        "Async NVIDIA NIM error (attempt {}/{}): {}",
                        attempt_num,
                        self.max_retries,
                        safe_msg,
                    )
                    if (
                        attempt_num < self.max_retries
                        and self._should_retry(e)
                        and not (is_rate_limit and self._fail_fast_on_429)
                    ):
                        delay = self._backoff_delay(attempt_num)
                        await __import__("asyncio").sleep(delay)
                        continue
                    raise
            finally:
                limiter.release_async()

        raise RuntimeError("Async retry loop exited without producing a response")

    # ---- SYNC API ----

    def generate_sync(
        self,
        prompt: str,
        system: Optional[str] = None,
        json_mode: bool = False,
        stream: bool = False,
        model: Optional[str] = None,
        timeout: Optional[int] = None,
        log_errors_as_warning: bool = False,
    ) -> Union[str, Dict[str, Any], Generator[str, None, None]]:
        use_timeout = timeout or self.timeout
        payload = self._prepare_payload(
            prompt, system, json_mode, stream=stream, model=model
        )
        use_model = payload["model"]

        from news_collector.config import settings

        if not settings.LLM_SYSTEM_AVAILABLE:
            raise ValueError("LLM System is marked as unavailable (Disabled).")

        self._fail_fast_if_degraded()

        limiter = LLMRateLimiter.get_instance()
        breaker = limiter.breaker_for(self._breaker_key)

        for attempt_num in range(1, self.max_retries + 1):
            acquired = limiter.acquire_sync(breaker)
            if not acquired:
                raise RateLimitError("LLM circuit breaker is open — skipping request")

            start = time.time()
            try:
                self._log.debug(
                    "Sending sync prompt to NVIDIA NIM ({}) (timeout={}s, attempt={}/{})",
                    use_model,
                    use_timeout,
                    attempt_num,
                    self.max_retries,
                )
                response = requests.post(
                    self._endpoint_url,
                    headers=self._auth_headers(),
                    json=payload,
                    stream=stream,
                    timeout=use_timeout,
                )
                response.raise_for_status()

                if stream:
                    return self._stream_generator(response)

                data = response.json()
                text = self._extract_text(data)

                breaker.record_success()
                self._record_success(elapsed=time.time() - start)

                if json_mode:
                    return self._extract_json(text)
                return text

            except requests.RequestException as e:
                safe_msg = redact_message(str(e))
                is_rate_limit = self._is_429(e)

                if is_rate_limit:
                    retry_after = self._get_retry_after_from_exc(e)
                    breaker.record_rate_limit(retry_after)
                    log_fn = self._log.warning
                else:
                    self._record_failure()
                    breaker.record_error()
                    log_fn = (
                        self._log.warning if log_errors_as_warning else self._log.error
                    )

                log_fn(
                    "Sync NVIDIA NIM {} (attempt {}/{}): {}",
                    "429" if is_rate_limit else "error",
                    attempt_num,
                    self.max_retries,
                    safe_msg,
                )

                if is_rate_limit and breaker.is_open:
                    raise RateLimitError(safe_msg, retry_after=retry_after) from e

                if (
                    attempt_num < self.max_retries
                    and self._should_retry(e)
                    and not (is_rate_limit and self._fail_fast_on_429)
                ):
                    delay = (
                        retry_after or self._backoff_delay(attempt_num)
                        if is_rate_limit
                        else self._backoff_delay(attempt_num)
                    )
                    time.sleep(delay)
                    continue
                raise
            finally:
                limiter.release_sync()

        raise RuntimeError("Retry loop exited without producing a response")

    def check_health(self, timeout_seconds: float = 5.0) -> tuple[bool, str]:
        """
        Lightweight health probe: list available models.
        Returns (ok, status_string).
        """
        try:
            response = requests.get(
                f"{self.base_url}/models",
                headers=self._auth_headers(),
                timeout=timeout_seconds,
            )
            if response.status_code == 200:
                return True, "ok"
            return False, f"http_{response.status_code}"
        except requests.RequestException as exc:
            return False, redact_message(str(exc))

    def probe_model(self, timeout_seconds: float = 20.0) -> tuple[bool, str]:
        """One-token chat call to the configured model (plan 200).

        ``/models`` lists catalog entries the account may not be able to call
        (nemotron-3-super answered 404 "Function not found for account" for six
        days while the listing stayed 200). Returns ``(False, reason)`` only for
        configuration faults (401/403/404/422); timeouts and 5xx are transient
        and return ``(True, reason)`` so they never block a run.
        """
        try:
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._auth_headers(),
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": "ok"}],
                    "max_tokens": 1,
                },
                timeout=timeout_seconds,
            )
        except requests.RequestException as exc:
            return True, f"probe_inconclusive: {redact_message(str(exc))}"
        if response.status_code in (401, 403, 404, 422):
            return False, f"http_{response.status_code}"
        return True, (
            "ok" if response.ok else f"probe_inconclusive: http_{response.status_code}"
        )

    # ---- Degradation state ----

    def is_degraded(self) -> bool:
        """True while the provider is inside a degradation window."""
        with self._state.lock:
            if self._state.degraded_until == 0.0:
                return False
            if time.monotonic() < self._state.degraded_until:
                if not self._state.degraded_announced:
                    self._state.degraded_announced = True
                    self._log.warning(
                        "NVIDIA NIM degraded — skipping until {:.0f}s",
                        self._state.degraded_until - time.monotonic(),
                    )
                return True
            return False

    def maybe_attempt(self) -> bool:
        """True if a request may be made (healthy or half-open probing).

        When the cooldown window has elapsed, a single cheap ``check_health``
        probe decides between re-arming the provider and extending the
        degradation window.
        """
        with self._state.lock:
            if self._state.degraded_until == 0.0:
                return True
            if time.monotonic() < self._state.degraded_until:
                return False
        ok, _status = self.check_health(
            timeout_seconds=self.degraded_probe_timeout_seconds
        )
        if ok:
            self._record_success()
            return True
        with self._state.lock:
            self._state.degraded_until = (
                time.monotonic() + self.degraded_cooldown_seconds
            )
            self._state.degraded_announced = False
        self._log.warning(
            "NVIDIA NIM probe failed — extending degraded window by {:.0f}s",
            self.degraded_cooldown_seconds,
        )
        return False

    def _fail_fast_if_degraded(self) -> None:
        """Raise ProviderDegradedError when the provider cannot be attempted.

        Extracted so the retry loops in generate_async/generate_sync stay
        under the cyclomatic-complexity limit.
        """
        if not self.maybe_attempt():
            raise ProviderDegradedError("NVIDIA NIM is degraded — skipping request")

    def _record_failure(self) -> None:
        with self._state.lock:
            self._state.recent_outcomes.append(False)
            failures = self._state.recent_outcomes.count(False)
            if failures >= self.degraded_failure_threshold:
                self._state.degraded_until = (
                    time.monotonic() + self.degraded_cooldown_seconds
                )
                self._state.degraded_announced = False
                self._log.warning(
                    "NVIDIA NIM marked degraded for {:.0f}s after {} failures "
                    "in the last {} attempts",
                    self.degraded_cooldown_seconds,
                    failures,
                    len(self._state.recent_outcomes),
                )
                self._state.recent_outcomes.clear()

    def _record_success(self, elapsed: Optional[float] = None) -> None:
        slow = (
            self.slow_response_seconds is not None
            and elapsed is not None
            and elapsed >= self.slow_response_seconds
        )
        with self._state.lock:
            if slow:
                # Slow-but-successful responses count as degradation signals
                # in the same window as failures: a limping endpoint that
                # never errors still gets caught by the fallback chain.
                self._state.recent_outcomes.append(False)
                failures = self._state.recent_outcomes.count(False)
                if failures >= self.degraded_failure_threshold:
                    self._state.degraded_until = (
                        time.monotonic() + self.degraded_cooldown_seconds
                    )
                    self._state.degraded_announced = False
                    self._log.warning(
                        "NVIDIA NIM marked degraded for {:.0f}s after {} slow "
                        "responses (>= {}s) in the last {} attempts",
                        self.degraded_cooldown_seconds,
                        failures,
                        self.slow_response_seconds,
                        len(self._state.recent_outcomes),
                    )
                    self._state.recent_outcomes.clear()
                return
            self._state.recent_outcomes.append(True)
            if self._state.degraded_until != 0.0:
                self._state.degraded_until = 0.0
                self._state.degraded_announced = False
                self._log.warning("NVIDIA NIM recovered after a successful response")

    def _stream_generator(
        self, response: requests.Response
    ) -> Generator[str, None, None]:
        """Parse an SSE stream from NVIDIA NIM (OpenAI-compatible SSE format).

        reasoning_content (thinking traces) is deliberately dropped.
        Content is passed through _strip_think_tags as defense-in-depth
        against serving frameworks that embed reasoning in content.
        """
        for line in response.iter_lines():
            if isinstance(line, bytes):
                line_str = line.decode("utf-8")
            else:
                line_str = line
            if line_str.startswith("data: "):
                data_str = line_str[6:]
                if data_str.strip() == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    choices = data.get("choices", [])
                    if choices:
                        delta = choices[0].get("delta", {})
                        content = delta.get("content")
                        if content:
                            yield self._strip_think_tags(content)
                except json.JSONDecodeError:
                    continue
