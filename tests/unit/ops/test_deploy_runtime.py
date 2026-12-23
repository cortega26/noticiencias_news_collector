"""Plan 242: every runtime unit runs from the deploy checkout, moved only when idle.

Before this plan the daily job ran the canonical checkout (with uncommitted
WIP, via the venv's editable install) and the reconcilers ran a copied snapshot
from 2026-10-26 that nobody regenerated.
"""

from __future__ import annotations

import configparser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.ops import deploy_runtime as deploy

REPO_ROOT = Path(__file__).resolve().parents[3]
UNITS = REPO_ROOT / "config" / "systemd"
DEPLOY_ROOT = (
    "%h/VS_Code_Projects/products/noticiencias/_deploy/noticiencias_news_collector"
)
NOW = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
IDLE_API = {"publish": {"active": False}, "collect": {"active": False}}


def _unit(name: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment,method-assign]
    parser.read_string((UNITS / name).read_text(encoding="utf-8"))
    return parser


def _busy(**overrides):
    args = {
        "api_status": IDLE_API,
        "unit_states": {"noticiencias-daily-publish.service": "failed"},
        "timer_next": {"noticiencias-daily-publish.timer": NOW + timedelta(hours=9)},
    }
    args.update(overrides)
    return deploy.busy_reasons(**args, now=NOW, min_gap=timedelta(minutes=20))


# --- tracked unit files -------------------------------------------------------


@pytest.mark.parametrize("name", deploy.MANAGED_UNITS)
def test_every_managed_unit_is_tracked(name):
    assert (UNITS / name).is_file()


@pytest.mark.parametrize(
    "name", [u for u in deploy.MANAGED_UNITS if u.endswith(".service")]
)
def test_services_run_from_the_deploy_checkout(name):
    text = (UNITS / name).read_text(encoding="utf-8")
    service = _unit(name)["Service"]

    assert service["WorkingDirectory"] == DEPLOY_ROOT
    assert "products/noticiencias/noticiencias_news_collector" not in text
    assert "noticiencias-serving-" not in text
    if name != deploy.ADMIN_UNIT:
        assert f"Environment=PYTHONPATH={DEPLOY_ROOT}" in text
        assert service["ExecStart"].startswith(f"{DEPLOY_ROOT}/.venv/bin/python ")


def test_github_reconciler_requires_its_token_file():
    service = _unit("noticiencias-reconcile-publications.service")["Service"]
    assert service["EnvironmentFile"] == (
        "%h/.config/noticiencias-reconciler/reconcile.env"
    )
    assert "--github" in service["ExecStart"]


def test_admin_stack_does_not_auto_reload_in_production():
    assert "Environment=SERVING_RELOAD=0" in (UNITS / deploy.ADMIN_UNIT).read_text()


@pytest.mark.parametrize(
    "name", [u for u in deploy.MANAGED_UNITS if u.endswith(".timer")]
)
def test_each_timer_has_its_tracked_service(name):
    target = _unit(name)["Timer"].get("Unit", name.replace(".timer", ".service"))
    assert target in deploy.MANAGED_UNITS


# --- idle detection -----------------------------------------------------------


def test_idle_pipeline_has_no_reasons():
    assert _busy() == []


def test_active_publication_blocks():
    reasons = _busy(
        api_status={**IDLE_API, "publish": {"active": True, "run_id": "242"}}
    )
    assert reasons == ["publish run 242 is active"]


def test_unreachable_api_blocks_because_idle_cannot_be_proven():
    assert "unreachable" in _busy(api_status={**IDLE_API, "collect": None})[0]


def test_running_oneshot_blocks_but_a_failed_one_does_not():
    reasons = _busy(
        unit_states={
            "noticiencias-daily-publish.service": "failed",
            "noticiencias-reconcile-publications.service": "activating",
        }
    )
    assert reasons == ["noticiencias-reconcile-publications.service is activating"]


def test_guarded_timer_firing_soon_blocks():
    soon = NOW + timedelta(minutes=10)
    reasons = _busy(timer_next={"noticiencias-daily-publish.timer": soon})
    assert reasons == [f"noticiencias-daily-publish.timer fires at {soon.isoformat()}"]


# --- change classification ----------------------------------------------------


def test_dependency_changes_need_a_sync():
    changed = [
        "pyproject.toml",
        "apps/admin/package-lock.json",
        "requirements-dev.txt",
        "news_collector/serving/api.py",
        "apps/admin/src/pages/triage.astro",
    ]
    assert deploy.dependency_changes(changed) == [
        "apps/admin/package-lock.json",
        "pyproject.toml",
        "requirements-dev.txt",
    ]


