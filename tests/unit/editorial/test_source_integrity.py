"""Plan 211: source and claim integrity rules, with the real defects of the
2026-11-08 content PRs (#406, #402, #398, #391) as fixtures."""

from __future__ import annotations

from datetime import date

from news_collector.editorial.source_integrity import (
    downgrade_unattributed_certainty,
    find_name_inconsistencies,
    find_second_person_address,
    ground_sources,
    strip_inline_latex,
    strip_leading_headline_line,
    strip_stray_hashtags,
)

SCIENCE_NEWS = "https://sciencenews.org/article/evidence-dinosaur-blood-fossilize"
ARTICLE_DATE = date(2026, 11, 6)
EVIDENCE = (
    "Tiny microstructures ... researchers report November 2 in the Proceedings of "
    "the National Academy of Sciences. See https://www.biorxiv.org/content/10.1101/xyz "
    "and the paper at doi.org/10.1073/pnas.2614248123."
)


def _ground(sources, **overrides):
    kwargs = dict(
        source_url=SCIENCE_NEWS,
        source_title="This may be the best evidence yet",
        source_publisher="Science News",
        evidence_text=EVIDENCE,
        article_date=ARTICLE_DATE,
    )
    kwargs.update(overrides)
    return ground_sources(sources, **kwargs)


# --- ground_sources ---------------------------------------------------------


def test_invented_doi_and_university_homepage_are_dropped_as_in_pr_406() -> None:
    result = _ground(
        [
            {
                "title": "This may be the best evidence yet that dinosaur blood can fossilize",
                "url": SCIENCE_NEWS,
                "publisher": "Science News",
                "date": "2024-11-02",
            },
            {
                "title": "Molecular evidence for preservation of heme",
                "url": "https://doi.org/10.1073/pnas.2407389121",
            },
            {"title": "Curtin University research", "url": "https://www.curtin.edu.au"},
        ]
    )

    assert [s["url"] for s in result.sources] == [SCIENCE_NEWS]
    assert result.dropped == [
        "https://doi.org/10.1073/pnas.2407389121",
        "https://www.curtin.edu.au",
    ]
    # The primary source's 2024 date is two years before the article.
    assert "date" not in result.sources[0]
    assert result.changed


def test_doi_present_in_the_evidence_is_kept() -> None:
    result = _ground(
        [{"title": "Paper", "url": "https://doi.org/10.1073/pnas.2614248123"}]
    )

    urls = [s["url"] for s in result.sources]
    assert "https://doi.org/10.1073/pnas.2614248123" in urls
    assert result.dropped == []


def test_registered_doi_of_a_versioned_preprint_link_is_kept() -> None:
    """Plan 244: evidence cites the bioRxiv RSS link; the source cites the DOI."""
    result = _ground(
        [{"title": "Preprint", "url": "https://doi.org/10.64898/2026.11.18.767653"}],
        evidence_text="Read https://biorxiv.org/content/10.64898/2026.11.18.767653v1?rss=1",
    )

    assert result.dropped == []


def test_url_present_in_evidence_is_kept_ignoring_scheme_www_and_query() -> None:
    result = _ground(
        [{"title": "Preprint", "url": "http://biorxiv.org/content/10.1101/xyz?rss=1"}]
    )

    assert result.dropped == []


def test_url_prefix_of_evidence_url_is_dropped() -> None:
    invented = "https://example.org/study/1"
    result = _ground(
        [{"title": "Invented prefix", "url": invented}],
        evidence_text="Record: https://example.org/study/12345.",
    )

    assert result.dropped == [invented]
    assert all(source["url"] != invented for source in result.sources)


def test_truncated_doi_prefix_of_evidence_doi_is_dropped() -> None:
    invented = "https://doi.org/10.1038/s41586-026"
    result = _ground(
        [{"title": "Invented DOI prefix", "url": invented}],
        evidence_text="The paper DOI is 10.1038/s41586-026-09999-1.",
    )

    assert result.dropped == [invented]
    assert all(source["url"] != invented for source in result.sources)


