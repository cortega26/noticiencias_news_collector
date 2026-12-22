from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

CANONICAL_PUBLIC_CATEGORIES = (
    "CIENCIA",
    "SALUD",
    "TECNOLOGÍA",
    "EDITORIAL",
    "ASTRONOMÍA",
    "FÍSICA",
    "QUÍMICA",
    "MATEMÁTICA",
    "BIOLOGÍA",
    "ARQUEOLOGÍA",
)

PUBLIC_CATEGORY_LABELS = {
    "CIENCIA": "Ciencia",
    "SALUD": "Salud",
    "TECNOLOGÍA": "Tecnología",
    "EDITORIAL": "Editorial",
    "ASTRONOMÍA": "Astronomía",
    "FÍSICA": "Física",
    "QUÍMICA": "Química",
    "MATEMÁTICA": "Matemática",
    "BIOLOGÍA": "Biología",
    "ARQUEOLOGÍA": "Arqueología",
}

_NORMALIZED_CANONICAL_LABELS = {
    "CIENCIA": "CIENCIA",
    "SALUD": "SALUD",
    "TECNOLOGIA": "TECNOLOGÍA",
    "EDITORIAL": "EDITORIAL",
    "ASTRONOMIA": "ASTRONOMÍA",
    "FISICA": "FÍSICA",
    "QUIMICA": "QUÍMICA",
    "MATEMATICA": "MATEMÁTICA",
    "BIOLOGIA": "BIOLOGÍA",
    "ARQUEOLOGIA": "ARQUEOLOGÍA",
}

GENERIC_CATEGORIES = {
    "",
    "other",
    "unknown",
    "general",
    "science",
    "ciencia",
    "multidisciplinary",
    "biology",
    "biologia",
    "life_science",
    "life_sciences",
}

GENERIC_SOURCE_CATEGORIES = GENERIC_CATEGORIES | {
    "popular_science",
    "community_science",
}

DIRECT_CATEGORY_MAP = {
    "health": "SALUD",
    "salud": "SALUD",
    "medicine": "SALUD",
    "medical": "SALUD",
    "medicina": "SALUD",
    "public_health": "SALUD",
    "salud_publica": "SALUD",
    "technology": "TECNOLOGÍA",
    "tecnologia": "TECNOLOGÍA",
    "tech": "TECNOLOGÍA",
    "artificial_intelligence": "TECNOLOGÍA",
    "inteligencia_artificial": "TECNOLOGÍA",
    "ai": "TECNOLOGÍA",
    "ia": "TECNOLOGÍA",
    "software": "TECNOLOGÍA",
    "engineering": "TECNOLOGÍA",
    "ingenieria": "TECNOLOGÍA",
    "digital": "TECNOLOGÍA",
    "space": "ASTRONOMÍA",
    "espacio": "ASTRONOMÍA",
    "astronomy": "ASTRONOMÍA",
    "astronomia": "ASTRONOMÍA",
    "astrophysics": "ASTRONOMÍA",
    "astrofisica": "ASTRONOMÍA",
    "physics": "FÍSICA",
    "fisica": "FÍSICA",
    "chemistry": "QUÍMICA",
    "quimica": "QUÍMICA",
    "mathematics": "MATEMÁTICA",
    "math": "MATEMÁTICA",
    "matematica": "MATEMÁTICA",
    "archaeology": "ARQUEOLOGÍA",
    "arqueologia": "ARQUEOLOGÍA",
    "human_evolution": "ARQUEOLOGÍA",
    "editorial": "EDITORIAL",
    "opinion": "EDITORIAL",
    "opinion_piece": "EDITORIAL",
    "analysis": "EDITORIAL",
    "analisis": "EDITORIAL",
    "commentary": "EDITORIAL",
    "comentario": "EDITORIAL",
    "policy": "EDITORIAL",
    "politica": "EDITORIAL",
    "popular_science": "CIENCIA",
    "community_science": "CIENCIA",
}

FIRST_PARTY_HOSTS = {"noticiencias.com", "www.noticiencias.com"}
FIRST_PARTY_SOURCE_IDS = {"noticiencias", "noticiencias_editorial"}
FIRST_PARTY_NAME_PATTERNS = ("noticiencias", "equipo editorial", "equipo de salud")

# Only these labels are broad enough that the outlet's category can hide the
# article's real domain (plan 170). Specific labels (software, physics, ...)
# and first-party editorial sources keep their direct mapping.
BROAD_SOURCE_CATEGORIES = frozenset({"technology", "tech"})

