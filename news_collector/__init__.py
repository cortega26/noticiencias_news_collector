"""
Paquete principal del News Collector System.

Contiene los módulos funcionales del sistema: colectores, scoring,
almacenamiento y utilidades. Exports are resolved lazily via PEP 562
``__getattr__`` so importing a pure policy submodule never eagerly pulls in
FastAPI, SQLAlchemy, or network collectors (``import-linter`` boundary).
"""

from __future__ import annotations

import importlib
from typing import Any

from news_collector.config.version import PROJECT_VERSION, PYTHON_REQUIRES_SPECIFIER

__version__ = PROJECT_VERSION
__description__ = (
    "Sistema automatizado de recopilación y scoring de noticias científicas"
)

__package_info__ = {
    "name": "news_collector",
    "version": __version__,
    "description": __description__,
    "author": "News Collector Team",
    "license": "MIT",
    "python_requires": PYTHON_REQUIRES_SPECIFIER,
}

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "BaseCollector": (".collectors", "BaseCollector"),
    "RSSCollector": (".collectors", "RSSCollector"),
    "BasicScorer": (".scoring", "BasicScorer"),
    "score_multiple_articles": (".scoring", "score_multiple_articles"),
    "create_app": (".serving", "create_app"),
    "DatabaseManager": (".storage", "DatabaseManager"),
    "get_database_manager": (".storage", "get_database_manager"),
    "get_logger": (".utils", "get_logger"),
    "get_metrics_reporter": (".utils", "get_metrics_reporter"),
    "setup_logging": (".utils", "setup_logging"),
}

__all__ = [
    "RSSCollector",
    "BaseCollector",
    "BasicScorer",
    "score_multiple_articles",
    "get_database_manager",
    "DatabaseManager",
    "get_logger",
    "setup_logging",
    "get_metrics_reporter",
    "create_app",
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