def test_exact_normalized_urls_and_complete_dois_are_kept() -> None:
    sources = [
        {"title": "Study", "url": "http://example.org/study/12345/"},
        {
            "title": "Paper in prose",
            "url": "https://doi.org/10.1038/s41586-026-09999-1",
        },
        {"title": "Paper in URL", "url": "https://doi.org/10.1016/j.cell.2026.02.002"},
    ]
    result = _ground(
        sources,
        evidence_text=(
            "See HTTPS://www.example.org/study/12345/?utm_source=feed. "
            "The complete DOI is (10.1038/s41586-026-09999-1.). "
            "Also see https://doi.org/10.1016/j.cell.2026.02.002."
        ),
    )

    assert result.dropped == []
    assert [source["url"] for source in result.sources] == [
        source["url"] for source in sources
    ]


def test_primary_source_is_added_when_every_generated_source_is_dropped() -> None:
    result = _ground([{"title": "Invented", "url": "https://example.org/made-up"}])

    assert result.primary_added
    assert result.sources == [
        {
            "title": "This may be the best evidence yet",
            "url": SCIENCE_NEWS,
            "publisher": "Science News",
        }
    ]


def test_plausible_recent_date_is_kept_and_future_or_stale_dates_are_removed() -> None:
    recent = _ground([{"title": "T", "url": SCIENCE_NEWS, "date": "2026-11-02"}])
    future = _ground([{"title": "T", "url": SCIENCE_NEWS, "date": "2026-11-09"}])
    stale = _ground([{"title": "T", "url": SCIENCE_NEWS, "date": "2024-11-02"}])
    junk = _ground([{"title": "T", "url": SCIENCE_NEWS, "date": "noviembre"}])

    assert recent.sources[0]["date"] == "2026-11-02"
    assert not recent.changed
    for result in (future, stale, junk):
        assert "date" not in result.sources[0]
        assert result.dates_removed


def test_ground_sources_does_not_mutate_its_input() -> None:
    original = [{"title": "T", "url": SCIENCE_NEWS, "date": "2024-11-02"}]

    _ground(original)

    assert original == [{"title": "T", "url": SCIENCE_NEWS, "date": "2024-11-02"}]


# --- downgrade_unattributed_certainty --------------------------------------


def test_categorical_confirmed_claims_become_uncertain_under_a_caveat() -> None:
    items, downgraded = downgrade_unattributed_certainty(
        [
            {
                "label": "Es la prueba química más antigua y sólida de sangre fosilizada",
                "status": "confirmed",
            },
            {
                "label": "La vía microbiota-AhR-microglía explica el sesgo sexual",
                "status": "confirmed",
            },
            {
                "label": "Análisis elemental detectó hierro, carbono y nitrógeno",
                "status": "confirmed",
            },
        ],
        requires_uncertainty_note=True,
    )

    assert [i["status"] for i in items] == ["uncertain", "uncertain", "confirmed"]
    assert len(downgraded) == 2


def test_no_downgrade_without_an_uncertainty_note_or_for_disputed() -> None:
    claim = [{"label": "Explica el sesgo", "status": "confirmed"}]
    items, downgraded = downgrade_unattributed_certainty(
        claim, requires_uncertainty_note=False
    )
    assert items[0]["status"] == "confirmed" and downgraded == []

    items, downgraded = downgrade_unattributed_certainty(
        [{"label": "Explica el sesgo", "status": "disputed"}],
        requires_uncertainty_note=True,
    )
    assert items[0]["status"] == "disputed" and downgraded == []


# --- body sanitizers -------------------------------------------------------


def test_inline_hashtag_is_stripped_but_headings_and_anchors_are_not() -> None:
    body = (
        "# Título\n\nPublicaciones sin la etiqueta #advancedmaternalage aquí.\n\n"
        "## Sección\n\nVer [ancla](https://x.org/p#seccion) y otra #etiqueta.\n"
    )

    cleaned, count = strip_stray_hashtags(body)

    assert "advancedmaternalage" in cleaned and "#advancedmaternalage" not in cleaned
    assert cleaned.startswith("# Título")
    assert "## Sección" in cleaned
    assert "p#seccion" in cleaned
    assert count == 2