# Terms are accent-folded, lowercase substrings matched against the article
# text (both English source feeds and Spanish drafts). Keep the list
# evidence-backed; every category requires at least two signal groups
# (`strong` + `supporting`) and positive/negative fixtures before shipping.
CONTENT_CATEGORY_SIGNALS: dict[str, dict[str, tuple[str, ...]]] = {
    "ARQUEOLOGÍA": {
        "strong": (
            "arqueolog",
            "archaeolog",
            "paleoantrop",
            "paleoanthrop",
            "paleontolog",
            "neandertal",
            "neanderthal",
            "hominid",
            "hominin",
            "prehistori",
            " inca ",
        ),
        "supporting": (
            "yacimiento",
            "excavaci",
            "excavat",
            "fosil",
            "fossil",
            " cueva ",
            " cave ",
            "entierro",
            "burial",
            "restos oseos",
            "skeletal",
            "skeleton",
            "esqueleto",
            "hominino",
            " spear ",
            " lanza ",
            "stone tool",
            "artifact",
            "artefacto",
            "sacrific",
            "shoulder blade",
            "bone found",
        ),
    },
    "ASTRONOMÍA": {
        "strong": (
            "cosmolog",
            "energia oscura",
            "dark energy",
            "materia oscura",
            "dark matter",
            "supernova",
            "exoplaneta",
            "exoplanet",
            "exoluna",
            "exomoon",
            "agujero negro",
            "black hole",
            "asteroide",
            "asteroid",
            "telescopio",
            "telescope",
            "observatorio",
            "observatory",
            "galaxia",
            "galaxy",
            "galaxies",
            "planeta enano",
            "dwarf planet",
            "planeta errante",
            "rogue planet",
            "nube marciana",
            "cloud on mars",
            "volcan marciano",
            "arsia mons",
            "mars rock",
            "martian",
            "nebulosa",
            "nebula",
            "cometa",
            "comet",
            "eclipse solar",
            "solar eclipse",
            "mars odyssey",
        ),
        "supporting": (
            "universo",
            "universe",
            "cosmos",
            " orbita",
            " orbit",
            "estelar",
            "stellar",
            "estrella",
            " star ",
            " stars ",
            "astronom",
            "lambda cdm",
            "fondo cosmico",
            "cosmic microwave",
            " marte ",
            " mars ",
            "marciana",
            "james webb",
            "hubble",
            "vera c rubin",
            "red planet",
            "planeta",
            "planet",
        ),
    },
    "SALUD": {
        "strong": (
            "heart disease",
            "enfermedad cardiaca",
            "cardiovascular",
            "clinical trial",
            "ensayo clinico",
            "guia clinica",
            "clinical guideline",
            "disease guideline",
            "alzheimer",
            "dengue",
            "malaria",
            "diabetes",
            " cancer ",
            "vaccine",
            "vacuna",
            "chemotherapy",
            "quimioterapia",
            "antibiotic",
            "antibiotico",
            "obesity",
            "obesidad",
            "paciente",
            "patient",
        ),
        "supporting": (
            " doctor",
            " medico",
            "hospital",
            "treatment",
            "tratamiento",
            "diagnosis",
            "diagnostico",
            "prevention",
            "prevencion",
            "symptom",
            "sintoma",
            "risk factor",
            "riesgo cardiaco",
            "blood pressure",
            "presion arterial",
            "cholesterol",
            "colesterol",
            "therapy",
            "terapia",
            "mortality",
            "mortalidad",
            "epidemic",
            "outbreak",
            " brote ",
        ),
    },
    "FÍSICA": {
        "strong": (
            "quantum theory",
            "quantum mechanics",
            "mecanica cuantica",
            "fisica cuantica",
            "quantum superposition",
            "superposicion cuantica",
            "ultracold atom",
            "atomos ultrafr",
            "particle accelerator",
            "acelerador de particulas",
            "boson",
            "fermion",
            "entrelazamiento cuantico",
            "superconductor",
        ),
        "supporting": (
            "photon",
            "foton",
            "electron",
            "qubit",
            "wave function",
            "funcion de onda",
            "tunneling",
            "efecto tunel",
            "gravity",
            "gravedad",
            "relativity",
            "relatividad",
            "physics",
            "fisica",
            "particle",
            "particula",
            " atom",
            " atomo",
        ),
    },
    "QUÍMICA": {
        "strong": (
            "catalyst",
            "catalizador",
            "catalysis",
            "catalisis",
            "chemical reaction",
            "reaccion quimica",
            "molecular synthesis",
            "sintesis quimica",
            "electride",
            "electrido",
            "graphene",
            "grafeno",
            "chemists",
            "quimicos",
        ),
        "supporting": (
            "molecule",
            "molecula",
            "compound",
            "compuesto",
            "solvent",
            "disolvente",
            "crystal",
            "cristal",
            "recyclable plastic",
            "plastico reciclable",
            "carbon dioxide",
            "dioxido de carbono",
            "reaction",
            "reaccion",
        ),
    },
    "CIENCIA": {
        "strong": (
            "acidificacion oceanica",
            "ocean acidification",
            "acidez corrosiva",
            "corrosive conditions",
            "hielo marino",
            "sea ice",
            "oceano austral",
            "southern ocean",
            "blanqueamiento de coral",
            "coral bleaching",
            "arrecife de coral",
            "coral reef",
            "glaciar",
            "glacier",
            "permafrost",
            "turbera",
            "peatland",
            "corriente oceanica",
            "circulacion oceanica",
            "ocean circulation",
            "ocean change",
            "el nino",
            "acuifero",
            "aquifer",
        ),
        "supporting": (
            "artico",
            "arctic",
            "antartid",
            "antarctic",
            "antarctica",
            "salinidad",
            "saltier",
            "salinity",
            "oceano",
            "ocean",
            "ecosistema",
            "ecosystem",
            "tundra",
            "pesqueria",
            "fisheries",
            "biodiversidad",
            "biodiversity",
            "calentamiento global",
            "global warming",
            "cambio climatico",
            "climate change",
            "nivel del mar",
            "sea level",
            "carbono",
            "carbon",
        ),
    },
}

