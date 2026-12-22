from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from news_collector.editorial.categories import (
    DIRECT_CATEGORY_MAP,
    PUBLIC_CATEGORY_LABELS,
    get_allowed_classifier_categories,
    is_broad_source_category,
    is_first_party_editorial_source,
    is_generic_source_category,
    match_content_signals,
    normalize_raw_category,
    requires_content_classification,
)
from news_collector.editorial.classifier import EditorialClassifier
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger(__name__)


@dataclass(frozen=True)
class CategoryResolution:
    public_category: str
    selected_raw_category: str | None
    top_level_raw_category: str | None
    metadata_raw_category: str | None
    selected_normalized_category: str
    resolution_method: str


class EditorialCategoryResolver:
    def __init__(
        self,
        classifier: EditorialClassifier | None = None,
        config: Any | None = None,
    ):
        self._classifier = classifier
        self._config = config

    @property
    def classifier(self) -> EditorialClassifier:
        if self._classifier is None:
            self._classifier = EditorialClassifier(config=self._config)
        return self._classifier

    def resolve_category(  # noqa: PLR0913
        self,
        *,
        article_id: str,
        title: str,
        summary: str,
        content: str = "",
        raw_category: Any = None,
        metadata_category: Any = None,
        source_url: str | None = None,
        source_name: str | None = None,
        source_id: str | None = None,
    ) -> CategoryResolution:
        allow_editorial = is_first_party_editorial_source(
            source_url=source_url,
            source_name=source_name,
            source_id=source_id,
        )
        selected_raw = self._select_raw_category(
            raw_category=raw_category,
            metadata_category=metadata_category,
            allow_editorial=allow_editorial,
        )

        top_level_normalized = normalize_raw_category(raw_category)
        metadata_normalized = normalize_raw_category(metadata_category)
        selected_normalized = normalize_raw_category(selected_raw)
        allowed_categories = get_allowed_classifier_categories(
            allow_editorial=allow_editorial
        )

        mapped_selected = DIRECT_CATEGORY_MAP.get(selected_normalized)
        needs_classification = requires_content_classification(
            selected_normalized, allow_editorial=allow_editorial
        )
        if (
            mapped_selected
            and not needs_classification
            and (mapped_selected != "EDITORIAL" or allow_editorial)
        ):
            return self._build_resolution(
                canonical_category=mapped_selected,
                selected_raw=selected_raw,
                raw_category=raw_category,
                metadata_category=metadata_category,
                selected_normalized=selected_normalized,
                resolution_method="direct_map",
            )

        classifier_result = self.classifier.try_classify_article(
            title=title,
            summary=summary,
            content=content,
            allowed_categories=allowed_categories,
            allow_editorial=allow_editorial,
        )
        if classifier_result:
            return self._build_resolution(
                canonical_category=classifier_result,
                selected_raw=selected_raw,
                raw_category=raw_category,
                metadata_category=metadata_category,
                selected_normalized=selected_normalized,
                resolution_method="classifier",
            )

        # Deterministic bilingual fallback when the LLM classifier is
        # unavailable or declines: rescue clear domain mismatches before
        # falling back to broad source labels (e.g. technology/popular_science).
        if not allow_editorial:
            content_match = match_content_signals(
                title=title,
                summary=summary,
                content=content,
            )
            if (
                content_match is not None
                and content_match.category in allowed_categories
            ):
                logger.info(
                    f"Category content override for article {article_id}: "
                    f"source_category={selected_normalized} "
                    f"groups={','.join(content_match.groups)} "
                    f"signals={','.join(content_match.signals)} "
                    f"-> {content_match.category}"
                )
                return self._build_resolution(
                    canonical_category=content_match.category,
                    selected_raw=selected_raw,
                    raw_category=raw_category,
                    metadata_category=metadata_category,
                    selected_normalized=selected_normalized,
                    resolution_method="content_override",
                )

        fallback_category = self._resolve_fallback_category(
            mapped_selected=mapped_selected,
            top_level_normalized=top_level_normalized,
            metadata_normalized=metadata_normalized,
            allow_editorial=allow_editorial,
        )

        logger.warning(
            "Category classifier fallback for article %s: top_level=%r metadata=%r normalized=%r fallback=%s"
            % (
                article_id,
                raw_category,
                metadata_category,
                selected_normalized,
                PUBLIC_CATEGORY_LABELS[fallback_category],
            )
        )

        return self._build_resolution(
            canonical_category=fallback_category,
            selected_raw=selected_raw,
            raw_category=raw_category,
            metadata_category=metadata_category,
            selected_normalized=selected_normalized,
            resolution_method="fallback",
        )

    @staticmethod
    def _select_raw_category(
        *,
        raw_category: Any,
        metadata_category: Any,
        allow_editorial: bool,
    ) -> Any:
        raw_text = str(raw_category or "").strip()
        metadata_text = str(metadata_category or "").strip()
        raw_is_broad = is_generic_source_category(raw_category) or (
            not allow_editorial and is_broad_source_category(raw_category)
        )
        if raw_text and raw_is_broad and metadata_text:
            return metadata_category
        return raw_category if raw_text else metadata_category

    @staticmethod
    def _resolve_fallback_category(
        *,
        mapped_selected: str | None,
        top_level_normalized: str,
        metadata_normalized: str,
        allow_editorial: bool,
    ) -> str:
        candidates = (
            mapped_selected,
            DIRECT_CATEGORY_MAP.get(top_level_normalized),
            DIRECT_CATEGORY_MAP.get(metadata_normalized),
        )
        for candidate in candidates:
            if candidate and (candidate != "EDITORIAL" or allow_editorial):
                return candidate
        return "CIENCIA"

    @classmethod
    def _build_resolution(
        cls,
        *,
        canonical_category: str,
        selected_raw: Any,
        raw_category: Any,
        metadata_category: Any,
        selected_normalized: str,
        resolution_method: str,
    ) -> CategoryResolution:
        return CategoryResolution(
            public_category=PUBLIC_CATEGORY_LABELS[canonical_category],
            selected_raw_category=cls._string_or_none(selected_raw),
            top_level_raw_category=cls._string_or_none(raw_category),
            metadata_raw_category=cls._string_or_none(metadata_category),
            selected_normalized_category=selected_normalized,
            resolution_method=resolution_method,
        )

    @staticmethod
    def _string_or_none(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None