def test_loose_bold_headline_is_removed_as_in_pr_391() -> None:
    body = (
        "**El negocio de la esperanza mitocondrial: cuando la FIV se vende como cura**\n\n"
        "Una mujer holandesa de 46 años viaja a Albania.\n"
    )

    cleaned, removed = strip_leading_headline_line(body)

    assert removed.startswith("**El negocio")
    assert cleaned.startswith("Una mujer holandesa")


def test_loose_plain_headline_is_removed_as_in_pr_398() -> None:
    body = (
        "Un interruptor oculto: Las células madre de tus huesos se adaptan a lesiones\n\n"
        "¿Te has preguntado cómo saben qué hacer?\n"
    )

    cleaned, removed = strip_leading_headline_line(body)

    assert removed is not None
    assert cleaned.startswith("¿Te has preguntado")


def test_real_lead_sentence_and_markdown_structures_are_kept() -> None:
    for body in (
        "La sangre no debería durar 115 millones de años.\n\nSegundo párrafo.\n",
        "## Sección\n\nTexto.\n",
        "- elemento\n\nTexto.\n",
        "Línea corta sin punto\nque continúa en el mismo párrafo.\n\nOtro.\n",
    ):
        cleaned, removed = strip_leading_headline_line(body)
        assert removed is None and cleaned == body


# --- advisory finders -------------------------------------------------------


def test_name_mismatch_between_frontmatter_and_body_is_flagged_as_in_pr_391() -> None:
    flagged = find_name_inconsistencies(
        ["Datos no publicados de 2019 del embriólogo Valeriy Mazur sugieren..."],
        "El embriólogo Pavlo Mazur probó la transferencia pronuclear.",
    )

    assert flagged == ["Valeriy Mazur"]


def test_consistent_or_absent_names_are_not_flagged() -> None:
    assert not find_name_inconsistencies(
        ["Pavlo Mazur lo probó"], "El embriólogo Pavlo Mazur lo probó."
    )
    assert not find_name_inconsistencies(["Kliti Grice lo dijo"], "Texto sin nombres.")


def test_second_person_address_is_reported() -> None:
    hits = find_second_person_address(
        "¿Te has preguntado cómo se reparan los huesos? Las células madre de tus huesos..."
    )

    assert {h.lower() for h in hits} == {"te has preguntado", "tus"}
    assert not find_second_person_address("Las células madre óseas se reparan.")


def test_sources_are_kept_when_there_is_no_primary_source_to_fall_back_on() -> None:
    original = [{"title": "Sin ancla", "url": "https://example.org/made-up"}]

    result = _ground(original, source_url=None, source_title=None)

    assert result.sources == original
    assert not result.changed


# --- Plan 267: base source_date backfill ------------------------------------


def test_source_date_is_filled_on_base_source_when_omitted() -> None:
    result = _ground(
        [
            {"title": "Science News piece", "url": SCIENCE_NEWS},
            {"title": "PNAS paper", "url": "https://doi.org/10.1073/pnas.2614248123"},
        ],
        article_date=date(2026, 12, 16),
        source_date="2026-11-30",
    )

    assert result.source_date_filled is True
    assert result.changed is True
    assert result.sources[0]["date"] == "2026-11-30"
    assert "date" not in result.sources[1]


def test_source_date_replaces_copied_noticiencias_publication_date() -> None:
    result = _ground(
        [
            {
                "title": "Science News piece",
                "url": SCIENCE_NEWS,
                "date": "2026-12-16",
            }
        ],
        article_date=date(2026, 12, 16),
        source_date="2026-11-19",
    )

    assert result.source_date_filled is True
    assert result.sources[0]["date"] == "2026-11-19"


