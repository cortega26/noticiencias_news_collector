#!/usr/bin/env python3
"""Advance the deploy checkout to origin/main when the pipeline is idle (plan 242).

Every Noticiencias systemd unit (admin stack, daily publish, publication
reconciliation, webhook pull) runs from one detached checkout of
``origin/main``. This script is the only way that checkout moves:

1. ``git fetch`` and list what changed between the deployed commit and
   ``origin/main``.
2. Refuse, loudly, when a deploy is unsafe: a publication or collection is
   running, a oneshot unit is running, a guarded timer fires soon, the
   checkout has local edits, a drop-in overrides a managed unit, or Python /
   admin dependencies changed and were not synced (``--deps-synced``).
3. With ``--apply``: check out the commit, import-smoke the entry points
   (rolling back on failure), install changed unit files, ``daemon-reload``
   and restart the admin stack, then wait for ``/healthz``.

Dry-run by default: without ``--apply`` it only fetches and reports.
Exit codes: 0 deployed / nothing to do / dry-run, 1 a step failed,
3 blocked.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404 - fixed git/systemctl argv, no shell, bounded timeout
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

DEFAULT_ROOT = (
    Path.home()
    / "VS_Code_Projects/products/noticiencias/_deploy/noticiencias_news_collector"
)
DEFAULT_UNITS_DIR = Path.home() / ".config/systemd/user"
UNIT_SOURCE_DIR = "config/systemd"
ADMIN_UNIT = "noticiencias-admin.service"
ONESHOT_UNITS = (
    "noticiencias-daily-publish.service",
    "noticiencias-reconcile-publications.service",
    "noticiencias-webhooks-pull.service",
)
MANAGED_UNITS = (
    ADMIN_UNIT,
    *ONESHOT_UNITS,
    "noticiencias-daily-publish.timer",
    "noticiencias-reconcile-publications.timer",
    "noticiencias-webhooks-pull.timer",
)
# Timers whose run must not straddle a deploy (long runs, external effects).
# The 15-minute webhook pull is idempotent and short; it is not guarded.
GUARDED_TIMERS = (
    "noticiencias-daily-publish.timer",
    "noticiencias-reconcile-publications.timer",
)
ADMIN_LOCKFILE = "apps/admin/package-lock.json"
SMOKE_COMMANDS = (
    ("-c", "import news_collector.serving.api"),
    ("scripts/ops/daily_publish.py", "--help"),
    ("scripts/ops/reconcile_publication_attempts.py", "--help"),
    ("scripts/ops/pull_webhook_receipts.py", "--help"),
)
EXIT_FAILED = 1
COMMAND_TIMEOUT_S = 180
EXIT_BLOCKED = 3


def dependency_changes(changed: Iterable[str]) -> list[str]:
    """Changed files that need a dependency sync of the deploy checkout."""
    return sorted(
        path
        for path in changed
        if path == "pyproject.toml"
        or (path.startswith("requirements") and path.endswith(".txt"))
        or path == ADMIN_LOCKFILE
    )


def _api_reasons(api_status: Mapping[str, Mapping[str, Any] | None]) -> list[str]:
    reasons = []
    for kind, status in sorted(api_status.items()):
        if status is None:
            reasons.append(f"admin API {kind} status unreachable: cannot prove idle")
        elif status.get("active"):
            reasons.append(f"{kind} run {status.get('run_id')} is active")
    return reasons


def _unit_reasons(unit_states: Mapping[str, str]) -> list[str]:
    running = {"active", "activating", "reloading", "deactivating"}
    return [
        f"{unit} is {state}"
        for unit, state in sorted(unit_states.items())
        if state in running
    ]


def _timer_reasons(
    timer_next: Mapping[str, datetime | None], now: datetime, min_gap: timedelta
) -> list[str]:
    return [
        f"{timer} fires at {when.isoformat()}"
        for timer, when in sorted(timer_next.items())
        if when is not None and now <= when <= now + min_gap
    ]


def busy_reasons(
    api_status: Mapping[str, Mapping[str, Any] | None],
    unit_states: Mapping[str, str],
    timer_next: Mapping[str, datetime | None],
    *,
    now: datetime,
    min_gap: timedelta,
) -> list[str]:
    """Why the pipeline is not idle; empty when a deploy is safe."""
    return (
        _api_reasons(api_status)
        + _unit_reasons(unit_states)
        + _timer_reasons(timer_next, now, min_gap)
    )


def drop_in_overrides(units_dir: Path, units: Iterable[str]) -> list[str]:
    """Drop-ins that would silently override a tracked unit file."""
    return sorted(
        str(conf) for unit in units for conf in (units_dir / f"{unit}.d").glob("*.conf")
    )


def units_to_install(
    read_source: Callable[[str], bytes | None], units_dir: Path
) -> list[str]:
    """Managed units whose installed file differs from the target commit's."""
    stale = []
    for unit in MANAGED_UNITS:
        source = read_source(unit)
        installed = units_dir / unit
        if source is None:
            continue
        if not installed.is_file() or installed.read_bytes() != source:
            stale.append(unit)
    return stale


