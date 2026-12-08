#!/usr/bin/env python3
"""Plan 203: publish one article a day from the focus topics.

Runs once a day from a systemd timer, through the running admin API:

1. skip if today's article was already launched (marker file) or a
   publication is active;
2. run a collection cycle and wait for it;
3. rank the ready-to-publish candidates in ``[daily_publish].categories``
   with a score of at least ``min_score``;
4. publish the best one and wait for the outcome. The article still lands as a frontend PR for the
   owner to review; a missing image is drawn by the image generator (plan 202).

Plan 225: candidates already tried (a parked image wait, an editorial hold)
are skipped; when a run fails, the next candidate is tried, up to
``max_attempts``; the day only counts as done once a run reaches a PR (or is
parked waiting for its image after ``image_wait_minutes``). A day without a
PR writes ``ALERT-<day>.json`` and exits 3.

Exit codes: 0 a PR was opened (or the day was already done), 1 an API step
failed (including a 503 when admin auth is required but ADMIN_API_KEY is
unset), 2 the admin API is not reachable, 3 no PR today (alert written).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - fixed argv to the operator's gh CLI, no shell
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import requests

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

MARKER_DIR = REPO_ROOT / "data" / "daily-publish"
POLL_SECONDS = 20
# Outcomes that end the day cleanly; anything else exits 3 (plan 225).
OK_OUTCOMES = frozenset({"pr_created", "already_done"})
IMAGE_TOOL_HEALTH = REPO_ROOT / "data" / "image-autogen" / "_environment.json"
ALERT_MARKER = "<!-- noticiencias-daily-publish-alert -->"
ALERT_TITLE = "Publicación diaria: día sin PR de artículo"


class DailyPublishError(RuntimeError):
    """An admin API step failed; the message says which."""


class AdminClient:
    def __init__(self, base_url: str, token: str | None = None, session: Any = None):
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        if token:  # a development-tier admin accepts local calls without one
            self.session.headers["Authorization"] = f"Bearer {token}"

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self.session.request(
            method, f"{self.base_url}{path}", timeout=60, **kwargs
        )
        if response.status_code >= 400 and response.status_code != 409:
            raise DailyPublishError(f"{method} {path} -> HTTP {response.status_code}")
        data = response.json()
        return data if isinstance(data, dict) else {}

    def get(self, path: str, **params: Any) -> dict[str, Any]:
        return self._call("GET", path, params=params or None)

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", path, json=payload)


def rank_candidates(
    items: list[dict[str, Any]],
    categories: list[str],
    min_score: float,
    excluded: set[int] | frozenset[int] = frozenset(),
) -> list[dict[str, Any]]:
    """Publishable items in the focus topics, best score first.

    ``excluded`` holds ids already tried by this script (a parked image wait,
    an editorial hold or an earlier failure), so one stuck article can never
    take every day's slot again (plan 225). A possible duplicate of a
    published post waits for a person (plan 252).
    """
    allowed = {c.lower() for c in categories}
    eligible = [
        item
        for item in items
        if item.get("publishable")
        and not item.get("published_url")
        and not item.get("possible_duplicate_of")
        and str(item.get("category") or "").lower() in allowed
        and (item.get("final_score") or 0.0) >= min_score
        and int(item.get("id") or 0) not in excluded
    ]
    return sorted(eligible, key=lambda i: i.get("final_score") or 0.0, reverse=True)


def pick_candidate(
    items: list[dict[str, Any]],
    categories: list[str],
    min_score: float,
    excluded: set[int] | frozenset[int] = frozenset(),
) -> dict[str, Any] | None:
    """Best-scored publishable item in the focus topics, or None."""
    ranked = rank_candidates(items, categories, min_score, excluded)
    return ranked[0] if ranked else None


def wait_for_collection(
    client: AdminClient,
    timeout_minutes: int,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_minutes * 60
    while True:
        status = client.get("/v1/admin/collect/status")
        if status.get("status") in {"succeeded", "failed", "cancelled", "interrupted"}:
            return status
        if time.monotonic() > deadline:
            raise DailyPublishError(
                f"Collection still {status.get('status')} after {timeout_minutes} min"
            )
        sleep(POLL_SECONDS)


# -- attempt ledger -----------------------------------------------------------
LEDGER_NAME = "attempts.json"


def load_ledger(marker_dir: Path) -> dict[str, dict[str, Any]]:
    """Article id -> last outcome recorded by this script.

    Day markers written before plan 225 also name an article that was already
    launched; they are folded in so the first new run does not repeat it.
    """
    ledger: dict[str, dict[str, Any]] = {}
    if marker_dir.is_dir():
        for marker in sorted(marker_dir.glob("????-??-??.json")):
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("article_id") is not None:
                ledger[str(data["article_id"])] = {
                    "outcome": data.get("run_status") or data.get("outcome"),
                    "day": marker.stem,
                }
    path = marker_dir / LEDGER_NAME
    if path.is_file():
        try:
            ledger.update(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as err:
            # Unreadable history must not silently re-enable stuck articles.
            raise DailyPublishError(f"Attempt ledger unreadable: {path}: {err}")
    return ledger


def record_attempt(marker_dir: Path, article_id: int, outcome: dict[str, Any]) -> None:
    ledger = load_ledger(marker_dir)
    ledger[str(article_id)] = outcome
    marker_dir.mkdir(parents=True, exist_ok=True)
    (marker_dir / LEDGER_NAME).write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def excluded_ids(
    ledger: dict[str, dict[str, Any]], today: str, cooldown_days: int
) -> set[int]:
    """Ids never to pick again today.

    A parked or finished attempt is permanent: the publication either exists
    or resumes on its own once its image is ready. A failure (editorial hold,
    infrastructure error) cools down for ``cooldown_days`` before the article
    can be tried again with whatever the pipeline has learned since.
    """
    today_date = datetime.strptime(today, "%Y-%m-%d").date()
    out: set[int] = set()
    for key, value in ledger.items():
        if not key.isdecimal():
            continue
        outcome = str(value.get("outcome") or "")
        if outcome in RETRYABLE_OUTCOMES:
            try:
                day = datetime.strptime(str(value.get("day")), "%Y-%m-%d").date()
            except ValueError:
                out.add(int(key))
                continue
            if (today_date - day).days < cooldown_days:
                out.add(int(key))
            continue
        out.add(int(key))
    return out


def last_published_category(ledger: dict[str, dict[str, Any]]) -> Optional[str]:
    """Category of the most recent attempt that opened a PR (variety rule)."""
    done = [
        v for v in ledger.values() if v.get("outcome") == "succeeded" and v.get("day")
    ]
    if not done:
        return None
    latest = max(done, key=lambda v: str(v.get("day")))
    return str(latest.get("category") or "") or None


RETRYABLE_OUTCOMES = frozenset({"failed", "interrupted", "cancelled", "timeout"})
TERMINAL = frozenset({"succeeded", "failed", "interrupted", "cancelled"})


def wait_for_run(
    client: AdminClient,
    run_id: str,
    *,
    until_not: frozenset[str],
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Poll one run until its status leaves ``until_not`` or time runs out."""
    while True:
        status = client.get("/v1/admin/publish/status", run_id=run_id)
        if status.get("status") not in until_not:
            return status
        if time.monotonic() > deadline:
            return {**status, "timed_out": True}
        sleep(POLL_SECONDS)


