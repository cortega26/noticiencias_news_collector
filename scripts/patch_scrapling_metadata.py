"""Align Scrapling metadata with the locked Meteorjson replacement.

Scrapling currently hard-declares `orjson`; this project installs
`meteorjson[orjson]` and removes the vulnerable upstream distribution. This
targeted post-install patch keeps package metadata truthful so `pip check`
recognizes the actual replacement dependency.
"""

from __future__ import annotations

import re
import site
from pathlib import Path

_ORJSON_REQUIREMENT = re.compile(
    r"^Requires-Dist:\s*orjson(?:\s|[<=>!~;\[])", re.IGNORECASE
)
_METEORJSON_REQUIREMENT = re.compile(
    r"^Requires-Dist:\s*meteorjson(?:\s|[<=>!~;\[])", re.IGNORECASE
)
_REPLACEMENT = "Requires-Dist: meteorjson[orjson]>=3.13.0,<4"


def patch_metadata_text(metadata_text: str) -> str:
    """Replace exactly Scrapling's upstream JSON requirement with Meteorjson."""
    lines = metadata_text.splitlines()
    matches = [i for i, line in enumerate(lines) if _ORJSON_REQUIREMENT.match(line)]
    if len(matches) == 1:
        lines[matches[0]] = _REPLACEMENT
    elif not matches and any(_METEORJSON_REQUIREMENT.match(line) for line in lines):
        return metadata_text
    else:
        raise ValueError(
            "Expected one Scrapling orjson requirement or an existing Meteorjson "
            f"requirement; found {len(matches)} orjson requirements"
        )

    patched = "\n".join(lines)
    return patched + ("\n" if metadata_text.endswith("\n") else "")


def patch_installed_metadata() -> bool:
    """Patch the installed Scrapling distribution metadata once."""
    candidates = [
        metadata_file
        for site_packages in site.getsitepackages()
        for metadata_file in Path(site_packages).glob("scrapling-*.dist-info/METADATA")
    ]
    if len(candidates) != 1:
        raise FileNotFoundError(
            "Expected one installed Scrapling METADATA file; "
            f"found {len(candidates)}"
        )

    metadata_file = candidates[0]
    original = metadata_file.read_text(encoding="utf-8")
    patched = patch_metadata_text(original)
    if patched == original:
        return False
    metadata_file.write_text(patched, encoding="utf-8")
    return True


if __name__ == "__main__":
    changed = patch_installed_metadata()
    print(
        "[scrapling-metadata] Replaced orjson with Meteorjson"
        if changed
        else "[scrapling-metadata] Meteorjson requirement already present"
    )
