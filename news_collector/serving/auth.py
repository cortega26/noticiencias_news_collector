"""Authentication, request middleware, and access-log filtering for serving API.

Extracted from ``news_collector/serving/api.py`` (Wave 3 SOLID split) so token
verification, request-ID/security headers, and status-poll access filtering
live in one focused, reusable module with zero duplicated Bearer auth logic.
"""

from __future__ import annotations

import hmac
import logging
import os
import uuid
from typing import Any, Callable, Optional

from fastapi import HTTPException, Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from news_collector.config.runtime import is_explicit_development
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger(__name__)

_WEBHOOK_MAX_BODY_BYTES = 2 * 1024 * 1024
_open_warnings_emitted: set[str] = set()


def _webhook_payload_too_large(size: int, limit: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"Webhook payload too large ({size} bytes, limit {limit})",
    )


def verify_bearer_token(
    *,
    authorization: Optional[str],
    env_var: str,
    subject: str,
    invalid_detail: str,
    unconfigured_detail: str,
    allow_dev_fail_open: bool,
    warn_once: bool = False,
    runtime_config_getter: Optional[Callable[[], Any]] = None,
    should_emit_warning: Optional[Callable[[], bool]] = None,
) -> None:
    """Verify a Bearer token against ``env_var`` using constant-time comparison.

    When ``allow_dev_fail_open`` is True, an unset key fails open ONLY in the
    explicit ``development`` runtime tier and fails closed (503) everywhere
    else. When False, an unset key always returns 503.
    """
    expected_key = os.environ.get(env_var, "")
    if not expected_key:
        if allow_dev_fail_open and runtime_config_getter is not None:
            runtime = runtime_config_getter()
            if is_explicit_development(runtime.environment):
                emit = (
                    should_emit_warning()
                    if should_emit_warning is not None
                    else (not warn_once or env_var not in _open_warnings_emitted)
                )
                if emit:
                    if warn_once and should_emit_warning is None:
                        _open_warnings_emitted.add(env_var)
                    logger.warning(
                        "{} is not set and environment is 'development' — "
                        "serving {} requests WITHOUT authentication. "
                        "Set the key and a non-development environment tier in production.",
                        env_var,
                        subject,
                    )
                return
            logger.error(
                "{} is not set outside the 'development' "
                "environment (environment={}) — refusing unauthenticated "
                "{} access.",
                env_var,
                runtime.environment,
                subject,
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=unconfigured_detail,
        )

    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format. Use: Bearer <token>",
        )
    if not hmac.compare_digest(token, expected_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=invalid_detail,
        )


def _access_status(args: tuple[Any, ...]) -> int | None:
    """First integer-looking status code in uvicorn access-record args."""
    for candidate in args:
        if isinstance(candidate, bool):
            continue
        if isinstance(candidate, int):
            return candidate
        if isinstance(candidate, str) and candidate.isdigit():
            return int(candidate)
    return None


class _StatusPollAccessFilter(logging.Filter):
    """Drop successful uvicorn access lines for the GUI's status polls."""

    _QUIET_PATHS = (
        "/v1/admin/publish/status",
        "/v1/admin/collect/status",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            path = str(args[2]).split("?", 1)[0]
            if path in self._QUIET_PATHS:
                code = _access_status(args[3:])
                return code is None or code >= 400
        return True


def _install_status_poll_access_filter() -> None:
    """Silence uvicorn access lines for the GUI's status polls (idempotent)."""
    access_log = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _StatusPollAccessFilter) for f in access_log.filters):
        access_log.addFilter(_StatusPollAccessFilter())


class _RequestIDMiddleware(BaseHTTPMiddleware):
    """Accept-or-mint ``X-Request-ID``, bind log context, and set security headers."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        request_id = (request.headers.get("X-Request-ID") or "").strip()
        if not request_id or len(request_id) > 128:
            request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        with logger.contextualize(request_id=request_id):
            response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        return response
