"""Plan 260: pure source-substance and article-completeness gate tests."""

from __future__ import annotations

from news_collector.editorial.substance_gate import (
    MIN_PUBLISHABLE_WORDS,
    MIN_SECTION_WORDS,
    MIN_SUMMARY_EVIDENCE_CHARS,
    evaluate_article_substance,
    evaluate_source_substance,
)


def _good_paragraph(words: int = 90) -> str:
    base = (
        "Los satélites de observación terrestre midieron un aumento sostenido de las "
        "emisiones tropicales de dióxido de carbono durante la sequía prolongada. "
        "El equipo contrastó sensores independientes para separar la pérdida de "
        "fotosíntesis del impacto directo de los incendios en turberas secas. "
    )
    tokens = base.split()
    out = []
    while len(out) < words:
        out.extend(tokens)
    text = " ".join(out[:words]).rstrip(".,;:") + "."
    return text


def _good_article() -> str:
    return (
        "---\n"
        "title: Ejemplo con sustancia suficiente\n"
        "schema_version: 2\n"
        "---\n\n"
        f"{_good_paragraph(110)}\n\n"
        "## Cómo funcionó el mecanismo observado\n\n"
        f"{_good_paragraph(180)}\n\n"
        "## Qué encontraron los datos y sus límites reales\n\n"
        f"{_good_paragraph(220)}\n\n"
        "<!-- source_identity: source_id=scientific_american; source_name=Scientific American -->\n"
    )


def test_source_substance_blocks_thin_summary_only_abstract() -> None:
    article = {
        "title": "Axolotl regeneration preprint",
        "content_mode": "summary_only",
        "content": "Short bioRxiv RSS abstract. " * 25,
        "primary_evidence": [],
    }
    decision = evaluate_source_substance(article)
    assert decision.ok is False
    assert decision.content_mode == "summary_only"
    assert decision.evidence_chars < MIN_SUMMARY_EVIDENCE_CHARS
    assert "summary_only" in decision.reason


def test_source_substance_allows_summary_only_when_primary_full_text_attached() -> None:
    article = {
        "title": "Axolotl regeneration preprint",
        "content_mode": "summary_only",
        "content": "Short bioRxiv RSS abstract.",
        "primary_evidence": [
            {
                "url": "https://www.biorxiv.org/content/10.64898/2026.12.01.770272v1.full",
                "title": "Full paper",
                "text": "Full methods, results, and limitations text. " * 80,
            }
        ],
    }
    decision = evaluate_source_substance(article)
    assert decision.ok is True
    assert decision.evidence_chars >= MIN_SUMMARY_EVIDENCE_CHARS


def test_source_substance_blocks_summary_fallback_when_content_is_missing() -> None:
    article = {
        "title": "Teaser only",
        "content": "",
        "summary": "Brief RSS teaser without full text.",
        "content_mode": "full_text",
    }
    decision = evaluate_source_substance(article)
    assert decision.ok is False
    assert decision.content_mode == "summary_fallback"


def test_source_substance_allows_full_text_reporting() -> None:
    article = {
        "title": "Full feature",
        "content_mode": "full_text",
        "content": "Detailed journalism with quotes and methods. " * 60,
    }
    decision = evaluate_source_substance(article)
    assert decision.ok is True


def test_article_substance_accepts_complete_substantive_article() -> None:
    decision = evaluate_article_substance(_good_article())
    assert decision.ok is True
    assert decision.word_count >= MIN_PUBLISHABLE_WORDS
    assert decision.h2_count == 2
    assert decision.min_section_words >= MIN_SECTION_WORDS
    assert decision.ends_cleanly is True


def test_article_substance_blocks_amputated_december_19w_closing_section() -> None:
    """Regression for 2026-12-09 olfactory preprint truncated to 19 words in final H2."""
    draft = (
        _good_article().rstrip()
        + "\n\n## Qué queda fuera del alcance\n\n"
        + "Aunque el trabajo demuestra que es posible predecir y diseñar "
        + "percepciones olfativas en este modelo, conviene mantener la cautela.\n"
    )
    decision = evaluate_article_substance(draft)
    assert decision.ok is False
    assert any("Qué queda fuera del alcance" in r for r in decision.reasons)
    assert decision.short_sections[0].words < MIN_SECTION_WORDS


def test_article_substance_blocks_short_263w_stub() -> None:
    """Regression for 2026-12-04 axolotl post truncated to 263 words."""
    stub = (
        "---\ntitle: Ajolote\n---\n\n"
        f"{_good_paragraph(80)}\n\n"
        "## El papel invisible de los nervios\n\n"
        f"{_good_paragraph(90)}\n\n"
        "## Qué hicieron y qué encontraron\n\n"
        f"{_good_paragraph(90)}\n"
    )
    decision = evaluate_article_substance(stub)
    assert decision.ok is False
    assert decision.word_count < MIN_PUBLISHABLE_WORDS
    assert any("cuerpo demasiado breve" in r for r in decision.reasons)


def test_article_substance_blocks_missing_structure_and_abrupt_ending() -> None:
    draft = (
        "---\ntitle: Sin estructura\n---\n\n"
        f"## Única sección\n\n{_good_paragraph(500).rstrip('.')}\n"
    )
    decision = evaluate_article_substance(draft)
    assert decision.ok is False
    assert decision.h2_count == 1
    assert decision.ends_cleanly is False
    assert any("estructura insuficiente" in r for r in decision.reasons)
    assert any("cierre truncado" in r for r in decision.reasons)


def test_article_substance_ignores_trailing_bare_source_url_footer() -> None:
    draft = (
        _good_article().rstrip()
        + "\n\nFuente: https://www.wired.com/story/kernel-panic-example/\n"
    )
    decision = evaluate_article_substance(draft)
    assert decision.ok is True
    assert decision.ends_cleanly is True
