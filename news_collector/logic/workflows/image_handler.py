"""
Module role: Resolves the image for an article — downloading remote images,
materializing staged editorial briefs, or queueing a new image brief when
no image is available.

Owns:
- download: fetch a remote image URL and save to the local assets directory
- resolve: orchestrate image resolution (staged brief → HTTP download → queue brief)
- ImageResolution: result dataclass

Does NOT own:
- Canonical identity / slug derivation
- File write for article content
- Git operations
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict
from urllib.parse import urlparse

from news_collector.editorial.hero_alt import is_boilerplate_alt
from news_collector.logic.parsers.image_extractor import is_site_logo_url
from news_collector.logic.workflows.image_briefs import ImageBriefStore, slugify_text
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("ArticleImageHandler")

# Hosts whose images may be downloaded and published as the hero image.
# Strictly limited to scientific agencies with uniform public-domain or CC-BY
# media policies, each registered in frontend `docs/image-rights-register.md`.
# Commercial media outlets and mixed-license repositories stay blocked and
# route to editorial brief / AI conceptual generation.
REMOTE_IMAGE_ALLOWLIST: frozenset[str] = frozenset(
    {
        "images-assets.nasa.gov",
        "photojournal.jpl.nasa.gov",
        "cdn.eso.org",
        "www.noaa.gov",
    }
)

CT_TO_EXT: Dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}

# Plan 142 GUARD: slug allowlist for on-disk asset filenames. Mirrors
# image_briefs._validate_slug (NC-BE-087 S1): ASCII alphanumerics plus `-`/`_`,
# starting with an alphanumeric — no `.`, `/`, `\`, or empty. The identity
# resolver's DB branch can return a preferred slug verbatim, so the writer (not
# the resolver) owns this enforcement.
_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


@dataclass
class ImageResolution:
    """Result of ArticleImageHandler.resolve()."""

    resolved: bool
    image_url: str | None = None
    image_alt: str | None = None
    # Provenance of the resolved asset when it comes from an editorial brief
    # (plan 169); source downloads/local paths carry no brief origin.
    image_origin: str | None = None
    queued_brief: bool = False
    message: str | None = None
    reason: str | None = None


def publication_safe_image_alt(value: object, title: object) -> str:
    """Return usable Spanish alt text without the prohibited generic prefix."""
    candidate = str(value or "").strip()
    if candidate and not candidate.casefold().startswith("imagen de"):
        return candidate

    subject = str(title or "este artículo").strip() or "este artículo"
    return f"Ilustración editorial relacionada con {subject}"


class ArticleImageHandler:
    """
    Resolves the hero image for an article.

    Instantiate once per RefineryEngine.
    """

    def __init__(
        self,
        image_briefs: ImageBriefStore,
        *,
        remote_image_hosts: frozenset[str] | None = None,
    ) -> None:
        self._briefs = image_briefs
        self._remote_image_hosts = (
            REMOTE_IMAGE_ALLOWLIST
            if remote_image_hosts is None
            else frozenset(host.lower() for host in remote_image_hosts)
        )

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def resolve(
        self,
        *,
        article: Dict[str, Any],
        article_id: str,
        canonical_date: str,
        preferred_slug: str | None,
        target_dir: Path,
        download_fn=None,
    ) -> ImageResolution:
        """
        Orchestrate image resolution for one article.

        Priority:
        1. Staged editorial brief (status=editorial_image_ready / resolved)
        2. HTTP URL → download, only for allowlisted hosts; any other source
           image is not reused and the article goes to the editorial image queue
        3. Local (non-http) image path without a verified brief → queue brief
        4. Missing / placeholder → queue brief

        download_fn: optional callable(url, slug, target_dir) -> str | None
        override for the download step (used so test monkeypatches are respected).

        Returns an ImageResolution describing the outcome.
        """
        image_slug = self._derive_slug(
            article, article_id, canonical_date, preferred_slug
        )

        # 1. Check editorial brief store
        existing_brief = self._briefs.find_for_article(article_id, [image_slug])
        resolved_brief_image = self._resolve_brief_image(existing_brief, target_dir)
        if resolved_brief_image:
            logger.info(
                "Using staged editorial image for article {} from brief {}",
                article_id,
                existing_brief.slug if existing_brief else "unknown",
            )
            return ImageResolution(
                resolved=True,
                image_url=resolved_brief_image,
                image_alt=publication_safe_image_alt(
                    existing_brief.draft_alt_text if existing_brief else None,
                    article.get("title", article_id),
                ),
                image_origin=(existing_brief.image_origin if existing_brief else None),
                queued_brief=False,
            )

        # 2. HTTP URL → attempt download
        raw_image_url = article.get("image_url")
        if not raw_image_url:
            meta = article.get("article_metadata")
            if isinstance(meta, dict):
                raw_image_url = meta.get("image_url")
        if isinstance(raw_image_url, str):
            raw_image_url = raw_image_url.strip()

        if raw_image_url and is_site_logo_url(raw_image_url):
            # Generic brand logo (e.g. bioRxiv fallback og:image) is not an
            # article image: skip the download and ask for an editorial image.
            logger.warning(
                "Image for article {} is a site logo ({}); routing to editorial image queue.",
                article_id,
                raw_image_url,
            )
            self._queue_brief(
                article, article_id, image_slug, "missing_source_image", existing_brief
            )
            return ImageResolution(
                resolved=False,
                queued_brief=True,
                reason="missing_source_image",
            )

        if raw_image_url and raw_image_url.startswith("http"):
            if not self._remote_image_allowed(raw_image_url):
                logger.warning(
                    "Source image {} is not reused (host not allowlisted); "
                    "routing article {} to the editorial image queue.",
                    raw_image_url,
                    article_id,
                )
                self._queue_brief(
                    article,
                    article_id,
                    image_slug,
                    "third_party_image_blocked",
                    existing_brief,
                )
                return ImageResolution(
                    resolved=False,
                    queued_brief=True,
                    message=(
                        "The source image is not reused without a licence: "
                        "upload an original or licensed hero image in the "
                        "Images desk and publish again."
                    ),
                    reason="third_party_image_blocked",
                )
            _dl = download_fn if download_fn is not None else self.download
            local_ref = self._attempt_download(
                _dl, raw_image_url, image_slug, target_dir, article_id
            )
            if local_ref:
                return self._resolve_downloaded(
                    article, article_id, image_slug, local_ref, existing_brief
                )
            # Download failed → queue brief
            logger.warning(
                "Failed to download image from {}. Routing article {} to editorial image queue.",
                raw_image_url,
                article_id,
            )
            self._queue_brief(
                article, article_id, image_slug, "image_download_failed", existing_brief
            )
            return ImageResolution(
                resolved=False,
                queued_brief=True,
                reason="image_download_failed",
            )

        # 3. A local filename carries no redistribution permission. The verified
        # editorial brief above is the only trusted local-asset ingress.
        if (
            raw_image_url
            and not raw_image_url.startswith("http")
            and raw_image_url != "~/assets/images/default.png"
        ):
            self._queue_brief(
                article, article_id, image_slug, "unproven_image_rights", existing_brief
            )
            return ImageResolution(
                resolved=False,
                queued_brief=True,
                reason="unproven_image_rights",
                message="La ruta local no acredita derechos: se requiere una imagen editorial verificada.",
            )

        # 4. No image URL or placeholder → queue brief
        reason = (
            "placeholder_image_debt"
            if raw_image_url == "~/assets/images/default.png"
            else "missing_source_image"
        )
        self._queue_brief(article, article_id, image_slug, reason, existing_brief)
        return ImageResolution(resolved=False, queued_brief=True, reason=reason)

    def _remote_image_allowed(self, url: str) -> bool:
        """True when the URL's host (or a parent domain) is allowlisted.

        Compares the lowercased hostname without a leading ``www.``; the dot
        in the suffix check keeps ``evilexample.com`` and
        ``example.com.evil.net`` from matching ``example.com``.
        """
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return any(
            host == allowed or host.endswith("." + allowed)
            for allowed in self._remote_image_hosts
        )

    def download(self, url: str, slug: str, target_dir: Path) -> str | None:
        """
        Download a remote image and save it to the local assets directory.

        Extension is resolved from Content-Type header first, with URL
        heuristic as fallback.

        Returns the Astro-compatible local path (e.g. "~/assets/images/slug.jpg")
        or None if download fails or URL is not HTTP(S).
        """
        from news_collector.infrastructure.requests_client import RobustRequestsClient

        url = str(url).strip()
        if not url or not url.startswith("http"):
            return None

        # Plan 142 GUARD: reject traversal-shaped or otherwise unsafe slugs
        # before any filesystem effect. The publication flow must keep running
        # (briefs still queue), so this is a logged None, never a raise.
        if not _SAFE_SLUG_RE.match(str(slug or "")):
            logger.warning(
                "Refusing to save downloaded image: unsafe slug {!r} "
                "(must match {})",
                slug,
                _SAFE_SLUG_RE.pattern,
            )
            return None

        assets_dir = target_dir / "src/assets/images"
        assets_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Downloading image from {}", url)
        try:
            with RobustRequestsClient() as client:
                response = client.get(url, timeout=15)

            ct = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            ext = CT_TO_EXT.get(ct)
            if not ext:
                url_lower = url.lower().split("?")[0]
                for candidate in (
                    ".png",
                    ".webp",
                    ".avif",
                    ".gif",
                    ".svg",
                    ".jpeg",
                    ".jpg",
                ):
                    if url_lower.endswith(candidate):
                        ext = ".jpg" if candidate == ".jpeg" else candidate
                        break
                else:
                    ext = ".jpg"

            filename = f"{slug}{ext}"
            local_path = assets_dir / filename
            # Plan 142 GUARD (defense-in-depth): the resolved path must stay
            # inside the assets directory, mirroring image_briefs.brief_path
            # and target_repo_writer's NC-BE-015 containment check.
            try:
                local_path.resolve().relative_to(assets_dir.resolve())
            except ValueError:
                logger.warning(
                    "Refusing to save downloaded image: slug {!r} resolves "
                    "outside {}",
                    slug,
                    assets_dir,
                )
                return None
            local_path.write_bytes(response.content)
            logger.info(
                "Image saved: {} ({} KB, {})",
                local_path,
                len(response.content) // 1024,
                ct,
            )
            return f"~/assets/images/{filename}"
        except Exception as e:
            logger.error("Failed to download image {}: {}", url, e)
            return None

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _attempt_download(
        download: Callable[[str, str, Path], str | None],
        url: str,
        slug: str,
        target_dir: Path,
        article_id: str,
    ) -> str | None:
        try:
            return download(url, slug, target_dir)
        except Exception as exc:
            # Transport adapters may raise instead of returning None. Image
            # failure is a pending dependency, never an editorial failure.
            logger.warning("Image download failed for article {}: {}", article_id, exc)
            return None

    def _derive_slug(
        self,
        article: Dict[str, Any],
        article_id: str,
        canonical_date: str,
        preferred_slug: str | None,
    ) -> str:
        if preferred_slug and _SAFE_SLUG_RE.match(preferred_slug):
            return preferred_slug
        if preferred_slug:
            logger.warning(
                "Ignoring unsafe preferred slug {!r} for article {}; using "
                "the deterministic title slug instead.",
                preferred_slug,
                article_id,
            )
        title = str(article.get("title") or "").strip()
        base_slug = slugify_text(title, fallback=f"article-{article_id}")
        candidate = f"{canonical_date}-{base_slug}"
        if not _SAFE_SLUG_RE.match(candidate):
            # ``slugify_text`` returns its fallback verbatim when the title
            # slugifies to empty, so an unsafe article id (or an unexpected
            # canonical_date shape) can reach here — sanitize once more
            # instead of aborting the image step.
            candidate = slugify_text(candidate, fallback="article")
        return candidate

    def _resolve_downloaded(
        self,
        article: Dict[str, Any],
        article_id: str,
        image_slug: str,
        local_ref: str,
        existing_brief: Any,
    ) -> ImageResolution:
        """Resolve a successfully downloaded source image.

        Descriptive source alts pass through. Boilerplate alts prefer a
        human-written alt-brief; without one the image still resolves:
        the `missing_alt_text` brief is queued as an Images-desk advisory
        and frontmatter assembly replaces the placeholder with the
        Spanish headline (`resolve_hero_alt_text`). A missing alt never
        blocks publication.
        """
        logger.info("Updated article image to local asset: {}", local_ref)
        alt = publication_safe_image_alt(
            article.get("image_alt"), article.get("title", article_id)
        )
        if not is_boilerplate_alt(alt):
            return ImageResolution(
                resolved=True,
                image_url=local_ref,
                image_alt=alt,
                queued_brief=False,
            )
        brief_alt = self._resolve_alt_brief(article_id, image_slug)
        if brief_alt:
            return ImageResolution(
                resolved=True,
                image_url=local_ref,
                image_alt=brief_alt,
                queued_brief=False,
            )
        self._queue_brief(
            article, article_id, image_slug, "missing_alt_text", existing_brief
        )
        logger.warning(
            "No usable alt text for article {}: publishing with the "
            "headline fallback; descriptive alt requested in brief '{}'.",
            article_id,
            image_slug,
        )
        return ImageResolution(
            resolved=True,
            image_url=local_ref,
            image_alt=alt,
            queued_brief=True,
        )

    def _resolve_alt_brief(self, article_id: str, image_slug: str) -> str | None:
        """Descriptive alt from a `missing_alt_text` brief, if usable.

        No asset staging required: the source image already downloaded.
        Boilerplate alts never self-accept (that would re-stamp the defect).
        """
        existing_brief = self._briefs.find_for_article(article_id, [image_slug])
        if existing_brief is None:
            return None
        if existing_brief.reason != "missing_alt_text":
            return None
        alt = (existing_brief.draft_alt_text or "").strip()
        if not alt or is_boilerplate_alt(alt) or len(alt) < 5:
            return None
        return alt

    def _resolve_brief_image(self, brief: Any, target_dir: Path) -> str | None:
        if brief is None:
            return None
        if brief.status not in {"editorial_image_ready", "resolved"}:
            return None
        return self._briefs.materialize_uploaded_asset(
            brief=brief,
            target_assets_dir=target_dir / "src" / "assets" / "images",
        )

    def _queue_brief(
        self,
        article: Dict[str, Any],
        article_id: str,
        slug: str,
        reason: str,
        existing_brief: Any,
    ) -> None:
        brief = self._briefs.build_brief(
            article=article,
            slug=slug,
            reason=reason,
            existing=existing_brief,
        )
        brief_path = self._briefs.save_brief(brief)
        logger.info(
            "Queued editorial image brief for article {} at {}", article_id, brief_path
        )