@dataclass
class Assessment:
    current: str
    target: str
    changed: list[str]
    blockers: list[str] = field(default_factory=list)
    units: list[str] = field(default_factory=list)

    @property
    def moves(self) -> bool:
        return self.current != self.target


class Runtime:
    """Side effects (git, systemctl, HTTP), kept apart for tests."""

    def __init__(self, root: Path, api_url: str) -> None:
        self.root = root
        self.api_url = api_url.rstrip("/")

    def run(self, *args: str, check: bool = True) -> str:
        # argv is built only from literals in this module (git, systemctl and
        # their fixed subcommands); never a shell, always bounded.
        done = subprocess.run(  # nosec B603  # nosemgrep
            args,
            cwd=self.root,
            check=check,
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT_S,
        )
        return done.stdout.strip()

    def git(self, *args: str) -> str:
        return self.run("git", *args)

    def systemctl(self, *args: str, check: bool = True) -> str:
        return self.run("systemctl", "--user", *args, check=check)

    def api_status(self, kind: str) -> Mapping[str, Any] | None:
        url = f"{self.api_url}/v1/admin/{kind}/status"
        try:
            with urllib.request.urlopen(url, timeout=10) as response:  # nosec B310
                payload = json.loads(response.read())
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def healthy(self) -> bool:
        try:
            with urllib.request.urlopen(  # nosec B310 - fixed local URL
                f"{self.api_url}/healthz", timeout=5
            ) as response:
                return bool(response.status == 200)
        except (urllib.error.URLError, OSError):
            return False

    def unit_states(self, units: Sequence[str]) -> dict[str, str]:
        out = self.systemctl("is-active", *units, check=False).splitlines()
        return dict(zip(units, out, strict=True))

    def timer_next(self, timers: Sequence[str]) -> dict[str, datetime | None]:
        raw = self.systemctl("list-timers", "--all", "-o", "json", *timers)
        found = {row["unit"]: row.get("next") for row in json.loads(raw or "[]")}
        return {
            timer: (
                datetime.fromtimestamp(found[timer] / 1e6, timezone.utc)
                if found.get(timer)
                else None
            )
            for timer in timers
        }

    def unit_source(self, commit: str, unit: str) -> bytes | None:
        done = subprocess.run(  # nosec B603 B607  # nosemgrep
            ("git", "show", f"{commit}:{UNIT_SOURCE_DIR}/{unit}"),
            cwd=self.root,
            capture_output=True,
            timeout=COMMAND_TIMEOUT_S,
        )
        return done.stdout if done.returncode == 0 else None

    def smoke(self) -> str | None:
        """First failing entry-point import, or None."""
        python = str(self.root / ".venv/bin/python")
        env = {**os.environ, "PYTHONPATH": str(self.root)}
        for command in SMOKE_COMMANDS:
            done = subprocess.run(  # nosec B603  # nosemgrep
                (python, *command),
                cwd=self.root,
                env=env,
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT_S,
            )
            if done.returncode != 0:
                return f"{' '.join(command)}: {done.stderr.strip()[-800:]}"
        return None


