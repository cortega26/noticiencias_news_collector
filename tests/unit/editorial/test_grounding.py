"""Grounding rules (advisory). The 2315 fixture reproduces the defects that
shipped in the bioRxiv alginate article (see docs/editorial_grounding_check.md)."""

from news_collector.editorial.grounding import (
    ERROR,
    WARN,
    check_grounding,
    extract_claim_segments,
    normalize_text_hygiene,
)

SOURCE = (
    "Pluripotent stem cell-derived islets (SC-islets) are a promising source of "
    "insulin-producing tissue for type 1 diabetes. We encapsulated SC-islets in "
    "high concentration alginate beads made by emulsion and cultured them for 25 "
    "days. Cell recovery was 91 ± 3 % versus 60 ± 10 % for unencapsulated "
    "SC-islets. Transplanted SC-islets kept secreting human C-peptide up to day "
    "98 post-transplant. This is a preprint that has not been peer reviewed. "
) * 4  # long enough to pass MIN_SOURCE_CHARS


def _post(**fields):
    front = "\n".join(f"{k}: {v}" for k, v in fields.pop("meta", {}).items())
    body = fields.pop("body", "Texto neutro sin cifras.")
    return f"---\n{front}\n---\n\n{body}\n"


def kinds(report, severity=None):
    return {f.kind for f in report.findings if severity in (None, f.severity)}


def test_clean_article_has_no_findings():
    md = _post(
        meta={"title": "Microesferas de alginato protegen islotes"},
        body="La recuperación celular fue del 91 ± 3 %, frente al 60 ± 10 %, tras 25 días.",
    )
    assert check_grounding(md, SOURCE).findings == []


def test_2315_defects_are_detected():
    md = _post(
        meta={
            "excerpt": "Se producen miles de células por lote",
            "why_it_matters": "Afecta a millones de personas en América Latina",
        },
        body=(
            "Los resultados en roedores inmunodeficientes muestran menos fibrosis. "
            "Requiere manufactura GMP. Además, cada bead‑ de alginato…"
        ),
    )
    r = check_grounding(md, SOURCE)
    assert "vague_quantifier" in kinds(r, ERROR)
    assert {"scope_claim", "hygiene"} <= kinds(r, WARN)
    labels = " ".join(f.detail for f in r.findings)
    for expected in ("miles", "millones", "roedores", "fibrosis", "GMP", "bead"):
        assert expected in labels
    assert "U+202F" in labels and "U+2011" in labels


def test_number_missing_from_source_is_an_error_and_taints_fact_check():
    md = (
        "---\nfact_check:\n"
        "  - label: La recuperación fue del 95 %.\n    status: confirmed\n---\nCuerpo."
    )
    r = check_grounding(md, SOURCE)
    assert any(f.kind == "number" and "95" in f.detail for f in r.errors)
    assert "fact_check" in kinds(r, WARN)


def test_number_formats_and_number_words_are_grounded():
    src = SOURCE + " There were 1,500 patients and twenty participants over 4.5 years."
    md = _post(body="Participaron 1.500 pacientes y 20 personas durante 4,5 años.")
    assert check_grounding(md, src).findings == []


def test_english_scale_words_ground_their_spanish_translation():
    """Run 253 (2026-12-08): "4.1 billion years" is "4.100 millones de años"."""
    src = SOURCE + " It is at least 4.1 billion years old, from 4 billion years ago."
    md = _post(
        body="Tiene al menos 4.100 millones de años; hace 4000 millones de años."
    )
    assert "number" not in kinds(check_grounding(md, src), ERROR)


def test_scaled_source_figures_do_not_ground_other_numbers():
    src = SOURCE + " About 2.5 million people and 1,500 thousand tons."
    md = _post(body="Unos 3.500 millones de personas.")
    assert "number" in kinds(check_grounding(md, src), ERROR)


def test_space_grouped_thousands_match_source_digits():
    src = SOURCE + " The model has 30000 parameters."
    md = _post(body="Tiene 30 000 parámetros.")
    assert "number" not in kinds(check_grounding(md, src), ERROR)


def test_figure_followed_by_millones_is_not_a_vague_quantifier():
    md = _post(body="Unos 2,2 millones y treinta mil millones de casos.")
    r = check_grounding(md, SOURCE + " 2.2 30000")
    assert "vague_quantifier" not in kinds(r)


def test_vague_quantifier_allowed_when_source_has_equivalent():
    md = _post(body="Miles de participantes.")
    assert "vague_quantifier" not in kinds(
        check_grounding(md, SOURCE + " thousands of")
    )


def test_latam_framing_allowed_in_why_it_matters_only():
    ok = _post(meta={"why_it_matters": "Relevante en América Latina"})
    bad = _post(body="Relevante en América Latina")
    assert "scope_claim" not in kinds(check_grounding(ok, SOURCE))
    assert "scope_claim" in kinds(check_grounding(bad, SOURCE))
    assert "scope_claim" not in kinds(
        check_grounding(bad, SOURCE, allow_terms=["América Latina / Latinoamérica"])
    )


def test_overclaim_lexicon_is_a_warning():
    r = check_grounding(
        _post(body="Un avance revolucionario y sin precedentes."), SOURCE
    )
    assert kinds(r) == {"overclaim"} and not r.errors


def test_short_or_missing_source_is_skipped_not_alarmed():
    r = check_grounding(_post(body="Cifra 999."), "corto")
    assert r.findings == [] and r.skipped_reason == "source_too_short"
    assert check_grounding("x", "").skipped_reason == "source_too_short"


def test_hygiene_repair_is_deterministic():
    text = "a‑b c d e​f"
    assert normalize_text_hygiene(text) == "a-b c d ef"