def alert(marker_dir: Path, today: str, result: dict[str, Any]) -> None:
    """Make a day without a pull request loud (plan 225).

    Writes ``ALERT-<day>.json`` next to the markers and prints to stderr (the
    systemd journal); ``main`` then exits non-zero so the unit shows failed.
    """
    marker_dir.mkdir(parents=True, exist_ok=True)
    (marker_dir / f"ALERT-{today}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        "DAILY PUBLISH ALERT: no article PR today: "
        + json.dumps(result, ensure_ascii=False),
        file=sys.stderr,
    )


class GitHubIssueNotifier:
    """One open issue for daily-publish alerts; comments on repeats, closes on recovery.

    Files and journal lines alone hid a broken image tool for a week (plan
    225), so a day without a PR must reach the owner's GitHub notifications.
    A failing ``gh`` call is printed to stderr and never raises.
    """

    def __init__(self, runner: Callable[..., Any] | None = None):
        self._run = runner or subprocess.run

    def _gh(self, *args: str) -> str | None:
        try:
            done = self._run(
                ["gh", *args], capture_output=True, text=True, timeout=60, check=False
            )
        except (OSError, subprocess.SubprocessError) as err:
            print(f"ALERT CHANNEL FAILED: gh {args[:2]}: {err}", file=sys.stderr)
            return None
        if done.returncode != 0:
            print(
                f"ALERT CHANNEL FAILED: gh {args[:2]}: {done.stderr.strip()[:300]}",
                file=sys.stderr,
            )
            return None
        return str(done.stdout)

    def _open_issue(self) -> str | None:
        out = self._gh(
            "issue",
            "list",
            "--state",
            "open",
            "--search",
            f"{ALERT_TITLE} in:title",
            "--json",
            "number,body",
        )
        if not out:
            return None
        for issue in json.loads(out):
            if ALERT_MARKER in (issue.get("body") or ""):
                return str(issue["number"])
        return None

    def alert(self, today: str, result: dict[str, Any]) -> None:
        text = (
            f"**{today}** — resultado `{result.get('outcome')}`\n\n"
            "```json\n"
            + json.dumps(result, ensure_ascii=False, indent=2)[:6000]
            + "\n```"
        )
        number = self._open_issue()
        if number:
            self._gh("issue", "comment", number, "--body", text)
        else:
            self._gh(
                "issue",
                "create",
                "--title",
                ALERT_TITLE,
                "--body",
                f"{ALERT_MARKER}\nEl temporizador diario (plan 203/225) terminó sin "
                "abrir un PR de artículo, o detectó una herramienta rota. Se "
                "comenta cada repetición y se cierra solo al volver a abrir un PR.\n\n"
                + text,
            )

    def resolve(self, today: str, result: dict[str, Any]) -> None:
        number = self._open_issue()
        if number:
            self._gh(
                "issue",
                "close",
                number,
                "--comment",
                f"{today}: recuperado, PR {result.get('pr_url')}",
            )


