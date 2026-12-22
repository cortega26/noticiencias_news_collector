from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from loguru import logger

from news_collector.editorial.categories import (
    ContentSignalMatch,
    detect_content_category,
    match_content_signals,
    requires_content_classification,
)
from news_collector.editorial.category_resolver import EditorialCategoryResolver

NEANDERTHAL_TITLE = "Un neandertal sobrevivió a una herida de lanza hace 100.000 años"
NEANDERTHAL_SUMMARY = (
    "El hallazgo en un yacimiento de Irak reescribe la prehistoria: "
    "los restos óseos muestran una lesión infligida por otro humano."
)
OPENAI_TITLE = "OpenAI lanza un nuevo modelo de lenguaje"
OPENAI_SUMMARY = "La plataforma de software promete mejoras en IA empresarial."
FOSSIL_TITLE = "Fossil fuels still dominate the grid"
FOSSIL_SUMMARY = (
    "Los combustibles fósiles siguen siendo la principal fuente de energía."
)


@pytest.fixture
def loguru_records() -> Iterator[list[str]]:
    """Capture loguru messages, since caplog only observes stdlib logging."""
    records: list[str] = []

    def _sink(message) -> None:
        records.append(message.record["message"])

    sink_id = logger.add(_sink)
    try:
        yield records
    finally:
        logger.remove(sink_id)


def _declining_classifier() -> MagicMock:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = None
    return classifier


def test_detect_content_category_matches_two_signal_groups() -> None:
    assert (
        detect_content_category(
            title=NEANDERTHAL_TITLE,
            summary=NEANDERTHAL_SUMMARY,
        )
        == "ARQUEOLOGÍA"
    )


def test_detect_content_category_folds_case_and_accents() -> None:
    assert (
        detect_content_category(
            title="NEANDERTAL",
            summary="Hallazgo en un YACIMIENTO del Paleolítico.",
        )
        == "ARQUEOLOGÍA"
    )


def test_detect_content_category_ignores_fossil_fuels() -> None:
    assert detect_content_category(title=FOSSIL_TITLE, summary=FOSSIL_SUMMARY) is None


def test_detect_content_category_ignores_single_strong_group() -> None:
    assert (
        detect_content_category(
            title="Un neandertal protagoniza un videojuego de estrategia",
            summary="La aventura se ambienta en un mundo de fantasía.",
            content="Contenido sobre lanzamiento y plataformas.",
        )
        is None
    )


def test_match_content_signals_reports_groups_and_terms() -> None:
    match = match_content_signals(
        title=NEANDERTHAL_TITLE,
        summary=NEANDERTHAL_SUMMARY,
    )

    assert isinstance(match, ContentSignalMatch)
    assert match.category == "ARQUEOLOGÍA"
    assert set(match.groups) == {"strong", "supporting"}
    assert "neandertal" in match.signals
    assert "yacimiento" in match.signals


@pytest.mark.parametrize(
    ("raw_label", "allow_editorial", "expected"),
    [
        ("popular_science", False, True),
        ("community_science", False, True),
        ("multidisciplinary", False, True),
        ("biology", False, True),
        ("technology", False, True),
        ("tech", False, True),
        ("technology", True, False),
        ("software", False, False),
        ("artificial_intelligence", False, False),
        ("space", False, False),
        ("medicine", False, False),
        ("physics", False, False),
        ("chemistry", False, False),
        ("mathematics", False, False),
        ("archaeology", False, False),
    ],
)
def test_requires_content_classification(
    raw_label: str, allow_editorial: bool, expected: bool
) -> None:
    assert (
        requires_content_classification(raw_label, allow_editorial=allow_editorial)
        is expected
    )


@pytest.mark.parametrize(
    ("raw_category", "classifier_return", "expected_public"),
    [
        ("popular_science", "ASTRONOMÍA", "Astronomía"),
        ("popular_science", "SALUD", "Salud"),
        ("popular_science", "FÍSICA", "Física"),
        ("popular_science", "ARQUEOLOGÍA", "Arqueología"),
        ("popular_science", "MATEMÁTICA", "Matemática"),
        ("community_science", "QUÍMICA", "Química"),
        ("technology", "ASTRONOMÍA", "Astronomía"),
        ("technology", "CIENCIA", "Ciencia"),
        ("technology", "TECNOLOGÍA", "Tecnología"),
        ("tech", "ARQUEOLOGÍA", "Arqueología"),
    ],
)
def test_broad_and_popular_science_sources_route_to_llm_classifier(
    raw_category: str,
    classifier_return: str,
    expected_public: str,
) -> None:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = classifier_return
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="plan-271-llm-primary",
        title="Article title",
        summary="Article summary",
        content="Article body",
        raw_category=raw_category,
        metadata_category=None,
    )

    assert resolution.public_category == expected_public
    assert resolution.resolution_method == "classifier"
    classifier.try_classify_article.assert_called_once()