def test_drop_in_that_overrides_a_managed_unit_is_reported(tmp_path):
    drop = tmp_path / "noticiencias-webhooks-pull.service.d"
    drop.mkdir()
    (drop / "90-noticiencias-runtime.conf").write_text("[Service]\n")
    (drop / "90-noticiencias-runtime.conf.bak-2b32e458").write_text("x")

    found = deploy.drop_in_overrides(tmp_path, deploy.MANAGED_UNITS)

    assert found == [str(drop / "90-noticiencias-runtime.conf")]


def test_only_differing_units_are_installed(tmp_path):
    sources = {u: f"[Unit]\n# {u}\n".encode() for u in deploy.MANAGED_UNITS}
    for unit in deploy.MANAGED_UNITS[1:]:
        (tmp_path / unit).write_bytes(sources[unit])

    assert deploy.units_to_install(sources.get, tmp_path) == [deploy.ADMIN_UNIT]


# --- assess / apply with a fake runtime --------------------------------------


class FakeRuntime:
    def __init__(self, tmp_path, *, changed=(), dirty="", smoke=None, healthy=True):
        self.root = tmp_path
        self.calls: list[tuple[str, ...]] = []
        self._changed = list(changed)
        self._dirty = dirty
        self._smoke = smoke
        self._healthy = healthy
        self.sources = {u: f"# {u}\n".encode() for u in deploy.MANAGED_UNITS}

    def git(self, *args):
        self.calls.append(("git", *args))
        answers = {
            "rev-parse": "old" if args[-1] == "HEAD" else "new",
            "diff": "\n".join(self._changed),
            "status": self._dirty,
        }
        return answers.get(args[0], "")

    def systemctl(self, *args, check=True):
        self.calls.append(("systemctl", *args))
        return ""

    def api_status(self, kind):
        return {"active": False}

    def unit_states(self, units):
        return {u: "inactive" for u in units}

    def timer_next(self, timers):
        return {t: None for t in timers}

    def unit_source(self, commit, unit):
        return self.sources.get(unit)

    def smoke(self):
        return self._smoke

    def healthy(self):
        return self._healthy


def _assess(rt, tmp_path, *, deps_synced=False):
    return deploy.assess(
        rt,
        units_dir=tmp_path,
        deps_synced=deps_synced,
        min_gap=timedelta(minutes=20),
        now=lambda: NOW,
    )


def test_dirty_checkout_and_unsynced_dependencies_block(tmp_path):
    rt = FakeRuntime(tmp_path, changed=["pyproject.toml"], dirty=" M api.py")

    found = _assess(rt, tmp_path)

    assert found.blockers[0] == "deploy checkout has local edits to tracked files"
    assert "pyproject.toml" in found.blockers[1]
    assert _assess(rt, tmp_path, deps_synced=True).blockers == found.blockers[:1]


def test_failed_smoke_rolls_back_and_does_not_restart(tmp_path, capsys):
    rt = FakeRuntime(tmp_path, smoke="scripts/ops/daily_publish.py: ImportError")
    found = _assess(rt, tmp_path)

    assert deploy.apply(rt, found, tmp_path) == deploy.EXIT_FAILED

    checkouts = [c[-1] for c in rt.calls if c[:2] == ("git", "checkout")]
    assert checkouts == ["new", "old"]
    assert not any(c[:2] == ("systemctl", "restart") for c in rt.calls)
    assert "rolled back to old" in capsys.readouterr().out


def test_successful_deploy_installs_units_and_restarts_admin(tmp_path):
    rt = FakeRuntime(tmp_path)
    found = _assess(rt, tmp_path)

    assert deploy.apply(rt, found, tmp_path) == 0

    assert (tmp_path / deploy.ADMIN_UNIT).read_bytes() == rt.sources[deploy.ADMIN_UNIT]
    assert ("systemctl", "daemon-reload") in rt.calls
    assert ("systemctl", "restart", deploy.ADMIN_UNIT) in rt.calls


def test_unhealthy_admin_after_restart_fails_loudly(tmp_path, monkeypatch):
    rt = FakeRuntime(tmp_path, healthy=False)
    found = _assess(rt, tmp_path)
    monkeypatch.setattr(deploy, "wait_healthy", lambda rt, timeout_s: False)

    assert deploy.apply(rt, found, tmp_path) == deploy.EXIT_FAILED


def test_up_to_date_with_installed_units_does_nothing(tmp_path, capsys):
    rt = FakeRuntime(tmp_path)
    for unit, source in rt.sources.items():
        (tmp_path / unit).write_bytes(source)
    found = deploy.Assessment(current="same", target="same", changed=[])

    assert deploy.apply(rt, found, tmp_path) == 0

    assert not [c for c in rt.calls if c[0] == "systemctl" or c[1] == "checkout"]
    assert "already up to date" in capsys.readouterr().out
