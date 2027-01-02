"""Deterministic Unicode sub/superscript formatting for public article text.

Plan 274. Social networks (Facebook, LinkedIn, X, Bluesky) only accept plain
text and do not interpret HTML ``<sub>``/``<sup>`` or Markdown in posts, so a
formula such as ``N2O`` reaches readers and link cards as plain ASCII. This
pure rule module rewrites a curated set of common chemical formulas, ions,
unit exponents and power notation to Unicode sub/superscripts (``N₂O``,
``CO₂``, ``m²``, ``10⁻⁵``), preserving URLs, Markdown link destinations, code
spans, HTML tags/comments and unrelated codes/acronyms (``M72``, ``AS01E``,
``G87``).

No network, no database, no environment access: the module is safe to call
from any editorial or publication stage and is idempotent.
"""

from __future__ import annotations

import re

SUBSCRIPT_CHARS = str.maketrans(
    "0123456789+-=()" "aehijklmnoprstuvx",
    "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎" "ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ",
)
SUPERSCRIPT_CHARS = str.maketrans(
    "0123456789+-=()" "abcdefghijklmnoprstuvwxyz",
    "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾" "ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ",
)

# Curated formulas/ions only: generic element-shaped tokens would rewrite
# vaccine/world codes (M72, AS01E), galaxy names (M87), business terms (O2O)
# and study identifiers (NS1, DP2). Sorted longest-first at use.
SCIENTIFIC_TOKENS: dict[str, str] = {
    # Neutral molecules and everyday chemistry.
    "C6H12O6": "C₆H₁₂O₆",
    "C2H5OH": "C₂H₅OH",
    "CH3OH": "CH₃OH",
    "H2SO4": "H₂SO₄",
    "CaCO3": "CaCO₃",
    "Na2CO3": "Na₂CO₃",
    "NaHCO3": "NaHCO₃",
    "CO2eq": "CO₂eq",
    "CO2e": "CO₂e",
    "N2O5": "N₂O₅",
    "H2O2": "H₂O₂",
    "HNO3": "HNO₃",
    "C2H6": "C₂H₆",
    "C3H8": "C₃H₈",
    "C4H10": "C₄H₁₀",
    "C6H6": "C₆H₆",
    "CH4": "CH₄",
    "NH3": "NH₃",
    "H2O": "H₂O",
    "N2O": "N₂O",
    "CO2": "CO₂",
    "NO2": "NO₂",
    "NO3": "NO₃",
    "NOx": "NOₓ",
    "SOx": "SOₓ",
    "SO2": "SO₂",
    "SO3": "SO₃",
    "SO4": "SO₄",
    "H2S": "H₂S",
    "SF6": "SF₆",
    "CF4": "CF₄",
    "H2": "H₂",
    "N2": "N₂",
    "O2": "O₂",
    "O3": "O₃",
    "Cl2": "Cl₂",
    "F2": "F₂",
    # Common ions (subscript atom count, superscript charge).
    "Ca2+": "Ca²⁺",
    "Mg2+": "Mg²⁺",
    "Fe2+": "Fe²⁺",
    "Fe3+": "Fe³⁺",
    "NH4+": "NH₄⁺",
    "H3O+": "H₃O⁺",
    "OH-": "OH⁻",
    "Na+": "Na⁺",
    "K+": "K⁺",
    "Cl-": "Cl⁻",
}

_TOKEN_KEYS = sorted(SCIENTIFIC_TOKENS, key=len, reverse=True)
_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(key) for key in _TOKEN_KEYS) + r")"
    r"(?![A-Za-z0-9_])"
)
_UNIT_EXPONENT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(km|hm|dam|dm|cm|mm|µm|μm|nm|m)([23])(?![A-Za-z0-9_])"
)
_CARET_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-zµμ]+)\^([+\-−]?\d+)(?![A-Za-z0-9_])"
)
_NUMERIC_POWER_RE = re.compile(r"(?<![0-9.,])10\^([+\-−]?\d+)(?![0-9A-Za-z_])")
_PROTECTED_RE = re.compile(
    r"(?P<fenced>```[\s\S]*?```|~~~[\s\S]*?~~~)"
    r"|(?P<inline>`[^`\n]*`)"
    r"|(?P<comment><!--[\s\S]*?-->)"
    r"|(?P<tag><[^>\n]+>)"
    r"|(?P<link_dest>\]\([^)\n]*\))"
    r"|(?P<url>https?://[^\s<>'\"`)\]]+)",
    re.IGNORECASE,
)


def to_subscript(text: str) -> str:
    """Map supported characters to Unicode subscripts, leaving others as-is."""
    return str(text).translate(SUBSCRIPT_CHARS)


def to_superscript(text: str) -> str:
    """Map supported characters to Unicode superscripts, leaving others as-is."""
    return str(text).replace("−", "-").translate(SUPERSCRIPT_CHARS)


def _replace_token(match: re.Match[str]) -> str:
    return SCIENTIFIC_TOKENS[match.group(0)]


def _format_segment(segment: str) -> str:
    """Apply scientific token and exponent rewrites to an unprotected span."""
    if not segment:
        return segment
    result = _TOKEN_RE.sub(_replace_token, segment)
    result = _UNIT_EXPONENT_RE.sub(
        lambda match: f"{match.group(1)}{to_superscript(match.group(2))}", result
    )
    result = _CARET_UNIT_RE.sub(
        lambda match: f"{match.group(1)}{to_superscript(match.group(2))}", result
    )
    result = _NUMERIC_POWER_RE.sub(
        lambda match: f"10{to_superscript(match.group(1))}", result
    )
    return result


def format_scientific_notation(text: str) -> str:
    """Normalize scientific formulas/exponents in plain or Markdown text.

    Idempotent: already-formatted Unicode scripts contain no ASCII token match.
    URLs, Markdown link destinations, code fences/inline code, HTML comments
    and tags are protected and returned verbatim.
    """
    if not isinstance(text, str) or not text:
        return text
    parts: list[str] = []
    last = 0
    for match in _PROTECTED_RE.finditer(text):
        if match.start() > last:
            parts.append(_format_segment(text[last : match.start()]))
        parts.append(match.group(0))
        last = match.end()
    if last < len(text):
        parts.append(_format_segment(text[last:]))
    return "".join(parts)
