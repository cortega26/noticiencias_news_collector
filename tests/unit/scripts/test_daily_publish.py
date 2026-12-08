"""Plan 203: one article a day from the focus topics."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "ops" / "daily_publish.py"
spec = importlib.util.spec_from_file_location("daily_publish", SCRIPT)
assert spec is not None and spec.loader is not None
dp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dp)

CFG = SimpleNamespace(
    categories=["medicine", "biology", "technology", "artificial_intelligence"],
    min_score=0.5,
    collect_timeout_minutes=1,
    max_attempts=3,
    image_wait_minutes=30,
    deadline_minutes=120,
    retry_cooldown_days=14,
)


def item(id_, category, score, **extra):
    return {
        "id": id_,
        "title": f"t{id_}",
        "category": category,
        "final_score": score,
        "publishable": True,
        "published_url": None,
        **extra,
    }


class FakeClient:
    """Admin API double.

    ``outcomes`` maps article id -> list of run statuses the run walks
    through when polled (the last one repeats). ``start`` maps article id ->
    the POST /publish answer status (default ``queued``).
    """

    def __init__(
        self,
        items,
        *,
        active=False,
        collect_states=("succeeded",),
        outcomes=None,
        start=None,
        error_code="editorial_unsupported_specifics",
    ):
        self.items = items
        self.active = active
        self.collect_states = list(collect_states)
        self.outcomes = {k: list(v) for k, v in (outcomes or {}).items()}
        self.start = start or {}
        self.error_code = error_code
        self.posts = []
        self.runs = {}

    def get(self, path, **params):
        if path == "/v1/admin/publish/status":
            if "run_id" not in params:
                return {"active": self.active}
            article = self.runs[params["run_id"]]
            seq = self.outcomes.get(article, ["succeeded"])
            state = seq.pop(0) if len(seq) > 1 else seq[0]
            return {
                "run_id": params["run_id"],
                "status": state,
                "pr_url": f"https://pr/{article}" if state == "succeeded" else None,
                "error": "blocked" if state == "failed" else None,
                "summary": {
                    "error_code": self.error_code if state == "failed" else None
                },
            }
        if path == "/v1/admin/collect/status":
            return {"status": self.collect_states.pop(0)}
        if path == "/v1/admin/articles":
            assert params == {"status": "publishable", "page_size": 50}
            return {"data": self.items}
        raise AssertionError(path)

    def post(self, path, payload):
        self.posts.append((path, payload))
        if path == "/v1/admin/publish":
            article = payload["article_id"]
            run_id = str(100 + len(self.runs))
            self.runs[run_id] = article
            return {"run_id": run_id, "status": self.start.get(article, "queued")}
        return {"run_id": "c1", "status": "queued"}


def run(client, tmp_path, today="2026-10-28", **kw):
    return dp.run(
        client, CFG, today=today, marker_dir=tmp_path, sleep=lambda s: None, **kw
    )


def published(client):
    return [p[1]["article_id"] for p in client.posts if p[0] == "/v1/admin/publish"]


def test_pick_candidate_filters_topic_score_and_state():
    items = [
        item(1, "space", 0.99),
        item(2, "medicine", 0.4),
        item(3, "Biology", 0.7),
        item(4, "technology", 0.9, published_url="https://x"),
        item(5, "artificial_intelligence", 0.8, publishable=False),
        item(6, "technology", 0.75),
    ]
    assert dp.pick_candidate(items, CFG.categories, 0.5)["id"] == 6
    assert dp.pick_candidate([item(1, "space", 0.9)], CFG.categories, 0.5) is None
    assert dp.pick_candidate(items, CFG.categories, 0.5, {6})["id"] == 3


def test_possible_duplicate_of_a_published_post_waits_for_a_person():
    # Plan 252: a title that resembles a published post is never autopublished.
    items = [
        item(1, "technology", 0.99, possible_duplicate_of="2026-10-29-un-trozo"),
        item(2, "biology", 0.7),
    ]
    assert dp.pick_candidate(items, CFG.categories, 0.5)["id"] == 2


def test_run_collects_publishes_waits_for_the_pr_and_marks_the_day(tmp_path):
    client = FakeClient(
        [item(3, "medicine", 0.8)],
        collect_states=["running", "succeeded"],
        outcomes={3: ["queued", "running", "succeeded"]},
    )
    result = run(client, tmp_path)
    assert result["outcome"] == "pr_created" and result["article_id"] == 3
    assert result["pr_url"] == "https://pr/3"
    assert client.posts == [
        ("/v1/admin/collect", {"dry_run": False}),
        ("/v1/admin/publish", {"article_id": 3}),
    ]
    marker = json.loads((tmp_path / "2026-10-28.json").read_text())
    assert marker["run_id"] == "100" and marker["outcome"] == "pr_created"
    again = run(client, tmp_path)
    assert again["outcome"] == "already_done" and len(client.posts) == 2


def test_failed_run_tries_the_next_candidate_the_same_day(tmp_path):
    """Nov 2026: one evidence-gate hold used to cost the whole day."""
    client = FakeClient(
        [item(1, "medicine", 0.9), item(2, "biology", 0.8)],
        outcomes={1: ["running", "failed"], 2: ["succeeded"]},
    )
    result = run(client, tmp_path, collect=False)
    assert published(client) == [1, 2]
    assert result["outcome"] == "pr_created" and result["article_id"] == 2
    assert [a["outcome"] for a in result["attempts"]] == ["failed", "succeeded"]
    ledger = json.loads((tmp_path / dp.LEDGER_NAME).read_text())
    assert ledger["1"]["error_code"] == "editorial_unsupported_specifics"


def test_attempts_are_bounded_and_a_day_without_pr_alerts(tmp_path):
    client = FakeClient(
        [item(i, "medicine", 0.9 - i / 100) for i in range(1, 6)],
        outcomes={i: ["failed"] for i in range(1, 6)},
    )
    result = run(client, tmp_path, collect=False)
    assert published(client) == [1, 2, 3]
    assert result["outcome"] == "no_pr"
    assert (tmp_path / "ALERT-2026-10-28.json").exists()
    assert not (tmp_path / "2026-10-28.json").exists()  # the day stays open


def test_article_parked_for_an_image_is_never_picked_again(tmp_path):
    """Dec 1-2 2026: article 8527, parked since Nov 26, took both days."""
    (tmp_path / "2026-11-26.json").write_text(
        json.dumps(
            {"outcome": "publishing", "article_id": 8527, "run_status": "queued"}
        )
    )
    client = FakeClient(
        [item(8527, "artificial_intelligence", 0.91), item(9, "medicine", 0.8)],
        outcomes={9: ["succeeded"]},
    )
    result = run(client, tmp_path, today="2026-12-01", collect=False)
    assert published(client) == [9] and result["outcome"] == "pr_created"


def test_existing_wait_answer_does_not_spend_an_attempt(tmp_path):
    client = FakeClient(
        [item(1, "medicine", 0.9), item(2, "biology", 0.8)],
        start={1: "waiting_for_image"},
        outcomes={2: ["succeeded"]},
    )
    result = run(client, tmp_path, collect=False)
    assert published(client) == [1, 2]
    assert result["article_id"] == 2 and len(result["attempts"]) == 1
    assert json.loads((tmp_path / dp.LEDGER_NAME).read_text())["1"]["outcome"] == (
        "waiting_for_image"
    )


def test_image_wait_that_resolves_counts_as_the_days_pr(tmp_path):
    client = FakeClient(
        [item(1, "medicine", 0.9)],
        outcomes={
            1: [
                "running",
                "waiting_for_image",
                "waiting_for_image",
                "running",
                "succeeded",
            ]
        },
    )
    result = run(client, tmp_path, collect=False)
    assert result["outcome"] == "pr_created" and result["pr_url"] == "https://pr/1"


def test_unresolved_image_wait_marks_the_day_but_alerts(tmp_path, monkeypatch):
    client = FakeClient([item(1, "medicine", 0.9)], outcomes={1: ["waiting_for_image"]})
    clock = iter([0, 0, 0, 10_000, 10_000, 10_000, 10_000])
    monkeypatch.setattr(dp.time, "monotonic", lambda: next(clock, 10_000))
    result = run(client, tmp_path, collect=False)
    assert result["outcome"] == "waiting_for_image"
    assert (tmp_path / "2026-10-28.json").exists()
    assert (tmp_path / "ALERT-2026-10-28.json").exists()


def test_failed_candidate_cools_down_then_returns(tmp_path):
    ledger = {"1": {"outcome": "failed", "day": "2026-10-20"}}
    assert dp.excluded_ids(ledger, "2026-10-28", 14) == {1}
    assert dp.excluded_ids(ledger, "2026-11-04", 14) == set()
    assert dp.excluded_ids({"2": {"outcome": "succeeded"}}, "2027-01-01", 14) == {2}


def test_unreadable_ledger_fails_loudly(tmp_path):
    (tmp_path / dp.LEDGER_NAME).write_text("{not json")
    with pytest.raises(dp.DailyPublishError, match="ledger unreadable"):
        dp.load_ledger(tmp_path)


def test_conflict_on_start_reports_active_publication(tmp_path):
    client = FakeClient([item(1, "medicine", 0.9)], start={1: "running"})
    assert run(client, tmp_path, collect=False)["outcome"] == "publication_active"


def test_active_publication_is_awaited_then_the_day_continues(tmp_path):
    """An active run at 07:30 used to end the day silently with exit 0."""
    client = FakeClient([item(3, "medicine", 0.8)], outcomes={3: ["succeeded"]})
    states = iter([True, True, False])
    original = client.get

    def get(path, **params):
        if path == "/v1/admin/publish/status" and "run_id" not in params:
            return {"active": next(states, False)}
        return original(path, **params)

    client.get = get
    result = run(client, tmp_path, collect=False)
    assert result["outcome"] == "pr_created"


def test_publication_still_active_at_the_deadline_alerts(tmp_path, monkeypatch):
    client = FakeClient([item(3, "medicine", 0.8)], active=True)
    clock = iter([0, 0, 10_000])
    monkeypatch.setattr(dp.time, "monotonic", lambda: next(clock, 10_000))
    result = run(client, tmp_path, collect=False)
    assert result["outcome"] == "publication_active"
    assert "publication_active" not in dp.OK_OUTCOMES
    assert (tmp_path / "ALERT-2026-10-28.json").exists()
    assert client.posts == []


class FakeGh:
    def __init__(self, open_issues=()):
        self.open_issues = list(open_issues)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv[1:])
        out = ""
        if argv[1:3] == ["issue", "list"]:
            out = json.dumps(self.open_issues)
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


def test_alert_opens_one_issue_then_comments_on_repeats():
    gh = FakeGh()
    dp.notify(dp.GitHubIssueNotifier(gh), "d1", {"outcome": "no_pr"}, None)
    assert gh.calls[-1][:2] == ["issue", "create"]
    assert dp.ALERT_MARKER in gh.calls[-1][-1]
    gh2 = FakeGh([{"number": 7, "body": dp.ALERT_MARKER}])
    dp.notify(dp.GitHubIssueNotifier(gh2), "d2", {"outcome": "no_pr"}, None)
    assert gh2.calls[-1][:3] == ["issue", "comment", "7"]


def test_recovery_closes_the_open_alert_and_quiet_days_do_nothing():
    gh = FakeGh([{"number": 7, "body": dp.ALERT_MARKER}])
    dp.notify(
        dp.GitHubIssueNotifier(gh), "d", {"outcome": "pr_created", "pr_url": "u"}, None
    )
    assert gh.calls[-1][:3] == ["issue", "close", "7"]
    quiet = FakeGh()
    dp.notify(dp.GitHubIssueNotifier(quiet), "d", {"outcome": "already_done"}, None)
    assert quiet.calls == []


def test_unhealthy_image_tool_alerts_even_on_a_good_day():
    gh = FakeGh()
    dp.notify(
        dp.GitHubIssueNotifier(gh),
        "d",
        {"outcome": "pr_created"},
        {"error": "Error loading rules"},
    )
    assert gh.calls[-1][:2] == ["issue", "create"]
    assert "Error loading rules" in gh.calls[-1][-1]


def test_image_tool_health_reads_the_generator_state(tmp_path):
    assert dp.image_tool_health(tmp_path / "missing.json") is None
    path = tmp_path / "_environment.json"
    path.write_text(json.dumps({"error": "quota"}))
    assert dp.image_tool_health(path) == {"error": "quota"}
    path.write_text("{broken")
    assert "unreadable" in dp.image_tool_health(path)["error"]


def test_broken_gh_never_raises(capsys):
    def boom(argv, **kwargs):
        raise OSError("gh missing")

    dp.GitHubIssueNotifier(boom).alert("d", {"outcome": "no_pr"})
    assert "ALERT CHANNEL FAILED" in capsys.readouterr().err


def test_no_candidate_publishes_nothing_and_alerts(tmp_path):
    client = FakeClient([item(1, "space", 0.9)])
    result = run(client, tmp_path, collect=False)
    assert result["outcome"] == "no_candidate"
    assert client.posts == []
    assert [p.name for p in tmp_path.iterdir()] == ["ALERT-2026-10-28.json"]


def test_failed_collection_still_uses_the_existing_pool(tmp_path):
    client = FakeClient([item(3, "biology", 0.6)], collect_states=["failed"])
    assert run(client, tmp_path)["outcome"] == "pr_created"


def test_collection_timeout_raises(tmp_path, monkeypatch):
    client = FakeClient([], collect_states=["running"] * 5)
    clock = iter([0, 0, 0, 10_000, 10_000])
    monkeypatch.setattr(dp.time, "monotonic", lambda: next(clock, 10_000))
    with pytest.raises(dp.DailyPublishError, match="still running"):
        run(client, tmp_path)


class FakeResponse:
    def __init__(self, code, body):
        self.status_code = code
        self.body = body

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, code=200):
        self.headers = {}
        self.code = code
        self.calls = []

    def request(self, method, url, timeout, **kwargs):
        self.calls.append((method, url, kwargs))
        return FakeResponse(self.code, {"ok": True})


def test_client_sends_token_only_when_set():
    with_token = FakeSession()
    dp.AdminClient("http://h:1/", "k", session=with_token).get("/a", x=1)
    assert with_token.headers["Authorization"] == "Bearer k"
    assert with_token.calls[0][1] == "http://h:1/a"
    open_dev = FakeSession()
    dp.AdminClient("http://h:1", session=open_dev).post("/b", {"y": 2})
    assert "Authorization" not in open_dev.headers
    empty_token = FakeSession()
    dp.AdminClient("http://h:1", "", session=empty_token).get("/a")
    assert "Authorization" not in empty_token.headers


def test_client_raises_on_http_errors_but_not_conflict():
    with pytest.raises(dp.DailyPublishError, match="HTTP 503"):
        dp.AdminClient("http://h", session=FakeSession(503)).get("/x")
    assert dp.AdminClient("http://h", session=FakeSession(409)).get("/x") == {
        "ok": True
    }


def test_main_reports_unreachable_api(monkeypatch, capsys):
    import requests

    cfg = SimpleNamespace(
        daily_publish=SimpleNamespace(
            enabled=True,
            api_url="http://127.0.0.1:9",
            alert_github_issue=False,
            **vars(CFG),
        )
    )
    monkeypatch.setattr("noticiencias.config_manager.load_config", lambda: cfg)

    def refuse(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(dp.AdminClient, "_call", refuse)
    monkeypatch.setattr(dp, "MARKER_DIR", Path("/nonexistent-marker-dir"))
    assert dp.main(["--no-collect"]) == 2
    assert "not reachable" in capsys.readouterr().err


def test_main_reports_hung_api(monkeypatch, capsys, tmp_path):
    import requests

    cfg = SimpleNamespace(
        daily_publish=SimpleNamespace(
            enabled=True,
            api_url="http://127.0.0.1:8000",
            alert_github_issue=False,
            **vars(CFG),
        )
    )
    monkeypatch.setattr("noticiencias.config_manager.load_config", lambda: cfg)

    def hang(*a, **k):
        raise requests.ReadTimeout("no answer")

    monkeypatch.setattr(dp.AdminClient, "_call", hang)
    # A real run today leaves a marker in data/; never read it here.
    monkeypatch.setattr(dp, "MARKER_DIR", tmp_path)
    assert dp.main(["--no-collect"]) == 2
    assert "not reachable" in capsys.readouterr().err


def test_main_disabled_does_nothing(monkeypatch, capsys):
    cfg = SimpleNamespace(daily_publish=SimpleNamespace(enabled=False))
    monkeypatch.setattr("noticiencias.config_manager.load_config", lambda: cfg)
    assert dp.main([]) == 0
    assert "disabled" in capsys.readouterr().out


def test_audience_rank_reorders_the_shortlist_and_is_recorded(tmp_path):
    client = FakeClient(
        [item(1, "medicine", 0.95), item(2, "biology", 0.80), item(3, "biology", 0.7)],
        outcomes={2: ["succeeded"]},
    )
    seen = {}

    def audience_rank(candidates, previous_category):
        seen["ids"] = [c["id"] for c in candidates]
        seen["previous"] = previous_category
        return {
            "status": "ranked",
            "order": [candidates[1], candidates[0], candidates[2]],
            "explain": [{"id": 2, "reason": "local"}],
        }

    (tmp_path / dp.LEDGER_NAME).write_text(
        json.dumps(
            {"9": {"outcome": "succeeded", "day": "2026-10-27", "category": "medicine"}}
        )
    )
    result = run(client, tmp_path, collect=False, audience_rank=audience_rank)
    assert seen == {"ids": [1, 2, 3], "previous": "medicine"}
    assert published(client) == [2]
    assert result["selection"]["status"] == "ranked"
    assert result["selection"]["top"] == [{"id": 2, "reason": "local"}]


def test_last_published_category_ignores_failures():
    ledger = {
        "1": {"outcome": "succeeded", "day": "2026-10-20", "category": "biology"},
        "2": {"outcome": "failed", "day": "2026-10-27", "category": "space"},
        "3": {"outcome": "succeeded", "day": "2026-10-25", "category": "medicine"},
    }
    assert dp.last_published_category(ledger) == "medicine"
    assert dp.last_published_category({}) is None
