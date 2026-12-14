"""
Utilidades del News Collector System.

Exports are resolved lazily via PEP 562 ``__getattr__`` so importing a pure
utility submodule (like ``url_canonicalizer``) never eagerly pulls in
``logger`` / ``config.settings``.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "get_logger": (".logger", "get_logger"),
    "setup_logging": (".logger", "setup_logging"),
    "get_metrics_reporter": (".metrics", "get_metrics_reporter"),
    "MetricsReporter": (".metrics", "MetricsReporter"),
    "MetricEvent": (".metrics", "MetricEvent"),
}

__all__ = [
    "get_logger",
    "setup_logging",
    "get_metrics_reporter",
    "MetricsReporter",
    "MetricEvent",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__))
