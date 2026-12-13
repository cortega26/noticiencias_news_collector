"""Audience fit for the daily pick (plan 229). Pure: no network, no DB.

``final_score`` measures the source and the text (credibility, recency,
content quality, engagement in the abstract). It does not say whether a reader
in Latin America or Spain would search for, understand or share the story.
On 2026-12-03 the top candidate was a bioRxiv preprint on zotatifin against
the Bundibugyo virus, while Search Console showed 53 indexed articles with
almost no non-brand traffic.

The daily job asks one LLM call to judge the shortlisted candidates against an
explicit rubric, adds a free demand signal (Spanish Wikipedia pageviews of the
main topic) and a bonus for a likely primary source, and reorders the
shortlist. It never bypasses the evidence or primary-source gates.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

CRITERIA = ("relevancia_local", "utilidad_curiosidad", "comprensibilidad", "busqueda")

SYSTEM_PROMPT = (
    "Eres el editor de audiencias de Noticiencias, un medio de divulgación "
    "científica en español para lectores de Latinoamérica y España. Juzgas "
    "qué historias valen la pena para ese público. Respondes solo JSON."
)

RUBRIC = """\
Puntúa cada candidato de 0 a 10 en cuatro criterios, pensando en un lector
curioso no especialista de Latinoamérica o España:

- relevancia_local: ¿le toca de cerca? Salud pública, clima, biodiversidad,
  tecnología cotidiana, o un vínculo directo con la región (dengue, Amazonía,
  Andes, observatorios en Chile, sequía mediterránea, especies o poblaciones
  de la región). 0 = solo interesa a especialistas de otro país.
- utilidad_curiosidad: ¿sirve para su salud, su dinero o su vida diaria, o
  despierta una pregunta que querría responder («¿por qué…?», «¿cómo…?»)?
- comprensibilidad: ¿se puede explicar bien sin jerga en un artículo? 0 =
  solo tiene sentido para un especialista (genes, protocolos o métricas
  internas sin consecuencia visible).
- busqueda: ¿alguien lo buscaría en Google en español, hoy o dentro de
  meses (tema perenne, pregunta frecuente, entidad conocida)?

Reglas: no premies el sensacionalismo ni las promesas de curas; en salud
favorece lo útil y prudente. Si una historia es importante pero ininteligible
para el público general, puntúa bajo en comprensibilidad, no la infles.
Evalúa cada historia únicamente por su contenido, claridad e interés para el
lector, sin asumir prestigio por el medio que la publica. Penaliza en
relevancia_local y utilidad_curiosidad los estudios preclínicos muy estrechos
(mecanismos moleculares aislados en roedores, ratas, ajolotes o cultivos in
vitro sin consecuencia clara para el lector general) frente a hallazgos con
impacto real o interés amplio.

Además, para cada candidato da `tema_wikipedia`: el título exacto del
artículo de Wikipedia en español que mejor representa el tema principal
(una entidad o concepto conocido, p. ej. "Dengue", "Telescopio espacial Gaia",
"Inteligencia artificial"), o "" si no hay uno razonable.