def test_source_date_does_not_overwrite_distinct_plausible_date() -> None:
    result = _ground(
        [
            {
                "title": "Science News piece",
                "url": SCIENCE_NEWS,
                "date": "2026-11-29",
            }
        ],
        article_date=date(2026, 12, 16),
        source_date="2026-11-30",
    )

    assert result.source_date_filled is False
    assert result.changed is False
    assert result.sources[0]["date"] == "2026-11-29"


def test_source_date_is_attached_to_fallback_primary_source() -> None:
    result = _ground(
        [{"title": "Invented", "url": "https://example.org/made-up"}],
        article_date=date(2026, 12, 16),
        source_date="2026-11-30",
    )

    assert result.primary_added is True
    assert result.source_date_filled is True
    assert result.sources == [
        {
            "title": "This may be the best evidence yet",
            "url": SCIENCE_NEWS,
            "publisher": "Science News",
            "date": "2026-11-30",
        }
    ]


def test_verified_old_source_date_matching_ingested_is_kept_without_false_removal() -> (
    None
):
    result = _ground(
        [{"title": "Evergreen piece", "url": SCIENCE_NEWS, "date": "2026-06-01"}],
        article_date=date(2026, 12, 16),
        source_date="2026-06-01",
    )

    assert result.sources[0]["date"] == "2026-06-01"
    assert result.dates_removed == []
    assert result.source_date_filled is False
    assert result.changed is False


def test_implausible_llm_date_on_base_source_is_stripped_then_backfilled() -> None:
    result = _ground(
        [{"title": "Science News piece", "url": SCIENCE_NEWS, "date": "2024-01-01"}],
        article_date=date(2026, 12, 16),
        source_date="2026-11-30",
    )

    assert result.dates_removed == [f"{SCIENCE_NEWS} (2024-01-01)"]
    assert result.source_date_filled is True
    assert result.sources[0]["date"] == "2026-11-30"


def test_future_or_invalid_source_date_is_never_stamped() -> None:
    for bad in ("2026-12-20", "invalid", "2026-11-30xyz"):
        result = _ground(
            [{"title": "Science News piece", "url": SCIENCE_NEWS}],
            article_date=date(2026, 12, 16),
            source_date=bad,
        )
        assert result.source_date_filled is False
        assert "date" not in result.sources[0]


# --- Plan 270: inline LaTeX sanitization ------------------------------------


def test_strip_inline_latex_cleans_arxiv_math_and_preserves_currency() -> None:
    assert (
        strip_inline_latex("Dispu$τ$able: the high cost of a low optical depth")
        == "Dispuτable: the high cost of a low optical depth"
    )
    assert (
        strip_inline_latex(r"Testing $\Lambda$CDM with $\tau$ and $CO_2$ measurements")
        == "Testing ΛCDM with τ and CO2 measurements"
    )
    assert (
        strip_inline_latex("Un fondo de $10 millones y un coste de $500 por unidad")
        == "Un fondo de $10 millones y un coste de $500 por unidad"
    )


def test_ground_sources_sanitizes_inline_latex_in_source_titles() -> None:
    arxiv_url = "https://arxiv.org/abs/2504.16932"
    result = _ground(
        [
            {
                "title": "Dispu$τ$able: the high cost of a low optical depth",
                "url": arxiv_url,
            }
        ],
        evidence_text=f"See {arxiv_url} for optical depth analysis.",
    )

    assert result.latex_sanitized is True
    assert result.changed is True
    assert result.sources[0]["title"] == (
        "Dispuτable: the high cost of a low optical depth"
    )


def test_assign_source_roles_sanitizes_scraped_primary_link_latex() -> None:
    from news_collector.editorial.primary_sources import assign_source_roles

    roled, _ = assign_source_roles(
        [{"title": "Wired story", "url": "https://www.wired.com/story/des"}],
        primary_links=[
            {
                "title": r"Dispu$\tau$able: the high cost of a low optical depth",
                "url": "https://arxiv.org/abs/2504.16932",
            }
        ],
        source_url="https://www.wired.com/story/des",
    )

    primary = [s for s in roled if s["role"] == "primary"]
    assert len(primary) == 1
    assert primary[0]["title"] == "Dispuτable: the high cost of a low optical depth"
