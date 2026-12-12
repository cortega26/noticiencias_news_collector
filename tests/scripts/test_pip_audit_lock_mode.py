from pathlib import Path


def test_every_pip_audit_lock_command_disables_dependency_resolution():
    makefile = Path(__file__).resolve().parents[2] / "Makefile"
    commands = [
        line.strip()
        for line in makefile.read_text(encoding="utf-8").splitlines()
        if "$(PIP_AUDIT)" in line and "-r requirements" in line
    ]

    assert commands
    assert all(
        "--disable-pip" in command and "--require-hashes" in command
        for command in commands
    )
