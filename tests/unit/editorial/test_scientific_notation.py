"""Plan 274: deterministic Unicode scientific notation formatting."""

from __future__ import annotations

import pytest

from news_collector.editorial.scientific_notation import (
    format_scientific_notation,
    to_subscript,
    to_superscript,
)
from news_collector.editorial.source_integrity import strip_inline_latex


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("El N2O y el CO2 suben", "El N₂O y el CO₂ suben"),
        ("Agua H2O, metano CH4 y ozono O3", "Agua H₂O, metano CH₄ y ozono O₃"),
        ("H2O2 y H2SO4", "H₂O₂ y H₂SO₄"),
        ("C6H12O6 y C2H5OH", "C₆H₁₂O₆ y C₂H₅OH"),
        ("Emisiones de CO2eq y CO2e", "Emisiones de CO₂eq y CO₂e"),
        ("Óxidos NOx y SOx", "Óxidos NOₓ y SOₓ"),
        ("Ca2+ y Cl- en disolución", "Ca²⁺ y Cl⁻ en disolución"),
        ("NH4+ y H3O+", "NH₄⁺ y H₃O⁺"),
        ("10 m2 y 25 m3", "10 m² y 25 m³"),
        ("kg/m3 y cm2", "kg/m³ y cm²"),
        ("s^-1 y cm^3", "s⁻¹ y cm³"),
        ("10^-5 y 10^5", "10⁻⁵ y 10⁵"),
        ("N₂O y CO₂ ya formateados", "N₂O y CO₂ ya formateados"),
    ],
)
def test_formats_common_formulas_units_and_exponents(raw: str, expected: str) -> None:
    assert format_scientific_notation(raw) == expected


def test_is_idempotent() -> None:
    once = format_scientific_notation("N2O, CO2, H2O, m3, 10^-5, Ca2+")
    assert format_scientific_notation(once) == once


@pytest.mark.parametrize(
    "token",
    [
        "M72",
        "AS01E",
        "M87",
        "DP2",
        "NS1",
        "ED138",
        "Y6",
        "S8",
        "V3",
        "M31",
        "COVID-19",
        "G20",
        "O2O",
        "C3PO",
    ],
)
def test_leaves_unrelated_codes_and_acronyms_untouched(token: str) -> None:
    assert format_scientific_notation(f"El código {token} aparece aquí") == (
        f"El código {token} aparece aquí"
    )


def test_protects_urls_markdown_destinations_code_and_html() -> None:
    text = (
        "Ver https://example.com/N2O y `CO2` y ```\nN2O\n``` "
        "y [N2O](https://noticiencias.com/CO2/) "
        "y <!-- CO2 --> y <span data-formula='CH4'>H2O</span>"
    )
    expected = (
        "Ver https://example.com/N2O y `CO2` y ```\nN2O\n``` "
        "y [N₂O](https://noticiencias.com/CO2/) "
        "y <!-- CO2 --> y <span data-formula='CH4'>H₂O</span>"
    )
    assert format_scientific_notation(text) == expected


def test_empty_and_non_matching_text_is_unchanged() -> None:
    assert format_scientific_notation("") == ""
    assert format_scientific_notation("Texto sin fórmulas") == "Texto sin fórmulas"


def test_subscript_and_superscript_helpers() -> None:
    assert to_subscript("2+") == "₂₊"
    assert to_subscript("abcdefghijklmnoprstuvx") == ("ₐbcdₑfgₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ")
    assert to_subscript("Q") == "Q"
    assert to_superscript("-5") == "⁻⁵"
    assert to_superscript("−5") == "⁻⁵"
    assert to_superscript("2+") == "²⁺"
    assert to_superscript("q") == "q"


def test_strip_inline_latex_preserves_scripts_as_unicode() -> None:
    assert (
        strip_inline_latex(r"Testing $\Lambda$CDM with $\tau$ and $CO_2$ measurements")
        == "Testing ΛCDM with τ and CO₂ measurements"
    )
    assert strip_inline_latex(r"Una concentración de $H_2O$ y $CO_{2}$") == (
        "Una concentración de H₂O y CO₂"
    )
    assert strip_inline_latex(r"Un límite de $10^{-5}$ y $^{14}C$") == (
        "Un límite de 10⁻⁵ y ¹⁴C"
    )
    assert strip_inline_latex(r"Niveles de $N_2O$ y $H_2SO_4$") == (
        "Niveles de N₂O y H₂SO₄"
    )
    assert (
        strip_inline_latex("Un fondo de $10 millones y un coste de $500 por unidad")
        == "Un fondo de $10 millones y un coste de $500 por unidad"
    )
