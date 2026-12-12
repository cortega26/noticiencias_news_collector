from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_path = Path(__file__).resolve().parents[2] / "scripts" / "patch_scrapling_metadata.py"
_spec = importlib.util.spec_from_file_location("patch_scrapling_metadata", _path)
patcher = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = patcher
_spec.loader.exec_module(patcher)


def test_patch_replaces_only_the_scrapling_orjson_requirement():
    metadata = (
        "Name: scrapling\n"
        "Version: 0.4.15\n"
        "Requires-Dist: lxml>=6\n"
        "Requires-Dist: orjson>=3.11.8\n"
    )

    patched = patcher.patch_metadata_text(metadata)

    assert "Requires-Dist: orjson" not in patched
    assert "Requires-Dist: meteorjson[orjson]>=3.13.0,<4" in patched
    assert "Requires-Dist: lxml>=6" in patched
    assert patcher.patch_metadata_text(patched) == patched


def test_patch_fails_closed_when_scrapling_metadata_changes():
    with pytest.raises(ValueError, match="Expected one Scrapling orjson requirement"):
        patcher.patch_metadata_text("Name: scrapling\nVersion: 0.5.4\n")