@pytest.mark.parametrize(
    (
        "raw_category",
        "metadata_category",
        "title",
        "summary",
        "expected_category",
        "expected_method",
    ),
    [
        (
            "technology",
            None,
            NEANDERTHAL_TITLE,
            NEANDERTHAL_SUMMARY,
            "Arqueología",
            "content_override",
        ),
        (
            "tech",
            None,
            NEANDERTHAL_TITLE,
            NEANDERTHAL_SUMMARY,
            "Arqueología",
            "content_override",
        ),
        (
            None,
            "technology",
            NEANDERTHAL_TITLE,
            NEANDERTHAL_SUMMARY,
            "Arqueología",
            "content_override",
        ),
        (
            "technology",
            None,
            OPENAI_TITLE,
            OPENAI_SUMMARY,
            "Tecnología",
            "fallback",
        ),
        (
            "technology",
            None,
            FOSSIL_TITLE,
            FOSSIL_SUMMARY,
            "Tecnología",
            "fallback",
        ),
        (
            "popular_science",
            None,
            "A general science essay with no domain keywords",
            "Discusses research culture and peer review.",
            "Ciencia",
            "fallback",
        ),
    ],
    ids=[
        "technology-fallback-archaeology-override",
        "tech-fallback-archaeology-override",
        "metadata-technology-fallback-archaeology-override",
        "technology-fallback-tech-content",
        "technology-fallback-fossil-fuels",
        "popular-science-fallback-ciencia",
    ],
)
def test_resolver_fallback_matrix_when_classifier_declines(
    raw_category: str | None,
    metadata_category: str | None,
    title: str,
    summary: str,
    expected_category: str,
    expected_method: str,
) -> None:
    classifier = _declining_classifier()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="matrix-fallback-article",
        title=title,
        summary=summary,
        raw_category=raw_category,
        metadata_category=metadata_category,
    )

    assert resolution.public_category == expected_category
    assert resolution.resolution_method == expected_method
    classifier.try_classify_article.assert_called_once()


@pytest.mark.parametrize(
    ("raw_category", "expected_category"),
    [
        ("software", "Tecnología"),
        ("artificial_intelligence", "Tecnología"),
        ("archaeology", "Arqueología"),
        ("health", "Salud"),
        ("medicine", "Salud"),
        ("astronomy", "Astronomía"),
        ("space", "Astronomía"),
        ("physics", "Física"),
        ("chemistry", "Química"),
        ("mathematics", "Matemática"),
    ],
)
def test_specific_source_categories_direct_map_without_classifier(
    raw_category: str,
    expected_category: str,
) -> None:
    classifier = MagicMock()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="specific-direct-map",
        title=NEANDERTHAL_TITLE,
        summary=NEANDERTHAL_SUMMARY,
        raw_category=raw_category,
        metadata_category=None,
    )

    assert resolution.public_category == expected_category
    assert resolution.resolution_method == "direct_map"
    classifier.try_classify_article.assert_not_called()


def test_generic_source_keeps_classifier_primary() -> None:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = "ARQUEOLOGÍA"
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="generic-archaeology",
        title=NEANDERTHAL_TITLE,
        summary=NEANDERTHAL_SUMMARY,
        raw_category="science",
        metadata_category=None,
    )

    assert resolution.public_category == "Arqueología"
    assert resolution.resolution_method == "classifier"
    classifier.try_classify_article.assert_called_once()


def test_first_party_editorial_source_is_not_overridden() -> None:
    classifier = MagicMock()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="first-party-tech-label",
        title=NEANDERTHAL_TITLE,
        summary=NEANDERTHAL_SUMMARY,
        raw_category="technology",
        metadata_category=None,
        source_url="https://noticiencias.com/categorias/tecnologia",
        source_name="Noticiencias",
        source_id="noticiencias",
    )

    assert resolution.public_category == "Tecnología"
    assert resolution.resolution_method == "direct_map"
    classifier.try_classify_article.assert_not_called()


def test_content_override_logs_signals_without_article_content(
    loguru_records: list[str],
) -> None:
    classifier = _declining_classifier()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="3724",
        title=NEANDERTHAL_TITLE,
        summary=NEANDERTHAL_SUMMARY,
        raw_category="technology",
        metadata_category=None,
    )

    assert resolution.public_category == "Arqueología"
    messages = "\n".join(loguru_records)
    assert "Category content override for article 3724" in messages
    assert "neandertal" in messages
    assert "yacimiento" in messages
    assert NEANDERTHAL_TITLE not in messages