def assess(
    rt: Runtime,
    *,
    units_dir: Path,
    deps_synced: bool,
    min_gap: timedelta,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> Assessment:
    rt.git("fetch", "--quiet", "origin")
    current = rt.git("rev-parse", "HEAD")
    target = rt.git("rev-parse", "origin/main")
    changed = rt.git("diff", "--name-only", current, target).splitlines()
    found = Assessment(current=current, target=target, changed=changed)
    if rt.git("status", "--porcelain", "--untracked-files=no"):
        found.blockers.append("deploy checkout has local edits to tracked files")
    found.blockers += busy_reasons(
        {kind: rt.api_status(kind) for kind in ("publish", "collect")},
        rt.unit_states(ONESHOT_UNITS),
        rt.timer_next(GUARDED_TIMERS),
        now=now(),
        min_gap=min_gap,
    )
    found.blockers += [
        f"drop-in overrides a managed unit: {path}"
        for path in drop_in_overrides(units_dir, MANAGED_UNITS)
    ]
    if not deps_synced:
        found.blockers += [
            f"dependencies changed ({path}): sync the deploy checkout, "
            "then re-run with --deps-synced"
            for path in dependency_changes(changed)
        ]
    return found


def install_units(
    rt: Runtime, commit: str, units_dir: Path, units: Sequence[str]
) -> None:
    for unit in units:
        source = rt.unit_source(commit, unit)
        if source is not None:
            (units_dir / unit).write_bytes(source)
    rt.systemctl("daemon-reload")


def wait_healthy(rt: Runtime, timeout_s: float, sleep=time.sleep) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if rt.healthy():
            return True
        sleep(3)
    return False


def apply(rt: Runtime, found: Assessment, units_dir: Path) -> int:
    if found.moves:
        rt.git("checkout", "--quiet", "--detach", found.target)
        failure = rt.smoke()
        if failure:
            rt.git("checkout", "--quiet", "--detach", found.current)
            print(f"FAILED import smoke, rolled back to {found.current}: {failure}")
            return EXIT_FAILED
    units = units_to_install(lambda u: rt.unit_source(found.target, u), units_dir)
    if units:
        install_units(rt, found.target, units_dir, units)
        print(f"installed units: {', '.join(units)}")
    if found.moves or ADMIN_UNIT in units:
        rt.systemctl("restart", ADMIN_UNIT)
        if not wait_healthy(rt, timeout_s=120):
            print(f"FAILED: {ADMIN_UNIT} not healthy after restart")
            return EXIT_FAILED
    print(f"deployed {found.target}" if found.moves else "already up to date")
    return 0


def report(found: Assessment, units: Sequence[str]) -> None:
    print(f"deployed: {found.current}")
    print(f"target:   {found.target} ({len(found.changed)} files changed)")
    if units:
        print(f"units to install: {', '.join(units)}")
    for reason in found.blockers:
        print(f"BLOCKED: {reason}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--apply", action="store_true", help="Deploy (default: dry-run)."
    )
    parser.add_argument(
        "--deps-synced",
        action="store_true",
        help="Dependency files changed and the deploy venv/node_modules were synced.",
    )
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--units-dir", type=Path, default=DEFAULT_UNITS_DIR)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--min-gap-minutes", type=int, default=20)
    args = parser.parse_args(argv)

    rt = Runtime(args.root, args.api_url)
    found = assess(
        rt,
        units_dir=args.units_dir,
        deps_synced=args.deps_synced,
        min_gap=timedelta(minutes=args.min_gap_minutes),
    )
    report(
        found,
        units_to_install(lambda u: rt.unit_source(found.target, u), args.units_dir),
    )
    if found.blockers:
        return EXIT_BLOCKED
    if not args.apply:
        print("dry-run: nothing changed (use --apply)")
        return 0
    return apply(rt, found, args.units_dir)


if __name__ == "__main__":
    sys.exit(main())
