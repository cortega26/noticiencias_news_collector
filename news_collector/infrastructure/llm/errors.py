"""Errors shared by every LLM provider (plan 249).

A single ``RateLimitError`` lets ``failure_kinds.classify_exception`` recognize a
429 from any provider. Before this, Ollama, NVIDIA NIM and Gemini each defined
their own class, and Gemini's was missing from the classifier, so its rate
limits were reported as ``UNKNOWN`` and counted against provider health
instead of cooling the provider down.

This module has no provider imports, so any provider can depend on it.
"""

from __future__ import annotations

from typing import Optional


class RateLimitError(Exception):
    """Raised when a provider returns 429 or its circuit breaker is open."""

    def __init__(
        self,
        message: str = "LLM rate limit exceeded",
        retry_after: Optional[float] = None,
    ):
        super().__init__(message)
        self.retry_after = retry_after