def test_generic_science_promotes_to_health_via_classifier() -> None:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = "SALUD"
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="generic-health",
        title="Ejercicio y salud ósea",
        summary="Nuevo estudio sobre prevención y bienestar humano.",
        content="Pacientes, prevención y riesgo clínico.",
        raw_category="science",
        metadata_category=None,
    )

    assert resolution.public_category == "Salud"
    assert resolution.resolution_method == "classifier"
    classifier.try_classify_article.assert_called_once()


def test_generic_science_promotes_to_technology_via_classifier() -> None:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = "TECNOLOGÍA"
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="generic-tech",
        title="Nueva infraestructura digital",
        summary="La plataforma acelera software e IA empresarial.",
        content="Contenido sobre despliegue técnico y herramientas.",
        raw_category="science",
        metadata_category=None,
    )

    assert resolution.public_category == "Tecnología"
    assert resolution.resolution_method == "classifier"
    classifier.try_classify_article.assert_called_once()


def test_metadata_category_remains_supported_for_legacy_payloads() -> None:
    classifier = MagicMock()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="legacy-metadata",
        title="Moltbot",
        summary="Asistente de IA personal.",
        content="Contenido tecnológico.",
        raw_category=None,
        metadata_category="software",
    )

    assert resolution.public_category == "Tecnología"
    assert resolution.resolution_method == "direct_map"
    classifier.try_classify_article.assert_not_called()


def test_generic_or_broad_source_prefers_specific_metadata_category() -> None:
    classifier = MagicMock()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="generic-source-specific-meta",
        title="Nueva capa de seguridad para internet satelital",
        summary="La cobertura describe una plataforma y su impacto operativo.",
        content="Contenido sobre software, redes y despliegue técnico.",
        raw_category="popular_science",
        metadata_category="astronomy",
    )

    assert resolution.public_category == "Astronomía"
    assert resolution.resolution_method == "direct_map"
    assert resolution.selected_raw_category == "astronomy"
    classifier.try_classify_article.assert_not_called()


def test_non_first_party_article_cannot_resolve_to_editorial() -> None:
    classifier = MagicMock()
    classifier.try_classify_article.return_value = "TECNOLOGÍA"
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="translated-analysis",
        title="Meta cambia las reglas",
        summary="Análisis de plataformas digitales.",
        content="Contenido sobre plataformas y diseño digital.",
        raw_category="analysis",
        metadata_category=None,
        source_url="https://theconversation.com/example-story",
        source_name="The Conversation",
        source_id="the_conversation",
    )

    assert resolution.public_category == "Tecnología"
    assert resolution.resolution_method == "classifier"
    classifier.try_classify_article.assert_called_once()


def test_first_party_article_can_resolve_to_editorial() -> None:
    classifier = MagicMock()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="noti-editorial",
        title="Nuestra visión",
        summary="Explicamos nuestra línea editorial.",
        content="Meta-discusión sobre el proyecto.",
        raw_category="editorial",
        metadata_category=None,
        source_url="https://noticiencias.com/categorias/editorial",
        source_name="Noticiencias",
        source_id="noticiencias",
    )

    assert resolution.public_category == "Editorial"
    assert resolution.resolution_method == "direct_map"
    classifier.try_classify_article.assert_not_called()


def test_classifier_failure_falls_back_deterministically() -> None:
    classifier = _declining_classifier()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="classifier-failure",
        title="Hallazgo amplio",
        summary="Resumen breve.",
        content="Contenido general.",
        raw_category="general",
        metadata_category="technology",
    )

    assert resolution.public_category == "Tecnología"
    assert resolution.resolution_method == "fallback"


# --- Plan 270 / 271: bilingual (English + Spanish) content-override fallback
# fixtures, including real pre-translation English DB headlines and summaries.