CONTENT_OVERRIDE_MIN_SIGNAL_GROUPS = 2


@dataclass(frozen=True)
class ContentSignalMatch:
    category: str
    groups: tuple[str, ...]
    signals: tuple[str, ...]


def normalize_raw_category(value: Any) -> str:
    if value is None:
        return ""

    text = str(value).strip().casefold()
    if not text:
        return ""

    ascii_text = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(char for char in ascii_text if not unicodedata.combining(char))
    ascii_text = re.sub(r"[^a-z0-9]+", "_", ascii_text)
    return ascii_text.strip("_")


def is_generic_source_category(value: Any) -> bool:
    return normalize_raw_category(value) in GENERIC_SOURCE_CATEGORIES


def is_broad_source_category(value: Any) -> bool:
    return normalize_raw_category(value) in BROAD_SOURCE_CATEGORIES


def requires_content_classification(value: Any, *, allow_editorial: bool) -> bool:
    """True when a normalized source/metadata label is too broad to direct-map.

    Generic source labels (``popular_science``, ``multidisciplinary``,
    ``biology``, ``science``, ...) and broad third-party labels
    (``technology``, ``tech``) must be classified from the article's actual
    content rather than blindly mapped to ``Ciencia`` or ``Tecnología``.
    First-party editorial sources keep direct mapping for explicit labels.
    """
    normalized = normalize_raw_category(value)
    if normalized in GENERIC_SOURCE_CATEGORIES:
        return True
    return not allow_editorial and normalized in BROAD_SOURCE_CATEGORIES


def _normalize_content_text(value: str) -> str:
    """Fold accents/case and collapse punctuation for signal matching."""
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return f" {text.strip()} "


def match_content_signals(
    *,
    title: str,
    summary: str,
    content: str = "",
) -> ContentSignalMatch | None:
    """Return the first content category that reaches the minimum signal groups.

    Pure: no I/O. ``content`` is truncated to the first 2,000 characters so a
    long body cannot accumulate enough stray terms on its own.
    """
    haystack = _normalize_content_text(f"{title}\n{summary}\n{content[:2000]}")

    for category, groups in CONTENT_CATEGORY_SIGNALS.items():
        matched_groups: list[str] = []
        matched_signals: list[str] = []
        for group_name, terms in groups.items():
            hits = [term for term in terms if term in haystack]
            if hits:
                matched_groups.append(group_name)
                matched_signals.extend(hits)

        if len(matched_groups) >= CONTENT_OVERRIDE_MIN_SIGNAL_GROUPS:
            return ContentSignalMatch(
                category=category,
                groups=tuple(matched_groups),
                signals=tuple(matched_signals),
            )

    return None


def detect_content_category(
    *,
    title: str,
    summary: str,
    content: str = "",
) -> str | None:
    """Return the canonical category implied by the content, if any."""
    match = match_content_signals(title=title, summary=summary, content=content)
    return match.category if match else None


def canonicalize_category_label(value: str | None) -> str | None:
    if not value:
        return None

    text = unicodedata.normalize("NFKD", str(value).strip().upper())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^A-Z]+", "_", text).strip("_")
    return _NORMALIZED_CANONICAL_LABELS.get(text)


def get_allowed_classifier_categories(*, allow_editorial: bool) -> tuple[str, ...]:
    if allow_editorial:
        return CANONICAL_PUBLIC_CATEGORIES
    return tuple(
        category for category in CANONICAL_PUBLIC_CATEGORIES if category != "EDITORIAL"
    )


def is_first_party_editorial_source(
    *,
    source_url: str | None = None,
    source_name: str | None = None,
    source_id: str | None = None,
) -> bool:
    if source_url:
        host = urlparse(source_url).netloc.casefold()
        if host in FIRST_PARTY_HOSTS:
            return True

    normalized_source_id = normalize_raw_category(source_id)
    if normalized_source_id in FIRST_PARTY_SOURCE_IDS:
        return True

    lowered_name = str(source_name or "").strip().casefold()
    return bool(lowered_name) and any(
        pattern in lowered_name for pattern in FIRST_PARTY_NAME_PATTERNS
    )