def image_tool_health(path: Path = IMAGE_TOOL_HEALTH) -> dict[str, Any] | None:
    """The image generator's last environment failure (plan 225), if any."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as err:
        return {"error": f"unreadable {path.name}: {err}"}
    return data if isinstance(data, dict) else {"error": "unexpected content"}


def notify(
    notifier: Any, today: str, result: dict[str, Any], health: dict[str, Any] | None
) -> None:
    """Route one day's outcome to the owner's alert channel."""
    if notifier is None:
        return
    if health:
        result = {**result, "image_tool_unhealthy": health}
    if result.get("outcome") in OK_OUTCOMES and not health:
        if result.get("outcome") == "pr_created":
            notifier.resolve(today, result)
        return
    notifier.alert(today, result)


def run(
    client: AdminClient,
    cfg: Any,
    *,
    today: str,
    marker_dir: Path = MARKER_DIR,
    collect: bool = True,
    sleep: Callable[[float], None] = time.sleep,
    audience_rank: Optional[
        Callable[[list[dict[str, Any]], Optional[str]], dict[str, Any]]
    ] = None,
) -> dict[str, Any]:
    marker = marker_dir / f"{today}.json"
    if marker.exists():
        return {"outcome": "already_done", "marker": str(marker)}
    deadline = time.monotonic() + getattr(cfg, "deadline_minutes", 120) * 60
    # A run still active at 07:30 (a manual publish, a resumed image wait) used
    # to end the day silently; wait for it instead (plan 225 follow-up).
    while client.get("/v1/admin/publish/status").get("active"):
        if time.monotonic() > deadline:
            result: dict[str, Any] = {"outcome": "publication_active"}
            alert(marker_dir, today, result)
            return result
        sleep(POLL_SECONDS)

    if collect:
        client.post("/v1/admin/collect", {"dry_run": False})
        collection = wait_for_collection(client, cfg.collect_timeout_minutes, sleep)
        if collection.get("status") != "succeeded":
            # A failed cycle still leaves earlier candidates; carry on.
            print(f"Collection ended {collection.get('status')}; using existing pool")

    ledger = load_ledger(marker_dir)
    excluded = excluded_ids(ledger, today, getattr(cfg, "retry_cooldown_days", 14))
    listing = client.get("/v1/admin/articles", status="publishable", page_size=50)
    ranked = rank_candidates(
        listing.get("data", []), cfg.categories, cfg.min_score, excluded
    )
    selection: dict[str, Any] = {"status": "final_score"}
    if audience_rank is not None and ranked:
        # Plan 229: reorder the shortlist by audience fit; the rest keeps its
        # final_score order behind it.
        pool = getattr(cfg, "audience_pool_size", 15)
        audience = audience_rank(ranked[:pool], last_published_category(ledger))
        ranked = list(audience["order"]) + ranked[pool:]
        selection = {
            "status": audience["status"],
            "detail": audience.get("detail", ""),
            "top": audience.get("explain", [])[:5],
        }
    if not ranked:
        result = {"outcome": "no_candidate", "categories": cfg.categories}
        alert(marker_dir, today, result)
        return result

    max_attempts = getattr(cfg, "max_attempts", 3)
    image_wait = getattr(cfg, "image_wait_minutes", 30) * 60
    tried: list[dict[str, Any]] = []
    for candidate in ranked:
        if len(tried) >= max_attempts or time.monotonic() > deadline:
            break
        started = client.post("/v1/admin/publish", {"article_id": candidate["id"]})
        base = {
            "article_id": candidate["id"],
            "title": candidate.get("title"),
            "category": candidate.get("category"),
            "final_score": candidate.get("final_score"),
            "run_id": started.get("run_id"),
            "day": today,
        }
        if started.get("status") in ("waiting_for_image", "succeeded"):
            # An older request for the same article: it resumes (or already
            # finished) on its own. Never spend today's slot on it.
            record_attempt(
                marker_dir, candidate["id"], {**base, "outcome": started["status"]}
            )
            continue
        if started.get("status") == "running":
            # HTTP 409: another publication owns the single-flight slot.
            return {"outcome": "publication_active", "run_id": started.get("run_id")}
        status = wait_for_run(
            client,
            str(started.get("run_id")),
            until_not=frozenset({"queued", "running"}),
            deadline=deadline,
            sleep=sleep,
        )
        if status.get("status") == "waiting_for_image":
            # The image generator draws it and the reconciler resumes the run.
            status = wait_for_run(
                client,
                str(started.get("run_id")),
                until_not=frozenset({"queued", "running", "waiting_for_image"}),
                deadline=min(deadline, time.monotonic() + image_wait),
                sleep=sleep,
            )
        outcome = (
            "timeout"
            if status.get("timed_out") and status.get("status") in ("queued", "running")
            else str(status.get("status"))
        )
        attempt = {
            **base,
            "outcome": outcome,
            "error_code": (status.get("summary") or {}).get("error_code"),
            "error": (status.get("error") or "")[:300] or None,
            "pr_url": status.get("pr_url"),
        }
        record_attempt(marker_dir, candidate["id"], attempt)
        tried.append(attempt)
        if outcome in ("succeeded", "waiting_for_image"):
            result = {
                **attempt,
                "selection": selection,
                "outcome": (
                    "pr_created" if outcome == "succeeded" else "waiting_for_image"
                ),
                "attempts": tried,
                "finished_at": datetime.now(timezone.utc).isoformat(),
            }
            marker_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if outcome == "waiting_for_image":
                # Editorial work is saved, but no PR exists yet: still loud.
                alert(marker_dir, today, result)
            return result

    result = {"outcome": "no_pr", "attempts": tried, "selection": selection}
    alert(marker_dir, today, result)
    return result


def build_audience_rank() -> (
    Callable[[list[dict[str, Any]], Optional[str]], dict[str, Any]]
):
    """Plan 229 ranker wired to the real LLM chain and source catalog."""
    from news_collector.config.sources import ALL_SOURCES
    from news_collector.enrichment.audience_ranker import rank_by_audience
    from news_collector.infrastructure.llm.factory import get_provider

    def audience_rank(
        candidates: list[dict[str, Any]], previous_category: Optional[str]
    ) -> dict[str, Any]:
        return rank_by_audience(
            candidates,
            provider_factory=lambda: get_provider(
                purpose="audience", timeout=180, max_tokens=4096
            ),
            catalog=ALL_SOURCES,
            previous_category=previous_category,
        )

    return audience_rank


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--no-collect", action="store_true", help="Skip the collection cycle."
    )
    args = parser.parse_args(argv)

    from noticiencias.config_manager import load_config

    cfg = load_config().daily_publish
    if not cfg.enabled:
        print("daily_publish disabled in config.toml; nothing to do")
        return 0
    client = AdminClient(cfg.api_url, os.environ.get("ADMIN_API_KEY", ""))
    notifier = (
        GitHubIssueNotifier() if getattr(cfg, "alert_github_issue", True) else None
    )
    today = datetime.now().strftime("%Y-%m-%d")
    health = image_tool_health()
    audience_rank = None
    if getattr(cfg, "audience_fit", True):
        audience_rank = build_audience_rank()
    try:
        result = run(
            client,
            cfg,
            today=today,
            audience_rank=audience_rank,
            # Read at call time: the `run` default is bound at definition.
            marker_dir=MARKER_DIR,
            collect=not args.no_collect,
        )
    except (requests.ConnectionError, requests.Timeout):
        # Also covers an API that accepts connections but never answers.
        print(f"Admin API not reachable at {cfg.api_url}", file=sys.stderr)
        notify(notifier, today, {"outcome": "api_unreachable"}, health)
        return 2
    except DailyPublishError as err:
        print(f"Daily publish failed: {err}", file=sys.stderr)
        notify(notifier, today, {"outcome": "api_error", "error": str(err)}, health)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    notify(notifier, today, result, health)
    if health:
        print(f"IMAGE TOOL UNHEALTHY: {health}", file=sys.stderr)
    return 0 if result.get("outcome") in OK_OUTCOMES and not health else 3


if __name__ == "__main__":
    sys.exit(main())
