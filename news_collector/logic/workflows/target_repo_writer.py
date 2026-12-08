"""
Module role: Manages file I/O for the target post repository — writing article
files, maintaining the sidecar manifest, and resolving existing file identities.

Owns:
- write_article: atomic file write with path-traversal guard + manifest update + prune
- load_manifest / update_manifest: manifest load/persist lifecycle (atomic JSON write)
- find_existing_file: O(1) manifest lookup with O(n) slow-scan fallback + self-heal

Does NOT own:
- Canonical identity resolution (see publication_identity.py)
- Git operations
- Image download
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Dict

import yaml

from news_collector.contracts import MANIFEST_FILENAME
from news_collector.contracts.social_publication import stamp_social_frontmatter
from news_collector.logic.workflows.published_content_utils import (
    prune_hero_placeholder_allowlist_for_post,
)
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("TargetRepoWriter")


class ManifestUnreadableError(RuntimeError):
    """The frontend refinery manifest exists but cannot be parsed (plan 245)."""


@dataclass(frozen=True)
class PendingImageAsset:
    """Image bytes resolved outside the target checkout, ready to materialize."""

    filename: str
    content: bytes


class TargetRepoWriter:
    """
    Handles all file-system I/O for the target post repository.

    Instantiate once per RefineryEngine.  The manifest is lazily loaded and
    cached in memory across multiple calls within the same process lifetime.
    """

    def __init__(self) -> None:
        self._manifest_cache: Dict[str, str] = {}
        self._manifest_loaded: bool = False

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_image_filename(filename: str) -> None:
        if (
            filename in {"", ".", ".."}
            or Path(filename).name != filename
            or "\\" in filename
        ):
            raise ValueError(f"Unsafe image asset filename: {filename!r}")

    def write_image_asset(self, *, target_dir: Path, asset: PendingImageAsset) -> Path:
        """Atomically write one staged hero image inside the target checkout."""
        filename = asset.filename
        self._validate_image_filename(filename)

        assets_dir = target_dir / "src" / "assets" / "images"
        assets_dir.mkdir(parents=True, exist_ok=True)
        resolved_target_dir = target_dir.resolve()
        resolved_assets_dir = assets_dir.resolve()
        resolved_target = (assets_dir / filename).resolve()
        try:
            resolved_assets_dir.relative_to(resolved_target_dir)
            resolved_target.relative_to(resolved_assets_dir)
        except ValueError as err:
            raise ValueError("Image asset path escapes the target checkout") from err

        staged_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=resolved_assets_dir,
                prefix=f".{filename}.",
                suffix=".tmp",
                delete=False,
            ) as staged_file:
                staged_path = Path(staged_file.name)
                staged_file.write(asset.content)
            os.replace(staged_path, resolved_target)
        except OSError:
            if staged_path is not None:
                with suppress(OSError):
                    staged_path.unlink(missing_ok=True)
            raise

        return resolved_target

    def write_article(
        self,
        *,
        posts_dir: Path,
        output_filename: str,
        content: str,
        article_id: str,
        target_dir: Path,
    ) -> Path:
        """
        Write refined article content to *posts_dir/output_filename*.

        Raises:
            ValueError: if *output_filename* would resolve outside *posts_dir*
                        (path-traversal guard).
            OSError: on underlying file-system errors.

        Returns the Path to the written file.
        """
        posts_dir.mkdir(parents=True, exist_ok=True)
        target_file_path = posts_dir / output_filename

        resolved_target = target_file_path.resolve()
        resolved_posts = posts_dir.resolve()

        # NC-BE-015 S0 GUARD: Path Traversal Check
        try:
            resolved_target.relative_to(resolved_posts)
        except ValueError as err:
            raise ValueError(
                f"Path traversal detected: {resolved_target} is outside {resolved_posts}"
            ) from err

        # Social distribution stamping (plan social-distribution §9): assign or
        # preserve the `social` opt-in on the generated front-matter, reading the
        # previous target file when it exists. An unreadable / unparseable prior
        # file blocks the write (ValueError) rather than being treated as new.
        # RefineryEngine already catches ValueError from write_article.
        previous_content: str | None = None
        if target_file_path.exists():
            try:
                previous_content = target_file_path.read_text(encoding="utf-8")
            except OSError as err:
                raise ValueError(
                    f"Cannot read previous target file {target_file_path}: {err}"
                ) from err
        content = stamp_social_frontmatter(content, previous_content)

        target_file_path.write_text(content, encoding="utf-8")
        logger.info("Written content to {}", target_file_path)

        if prune_hero_placeholder_allowlist_for_post(target_dir, target_file_path):
            logger.info(
                "Removed stale hero placeholder allowlist entry for {}", output_filename
            )

        self.update_manifest(posts_dir, article_id, output_filename)
        return target_file_path

    def load_manifest(self, posts_dir: Path) -> None:
        """Load the sidecar manifest into memory if not already loaded."""
        if self._manifest_loaded:
            return

        manifest_path = posts_dir / MANIFEST_FILENAME
        if manifest_path.exists():
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError(f"expected an object, got {type(data).__name__}")
                self._manifest_cache = data
                self._manifest_loaded = True
                logger.info("Loaded refinery manifest with {} entries", len(data))
            except (OSError, ValueError) as e:
                # Plan 245: an unreadable manifest must stop the write.
                # Continuing with an empty cache made the next update_manifest
                # persist a one-entry manifest over the real one.
                raise ManifestUnreadableError(
                    f"Refinery manifest at {manifest_path} is unreadable: {e}"
                ) from e
        else:
            self._manifest_cache = {}
        self._manifest_loaded = True

    def update_manifest(self, posts_dir: Path, article_id: str, filename: str) -> None:
        """
        Update the in-memory cache and atomically persist the manifest to disk.

        Uses tmp + os.replace() so the manifest is always complete JSON even on
        process interruption (B-05 / F-0025).
        """
        self.load_manifest(posts_dir)  # ensure loaded

        if self._manifest_cache.get(article_id) == filename:
            return  # no change

        self._manifest_cache[article_id] = filename

        try:
            manifest_path = posts_dir / MANIFEST_FILENAME
            tmp_path = manifest_path.with_suffix(".tmp")
            tmp_path.write_text(
                f"{json.dumps(self._manifest_cache, indent=2, sort_keys=True)}\n",
                encoding="utf-8",
            )
            os.replace(str(tmp_path), str(manifest_path))
        except OSError as e:
            logger.error("Failed to persist manifest: {}", e)
            raise

    def find_existing_file(self, posts_dir: Path, article_id: str) -> Path | None:
        """
        Scan for an existing file for *article_id*.

        Strategy:
        1. Manifest fast path (O(1)).
        2. Linear scan fallback (O(n)) — reads first 50 lines of each .md file.
           Self-heals the manifest when a match is found via slow scan.

        Returns the Path if found, None otherwise.
        """
        if not posts_dir.exists():
            return None

        # 1. Manifest fast path
        self.load_manifest(posts_dir)
        if article_id in self._manifest_cache:
            filename = self._manifest_cache[article_id]
            file_path = posts_dir / filename
            if file_path.exists():
                logger.info("Manifest hit: {} -> {}", article_id, filename)
                return file_path
            else:
                logger.warning("Manifest stale: {} not found on disk.", filename)
                # fall through to slow scan

        # 2. Linear scan (slow path)
        logger.info("Slow scan triggered for {}", article_id)
        try:
            for file_path in posts_dir.glob("*.md"):
                try:
                    content_head: list[str] = []
                    with open(file_path, "r") as f:
                        for _ in range(50):
                            line = f.readline()
                            if not line:
                                break
                            content_head.append(line)

                    if self._frontmatter_refinery_id_matches(
                        "".join(content_head), article_id
                    ):
                        # Self-heal the manifest
                        self.update_manifest(posts_dir, article_id, file_path.name)
                        return file_path
                except (OSError, UnicodeDecodeError):
                    continue
        except Exception as e:
            logger.error("Error scanning for existing files: {}", e)

        return None

    @staticmethod
    def _frontmatter_refinery_id_matches(content_head: str, article_id: str) -> bool:
        """Compare the frontmatter ``refinery_id`` value against article_id.

        The value may be dumped by different YAML writers as an int, a plain
        string, or single/double-quoted (``123``, ``"123"``, ``'123'``), so a
        string literal search misidentifies post files.  Parse only the
        frontmatter block and compare the normalized str() value.
        """
        # Normalize line endings: files written on Windows use CRLF, and
        # both the opening marker check and the closing-marker search below
        # assume LF.
        content = content_head.replace("\r\n", "\n")
        if not content.startswith("---\n"):
            return False
        end_marker_idx = content.find("\n---", 4)
        if end_marker_idx == -1:
            # No closing marker within the scanned head (malformed file or
            # head truncated mid-frontmatter): do not guess from the body.
            return False
        frontmatter_block = content[4:end_marker_idx]
        try:
            parsed = yaml.safe_load(frontmatter_block) or {}
        except yaml.YAMLError:
            return False
        if not isinstance(parsed, dict):
            return False
        raw_id = parsed.get("refinery_id")
        return raw_id is not None and str(raw_id).strip() == str(article_id).strip()
