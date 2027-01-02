"""Read only the four public development checkpoints from the plan 274 audit."""

import json
import sqlite3
import sys
from pathlib import Path

from news_collector.contracts.editorial_draft import EditorialDraft
from news_collector.editorial.body_claim_audit import audit_blocks
from news_collector.editorial.primary_sources import with_primary_evidence
from news_collector.editorial.quote_fidelity import extract_quotes
from news_collector.utils.text_cleaner import clean_html

db = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
for run, article_id in ((359, 12463), (360, 12595), (356, 12443), (352, 8265)):
    data = json.loads(
        db.execute(
            "select run_metadata from workflow_runs where id=?", (run,)
        ).fetchone()[0]
    )
    assert data["runtime_commit"].startswith("6cd04582")
    item = data["checkpoints"][str(article_id)]
    article = item["article"]
    evidence = with_primary_evidence(
        clean_html(article["content"]), article["primary_evidence"]
    )
    draft = EditorialDraft.model_validate(item["draft"])
    assert not draft.matches_final_review(evidence)
    body = draft.content
    blocks = audit_blocks(body)
    assert "".join(body[b.start : b.end] for b in blocks) == body
    print(
        run,
        article_id,
        len(body),
        len(evidence),
        len(blocks),
        len(extract_quotes(body)),
        "stale",
    )