@pytest.mark.parametrize(
    ("raw_category", "title", "summary", "expected_category", "expected_method"),
    [
        # Real pre-translation English DB rows that previously fell into Tecnología/Ciencia
        (
            "technology",
            "The Biggest Finding of a 20-Year Cosmological Survey Is That Something Is Missing",
            "The results don't fit with a long-standing central theory of cosmology across the universe.",
            "Astronomía",
            "content_override",
        ),
        (
            "technology",
            "A 1,000-mile cloud on Mars may reveal physics never seen in nature",
            "A new model suggests Mars may host ice-forming physics never directly observed before.",
            "Astronomía",
            "content_override",
        ),
        (
            "technology",
            "A hidden ocean change near Antarctica could have global consequences",
            "Antarctic waters are getting saltier as sea-ice loss reshapes ocean circulation.",
            "Ciencia",
            "content_override",
        ),
        (
            "technology",
            "Arctic saw record greening, worsening ocean acidification in 2026",
            "Arctic's Pacific Basin is now the first ocean basin with extensive corrosive conditions.",
            "Ciencia",
            "content_override",
        ),
        (
            "technology",
            "This Might Be the Earliest Known Spear Murder In Earth's History",
            "Archaeologists have discovered a puncture wound from a spear in the shoulder blade of a Neanderthal that lived 75,000 years ago.",
            "Arqueología",
            "content_override",
        ),
        (
            "popular_science",
            "New heart disease guidelines change how doctors calculate risk",
            "Updated clinical guidelines refine cholesterol and blood pressure prevention for patients.",
            "Salud",
            "content_override",
        ),
        (
            "popular_science",
            "Ultracold atoms could help unravel a major flaw in quantum theory",
            "Physicists measure particle tunneling in quantum mechanics.",
            "Física",
            "content_override",
        ),
        (
            "technology",
            "Chemists turn carbon dioxide from the air into recyclable plastic",
            "A new catalyst drives the chemical reaction with high efficiency.",
            "Química",
            "content_override",
        ),
        # Spanish equivalents
        (
            "technology",
            "Un sondeo cósmico de 20 años apunta a grietas en el modelo del universo",
            "Nuevos datos del Dark Energy Survey apuntan a que la energía oscura "
            "podría cambiar con el tiempo, abriendo grietas en la cosmología Lambda-CDM.",
            "Astronomía",
            "content_override",
        ),
        (
            "technology",
            "Un modelo propone cómo podría formarse una nube de 1.600 km en Marte",
            "Un modelo de la nube alargada de Arsia Mons sugiere nucleación homogénea "
            "en el volcán marciano y la atmósfera de Marte.",
            "Astronomía",
            "content_override",
        ),
        (
            "technology",
            "Una capa del océano austral se vuelve más salada tras la pérdida de hielo antártico",
            "Un estudio relaciona la pérdida de hielo marino antártico con un aumento "
            "de salinidad en el Agua Intermedia Antártica.",
            "Ciencia",
            "content_override",
        ),
        (
            "technology",
            "El Pacífico ártico ya sufre acidez corrosiva generalizada",
            "El informe Arctic Report Card documenta acidificación oceánica corrosiva "
            "en el Ártico y cambios en pesquerías y tundra.",
            "Ciencia",
            "content_override",
        ),
        # Negative fixtures: genuine tech/AI/comms/bioelectronics stay Tecnología on fallback
        (
            "technology",
            "Por qué entrenar una IA con datos climáticos imposibles la hace más confiable",
            "Un modelo de inteligencia artificial usa escenarios climáticos sintéticos "
            "para mejorar predicciones en software.",
            "Tecnología",
            "fallback",
        ),
        (
            "technology",
            "Comunicación láser: más datos y video para las misiones lunares tripuladas",
            "Enlaces ópticos de alta velocidad transmiten video desde la Luna.",
            "Tecnología",
            "fallback",
        ),
        (
            "technology",
            "Edible 'battery noodles' used to power implants",
            "Scientists test a biodegradable battery that powers bioelectronic implants for 24 hours.",
            "Tecnología",
            "fallback",
        ),
    ],
    ids=[
        "en-cosmology-dark-energy-overrides-tech",
        "en-mars-cloud-overrides-tech",
        "en-antarctica-ocean-overrides-tech",
        "en-arctic-acidification-overrides-tech",
        "en-neanderthal-spear-overrides-tech",
        "en-heart-guidelines-overrides-popular-science",
        "en-quantum-theory-overrides-popular-science",
        "en-chemists-co2-plastic-overrides-tech",
        "es-cosmology-dark-energy-overrides-tech",
        "es-mars-cloud-overrides-tech",
        "es-southern-ocean-sea-ice-overrides-tech",
        "es-arctic-acidification-overrides-tech",
        "negative-ai-climate-emulator-stays-tech",
        "negative-lunar-laser-comms-stays-tech",
        "negative-edible-bioelectronics-stays-tech",
    ],
)
def test_plan_271_bilingual_content_overrides_and_negatives(
    raw_category: str,
    title: str,
    summary: str,
    expected_category: str,
    expected_method: str,
) -> None:
    classifier = _declining_classifier()
    resolver = EditorialCategoryResolver(classifier=classifier)

    resolution = resolver.resolve_category(
        article_id="plan-271-case",
        title=title,
        summary=summary,
        raw_category=raw_category,
        metadata_category=None,
    )

    assert resolution.public_category == expected_category
    assert resolution.resolution_method == expected_method
    classifier.try_classify_article.assert_called_once()