def test_invalid_frontmatter_falls_back_to_body_only():
    segs = extract_claim_segments("---\n: : bad: [\n---\nCuerpo con 12.")
    assert segs == [("body", "Cuerpo con 12.")]


def test_stage_details_is_compact_and_errors_first():
    md = _post(
        meta={"title": "T"},
        body="Cifra 999. Avance revolucionario.",
    )
    d = check_grounding(md, SOURCE).stage_details(top=1)
    assert d["errors"] >= 1 and d["findings"][0]["severity"] == ERROR
    assert d["by_kind"]["overclaim"] == 1


def test_glossary_and_sources_are_not_checked():
    md = (
        "---\nglossary:\n  - term: x\n    definition: 5000 millones\n"
        "sources:\n  - title: t\n    date: '2026-09-12'\n---\nCuerpo."
    )
    assert check_grounding(md, SOURCE).findings == []


def test_grouped_thousands_do_not_ground_a_decimal_reading():
    src = SOURCE + " There were 1,500 patients."
    md = _post(body="Participaron 1,5 pacientes.")
    assert any(f.kind == "number" for f in check_grounding(md, src).errors)
    assert "number" not in kinds(check_grounding(_post(body="Hubo 1.500."), src))


def test_overclaim_translated_from_the_source_is_not_flagged():
    md = _post(body="Un resultado sin precedentes.")
    assert "overclaim" not in kinds(
        check_grounding(md, SOURCE + " an unprecedented result")
    )
    assert "overclaim" in kinds(check_grounding(md, SOURCE))


def test_repair_text_hygiene_counts_replaced_characters():
    from news_collector.editorial.grounding import repair_text_hygiene

    assert repair_text_hygiene("5 % y co‑op​") == ("5 % y co-op", 3)
    assert repair_text_hygiene("limpio") == ("limpio", 0)


def test_build_source_text_dedupes_summary_contained_in_content():
    from news_collector.editorial.grounding import build_source_text

    a = {"title": "T", "content": "cuerpo con resumen", "summary": "resumen"}
    assert build_source_text(a) == "T\ncuerpo con resumen"
    b = {"title": "T", "content": "cuerpo", "summary": "otro"}
    assert build_source_text(b) == "T\ncuerpo\notro"
    assert build_source_text({}) == ""


def test_pr_section_lists_errors_first_and_truncates():
    from news_collector.editorial.grounding import format_pr_section

    assert format_pr_section(check_grounding(_post(body="Todo 91."), SOURCE)) == ""
    md = _post(
        body=" ".join(f"Cifra {n}00." for n in range(1, 13)) + " Avance revolucionario."
    )
    section = format_pr_section(check_grounding(md, SOURCE), limit=3)
    assert section.startswith("## Verificación de grounding (advisory)")
    assert "12 errores y 1 avisos" in section
    assert section.count("\n- **number**") == 3 and "10 hallazgos más" in section
    assert (
        "overclaim" not in section.split("y 10 más")[0]
    )  # warnings ranked after errors


def test_pr_section_neutralises_markdown_from_generated_text():
    from news_collector.editorial.grounding import format_pr_section

    md = _post(body="Contacto @alguien <!-- oculto [x](http://evil) 777 `tick`\nsalto.")
    section = format_pr_section(check_grounding(md, SOURCE))
    line = next(x for x in section.splitlines() if x.startswith("- **number**"))
    snippet = line.split(" — ", 1)[1]
    assert snippet.startswith("`") and snippet.endswith("`")  # inert code span
    assert "`tick`" not in snippet and "\n" not in snippet
    assert "<!--" in snippet and "](http://evil)" in snippet  # kept, but inert


def test_replica_scope_and_boilerplate_alt_warn_on_2451_shape():
    md = (
        "---\n"
        "title: Pergaminos y plomo\n"
        "image_alt: Ilustración editorial relacionada con Pergaminos y plomo\n"
        "requires_uncertainty_note: true\n"
        "uncertainty_note: Los resultados se obtuvieron con pergaminos modernos "
        "elaborados en laboratorio; aún no se ha probado la técnica en los "
        "auténticos rollos de Herculano.\n"
        "summary_points:\n"
        "  - Al escanear los rollos en busca de plomo, lograron separar las "
        "láminas y recuperar palabras legibles.\n"
        "---\n\nTexto neutro sin cifras.\n"
    )
    r = check_grounding(md, SOURCE)
    assert r.errors == []
    by_kind = {}
    for f in r.warnings:
        by_kind.setdefault(f.kind, []).append(f.field)
    assert by_kind.get("replica_scope") == ["summary_points[0]"]
    assert by_kind.get("hero_alt") == ["image_alt"]


def test_replica_scope_and_alt_silent_when_fixed():
    md = (
        "---\n"
        "title: Pergaminos y plomo\n"
        "image_alt: Fotografía comparativa de dos rollos réplica de papiro, "
        "sin carbonizar (a) y carbonizado (b).\n"
        "requires_uncertainty_note: true\n"
        "uncertainty_note: Los resultados se obtuvieron con pergaminos modernos "
        "elaborados en laboratorio; aún no se ha probado la técnica en los "
        "auténticos rollos de Herculano.\n"
        "summary_points:\n"
        "  - Al escanear las réplicas en busca de plomo, lograron separar las "
        "láminas y recuperar palabras de los textos de prueba.\n"
        "---\n\nTexto neutro sin cifras.\n"
    )
    assert check_grounding(md, SOURCE).findings == []


def test_good_alt_is_not_flagged():
    md = _post(
        meta={
            "title": "Algo",
            "image_alt": "Microfotografía de islotes encapsulados en beads de alginato.",
        },
        body="Texto neutro sin cifras.",
    )
    assert check_grounding(md, SOURCE).findings == []