Devuelve exactamente este JSON:
{"candidatos": [{"id": <id>, "relevancia_local": n, "utilidad_curiosidad": n,
"comprensibilidad": n, "busqueda": n, "tema_wikipedia": "...",
"razon": "una frase"}]}
"""

# Final order: share of each signal (sums to 1).
# Outlet-neutral ranking: zero weight on publisher/source prestige (`primary` = 0.0);
# every story competes strictly on article quality/recency (`final_score`),
# reader appeal (`audience`), and reader search demand (`demand`).
WEIGHTS = {"final_score": 0.45, "audience": 0.45, "demand": 0.10, "primary": 0.0}
# Same category as the previous day's article: variety for readers and topics.
REPEAT_CATEGORY_PENALTY = 0.08
# Outlet-neutral: no server/publisher-based preprint penalty (0.0).
# Only incomplete summary-only items without full text carry a completeness penalty.
PREPRINT_PENALTY = 0.0
SUMMARY_ONLY_PENALTY = 0.15
# Pageviews that saturate the demand signal (30 days, es.wikipedia; 2026
# levels: "Dengue" ~3,300/month, "Inteligencia artificial" ~51,000).
DEMAND_SATURATION = 50_000


@dataclass(frozen=True)
class AudienceJudgement:
    article_id: int
    scores: dict[str, float]
    wikipedia_topic: str = ""
    reason: str = ""

    @property
    def audience(self) -> float:
        """Mean of the four criteria, scaled to 0..1."""
        return sum(self.scores.get(c, 0.0) for c in CRITERIA) / (10 * len(CRITERIA))


@dataclass
class RankedCandidate:
    item: dict[str, Any]
    total: float
    parts: dict[str, float] = field(default_factory=dict)
    reason: str = ""

    def explain(self) -> dict[str, Any]:
        return {
            "id": self.item.get("id"),
            "title": self.item.get("title"),
            "total": round(self.total, 4),
            "parts": {k: round(v, 4) for k, v in self.parts.items()},
            "reason": self.reason,
        }


def build_prompt(candidates: Sequence[Mapping[str, Any]]) -> str:
    """Build an outlet-blind prompt: judge strictly by title, category, and summary."""
    lines = []
    for item in candidates:
        summary = " ".join(str(item.get("summary") or "").split())[:500]
        lines.append(
            f"- id: {item.get('id')}\n  título: {item.get('title')}\n"
            f"  categoría: {item.get('category')}\n"
            f"  resumen: {summary}"
        )
    return RUBRIC + "\n\nCANDIDATOS:\n" + "\n".join(lines)


def _number(value: Any) -> float:
    try:
        return max(0.0, min(10.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def parse_judgements(
    response: Any, valid_ids: Iterable[int]
) -> dict[int, AudienceJudgement]:
    """Validated judgements by id; raises ValueError when nothing is usable."""
    if isinstance(response, str):
        match = re.search(r"\{.*\}", response, re.DOTALL)
        if not match:
            raise ValueError("audience response has no JSON object")
        response = json.loads(match.group(0))
    if not isinstance(response, dict):
        raise ValueError("audience response is not a JSON object")
    wanted = {int(i) for i in valid_ids}
    out: dict[int, AudienceJudgement] = {}
    for row in response.get("candidatos") or []:
        if not isinstance(row, dict):
            continue
        try:
            article_id = int(str(row.get("id")))
        except ValueError:
            continue
        if article_id not in wanted or article_id in out:
            continue
        out[article_id] = AudienceJudgement(
            article_id,
            {c: _number(row.get(c)) for c in CRITERIA},
            str(row.get("tema_wikipedia") or "").strip()[:200],
            str(row.get("razon") or "").strip()[:300],
        )
    if not out:
        raise ValueError("audience response judged none of the candidates")
    return out


def demand_signal(pageviews: int | None) -> float:
    """0..1, log-scaled; None (unknown) counts as 0."""
    if not pageviews or pageviews <= 0:
        return 0.0
    return min(1.0, math.log10(pageviews + 1) / math.log10(DEMAND_SATURATION + 1))


def rank(
    candidates: Sequence[dict[str, Any]],
    judgements: Mapping[int, AudienceJudgement],
    *,
    pageviews: Mapping[int, int | None] | None = None,
    primary_likely: Mapping[int, bool] | None = None,
    is_preprint: Mapping[int, bool] | None = None,
    is_summary_only: Mapping[int, bool] | None = None,
    previous_category: str | None = None,
) -> list[RankedCandidate]:
    """Reorder the shortlist. Candidates without a judgement keep 0 audience."""
    pageviews = pageviews or {}
    primary_likely = primary_likely or {}
    is_preprint = is_preprint or {}
    is_summary_only = is_summary_only or {}
    ranked = []
    for item in candidates:
        article_id = int(item.get("id") or 0)
        judgement = judgements.get(article_id)
        parts = {
            "final_score": float(item.get("final_score") or 0.0),
            "audience": judgement.audience if judgement else 0.0,
            "demand": demand_signal(pageviews.get(article_id)),
            "primary": 1.0 if primary_likely.get(article_id) else 0.0,
        }
        total = sum(WEIGHTS[k] * v for k, v in parts.items())
        category = str(item.get("category") or "").lower()
        if previous_category and category == previous_category.lower():
            parts["repeat_penalty"] = -REPEAT_CATEGORY_PENALTY
            total -= REPEAT_CATEGORY_PENALTY
        if PREPRINT_PENALTY and is_preprint.get(article_id):
            parts["preprint_penalty"] = -PREPRINT_PENALTY
            total -= PREPRINT_PENALTY
        if is_summary_only.get(article_id):
            parts["summary_only_penalty"] = -SUMMARY_ONLY_PENALTY
            total -= SUMMARY_ONLY_PENALTY
        ranked.append(
            RankedCandidate(item, total, parts, judgement.reason if judgement else "")
        )
    return sorted(ranked, key=lambda r: r.total, reverse=True)
