"""Reproduce the 6cd04582 audit from collector root. No provider calls."""

import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path

from news_collector.editorial.body_claim_audit import (
    build_body_audit_draft_block,
    parse_body_audit_response,
)
from news_collector.editorial.fact_check_policy import budget_verification_source
from news_collector.editorial.primary_sources import with_primary_evidence
from news_collector.editorial.quote_fidelity import extract_quotes
from news_collector.utils.text_cleaner import clean_html

cases = json.loads(Path(__file__).parents[1].joinpath("corpus.json").read_text())[
    "cases"
]
db = sqlite3.connect("file:data/news_v3.db?mode=ro", uri=True)
assert (
    len(cases)
    == len({r["id"] for r in cases})
    == len({r["input_digest"] for r in cases})
    == 30
)
dev = [r for r in cases if r["split"] == "development"]
counts = Counter(r["stratum"] for r in dev)
assert len(counts) == 6 and set(counts.values()) == {4}
for r in cases:
    if r not in dev:
        assert r["split"] == "holdout" and set(r) == {"id", "split", "input_digest"}
        continue
    url, title, content, summary = db.execute(
        "select url,title,content,summary from articles where id=?", (int(r["id"][4:]),)
    ).fetchone()
    text = {"summary": summary, "content": content}[r["field"]]
    raw = json.dumps([url, title, text], ensure_ascii=False, separators=(",", ":"))
    assert "sha256:" + hashlib.sha256(raw.encode()).hexdigest() == r["input_digest"]
    assert [url] == r["source_ids"] and len(text) == r["chars"]
    assert {q["id"] for q in r["questions"] if q["expected_references"]} >= {
        "finding",
        "limit",
    }


def unique_studies(records):
    return len({r["study_key"] for r in records}) == len(records)


assert unique_studies(dev)
alias = dict(
    dev[0],
    split="holdout",
    source_ids=[dev[0]["questions"][0]["expected_references"][-1]],
)
assert alias["source_ids"] != dev[0]["source_ids"] and not unique_studies(dev + [alias])
for n in (18000, 18001, 20000):
    body = "a" * (n - 1) + "Ω"
    assert build_body_audit_draft_block(body).endswith("Ω") == (n == 18000)
    block = build_body_audit_draft_block(
        body, {"direct": "H"}, {"summary_points": ["P"]}
    )
    assert "H" in block and "P" in block and block.endswith("Ω") == (n == 18000)
quotes = [f"Esta declaración tiene cinco palabras {i}" for i in range(13)]
assert extract_quotes(" ".join(f"«{q}»" for q in quotes)) == quotes[:12]
items = [
    {"claim": str(i), "source_says": "x", "severity": "minor" if i < 10 else "critical"}
    for i in range(11)
]
result = parse_body_audit_response(
    {"overall_status": "issues_found", "material_findings": items}
)
assert len(result.findings) == 10 and not result.blocking_findings
for run in (359, 360, 356, 352):
    data = json.loads(
        db.execute(
            "select run_metadata from workflow_runs where id=?", (run,)
        ).fetchone()[0]
    )
    assert data["runtime_commit"].startswith("6cd04582")
    key = str(data["article_id"])
    checkpoint = data["checkpoints"][key]
    a, draft = checkpoint["article"], checkpoint["draft"]
    source = with_primary_evidence(clean_html(a["content"]), a["primary_evidence"])
    audit = draft["fact_check_attestation"]
    assert audit.get("cost_usd") is None
    assert (
        draft["content"].strip()
        == build_body_audit_draft_block(draft["content"]).split("\n", 1)[1]
    )
    cache = sorted(
        (p.name.split("_v")[0], len(p.read_text()))
        for p in Path("data/cache/editor").glob(f"*/{key}_*.txt")
    )
    events = {}
    for e in data["progress_events"]:
        name = e["step_key"] or ""
        if name.startswith("editor_stage") or (
            name == "editor_refinement" and e["step_status"] == "completed"
        ):
            events.setdefault(name, datetime.fromisoformat(e["recorded_at"]))
    times = list(events.values())
    print(
        run,
        key,
        len(a["summary"]),
        len(a["content"]),
        [len(v["text"]) for v in a["primary_evidence"]],
        len(source),
        len(budget_verification_source(source).text),
        len(draft["content"]),
        audit["model"],
        audit["claims_checked"],
        audit["body_audit_status"],
        cache,
        [
            round((b - a).total_seconds(), 2)
            for a, b in zip(times, times[1:], strict=False)
        ],
    )
