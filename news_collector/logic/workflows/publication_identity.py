"""
Module role: Resolves canonical publication identity for an article — slug, date, and
filename — before any I/O is performed.

Owns:
- Priority 1: DB canonical slug (immutable identity lock)
- Priority 2: FS scan via TargetRepoWriter manifest (legacy recovery + self-heal)
- Priority 3: Creation mode — derive deterministically from the workflow-
  materialized ``publication_date`` (UTC, plan 267) when supplied, else
  ``published_date``, else ``collected_date``; quarantine
  (UndatedArticleError) when none exist. Never uses runtime clock (LAW-B5).
- Collision avoidance (Priority 3 only)
- extract_slug — pure static helper

Does NOT own:
- DB write lifecycle beyond explicit backfill/register calls
- File writes
- Policy decisions
- Image logic
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict

from news_collector.utils.logger import get_logger
from news_collector.utils.slug import slugify

if TYPE_CHECKING:
    pass

logger = get_logger().create_module_logger("PublicationIdentityResolver")


class UndatedArticleError(ValueError):
    """Quarantine error: an article has no usable date for canonical identity.

    LAW-B5 forbids inventing a non-deterministic date (e.g. ``now()``) at
    identity-resolution time. The engine's ``process_articles`` error
    handler surfaces ``public_message`` and ``error_code`` per article, so
    this article fails publication with a clear reason and the batch
    continues.
    """

    error_code = "E_IDENTITY_NO_DATE"

    def __init__(self, article_id: str, field: str, detail: str = "") -> None:
        self.article_id = article_id
        self.field = field
        message = (
            f"Article {article_id!r} has no usable {field} for canonical "
            "publication identity — refusing to invent a non-deterministic "
            f"date.{(' ' + detail) if detail else ''}"
        )
        super().__init__(message)
        self.public_message = (
            "El artículo no tiene una fecha válida para publicar y el "
            "sistema no inventa fechas (identidad no determinista). "
            "Añade una fecha editorial o revisa los datos de origen."
        )


class EmptyArticleIdError(ValueError):
    """Quarantine error: empty article_id cannot yield deterministic identity.

    LAW-B5 forbids minting randomness (ex-``uuid4`` suffix in the deleted
    second slug path) when the identifier is missing. Fail closed with an
    explicit per-item error carrying ``error_code``/``public_message`` for
    the batch reporter (LAW-B6), like :class:`UndatedArticleError`.
    """

    error_code = "E_IDENTITY_EMPTY_ID"

    def __init__(self, detail: str = "") -> None:
        self.article_id = ""
        message = (
            "Empty article_id cannot yield deterministic publication "
            f"identity — refusing to mint randomness.{(' ' + detail) if detail else ''}"
        )
        super().__init__(message)
        self.public_message = (
            "El artículo no tiene un identificador válido para publicar y "
            "el sistema no inventa identificadores (identidad no "
            "determinista). Revisa los datos de origen."
        )


def _require_nonempty_article_id(article_id: str) -> str:
    """Fail closed on empty identifiers (plan 121 Step 1, LAW-B5).

    Returns the stripped identifier for convenience. Raises
    :class:`EmptyArticleIdError` when ``article_id`` is empty/blank —
    never mints ``uuid4`` randomness.
    """
    if article_id is None or not str(article_id).strip():
        raise EmptyArticleIdError()
    return str(article_id).strip()


class IdentityPersistenceError(ValueError):
    """Explicit per-item error: DB slug persistence failed (plan 121 Step 2).

    LAW-B7 forbids swallowed exceptions — ``backfill_slug``/``register_slug``
    DB outages surface here (not silent recovery / conflated ``False``).
    The engine's ``process_articles`` except-block surfaces ``error_code``/
    ``public_message`` per article (LAW-B6).
    """

    error_code = "E_IDENTITY_PERSISTENCE"

    def __init__(self, article_id: str, detail: str = "") -> None:
        self.article_id = article_id
        message = (
            f"Failed to persist canonical slug for article {article_id!r} "
            f"(DB outage or missing row).{(' ' + detail) if detail else ''}"
        )
        super().__init__(message)
        self.public_message = (
            "No se pudo guardar la identidad de publicación en la base de "
            "datos. El artículo no se publica hasta que la identidad quede "
            "bloqueada. Reintenta más tarde."
        )


class SlugCollisionError(ValueError):
    """Explicit per-item error: slug locked by a different article (plan 121).

    The repository distinguishes same-row retry (``set_canonical_slug`` True)
    from genuine collision (False + warning) — this error plumbs the latter
    through instead of conflating it with idempotent re-registration.
    """

    error_code = "E_IDENTITY_SLUG_COLLISION"

    def __init__(self, article_id: str, slug: str, detail: str = "") -> None:
        self.article_id = article_id
        self.slug = slug
        message = (
            f"Canonical slug {slug!r} for article {article_id!r} collides "
            f"with a different article's locked identity.{(' ' + detail) if detail else ''}"
        )
        super().__init__(message)
        self.public_message = (
            "El identificador de publicación choca con otro artículo ya "
            "publicado. El artículo no se publica para no sobrescribirlo. "
            "Revisa el título/fecha o elige un slug distinto."
        )


class FinalizeSlugError(ValueError):
    """Typed error replacing the bare assert in finalize_slug (plan 121 Step 2).

    Carries error_code/public_message so the batch reporter surfaces a
    per-item outcome instead of an untagged AssertionError (LAW-B6).
    """

    error_code = "E_IDENTITY_FINALIZE_NOT_NEW"

    def __init__(self, detail: str = "") -> None:
        message = (
            "finalize_slug only valid for creation-mode identities "
            f"(is_new=True).{(' ' + detail) if detail else ''}"
        )
        super().__init__(message)
        self.public_message = (
            "La identidad de publicación ya está bloqueada y no puede "
            "regenerarse. Reintenta la publicación desde el estado actual."
        )


@dataclass
class PublicationIdentity:
    final_slug: str  # e.g. "2024-01-25-my-article"
    canonical_date: str  # e.g. "2024-01-25"
    output_filename: str  # e.g. "2024-01-25-my-article.md"
    is_new: bool  # True = creation mode; False = recovered from DB or FS


MANUAL_INGEST_INFERRED_DATE_KEY = (
    "published_date_inferred"  # gitleaks:allow (flag name string, not a credential)
)
"""Metadata flag marking a clock-invented ``published_date`` (plan 100, LAW-B5).

Manual ingest materializes the inference BEFORE persistence and stamps this
flag under ``article_metadata["source_metadata"]["manual_ingest"]``. The
resolver treats such a materialized date as explicit input (see
``_derive_date``) — feed-collected undated articles are never flagged and
still quarantine via ``UndatedArticleError`` (plan 089 boundary).
"""


def infer_manual_published_date(value: datetime | None) -> tuple[datetime, bool]:
    """Single owner of the manual-ingest undated rule (plan 100, LAW-B3).

    Returns ``(published_date, inferred_flag)``: a present date passes
    through untouched (``False``); a missing date is materialized from the
    runtime clock (``True``) so the caller can stamp
    ``MANUAL_INGEST_INFERRED_DATE_KEY`` next to the persisted row.

    Only the manual-ingest entry path may call this. Identity resolution
    itself (``_derive_date``) never invents dates.
    """
    if not value:
        return datetime.now(timezone.utc), True
    return value, False


class PublicationIdentityResolver:
    """
    Resolves the canonical publication identity for an article.

    Instantiate once per RefineryEngine and call resolve() for each article.
    The manifest parameter should be a TargetRepoWriter instance (or any object
    with a find_existing_file(posts_dir, article_id) -> Path | None method).
    """

    def __init__(self, db: Any, manifest: Any) -> None:
        self._db = db
        self._manifest = manifest

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def resolve(
        self,
        article_id: str,
        article: Dict[str, Any],
        posts_dir: Path,
        *,
        publication_date: date | datetime | str | None = None,
    ) -> PublicationIdentity:
        """
        Determine the canonical slug, date, and filename for an article.

        Priority 1: DB canonical slug (immutable identity).
        Priority 2: FS scan via manifest (legacy recovery + self-heal backfill).
        Priority 3: Creation mode — workflow-materialized ``publication_date``
        (UTC, plan 267), else ``published_date``, else ``collected_date``, else
        quarantine (UndatedArticleError). Runtime clock never enters canonical
        identity (LAW-B5).

        Collision avoidance runs only in Priority 3 (slug is already stable in P1/P2).

        Raises EmptyArticleIdError when article_id is empty (LAW-B5 fail-closed,
        never uuid randomness — single identity path is this resolver).
        """
        _require_nonempty_article_id(article_id)
        # Priority 1 — DB (only if slug is well-formed with a date prefix)
        db_slug = self._get_db_slug(article_id)
        canonical_date = self._date_from_slug(db_slug) if db_slug else None
        if db_slug and canonical_date:
            logger.info("Identity: Locked to DB canonical slug: {}", db_slug)
            return PublicationIdentity(
                final_slug=db_slug,
                canonical_date=canonical_date,
                output_filename=f"{db_slug}.md",
                is_new=False,
            )

        # Priority 2 — FS scan
        existing_file = self._manifest.find_existing_file(posts_dir, article_id)
        if existing_file:
            logger.info("Idempotency: Found existing file {}", existing_file.name)
            fn = existing_file.name
            slug = fn.replace(".md", "")
            canonical_date = self._date_from_slug(slug)
            if canonical_date is None:
                raise ValueError(
                    f"Recovered post file '{fn}' for article {article_id} has no "
                    "parseable date prefix; refusing to invent a non-deterministic date."
                )
            # Self-heal: write slug into DB — failure is an explicit per-item
            # error (LAW-B6), never silent recovery as locked (plan 121 Step 2).
            if not self.backfill_slug(article_id, slug):
                raise IdentityPersistenceError(
                    article_id,
                    detail=f"FS-recovered slug {slug!r} could not be locked",
                )
            return PublicationIdentity(
                final_slug=slug,
                canonical_date=canonical_date,
                output_filename=fn,
                is_new=False,
            )

        # Priority 3 — Creation mode (also handles malformed DB slug)
        canonical_date = self._derive_date(article, publication_date=publication_date)
        logger.info("Identity resolved with intended date: {}", canonical_date)
        # Derive a provisional slug from the article title so resolve() always
        # returns a complete identity.  The engine calls finalize_slug() after
        # AI editing to replace this with the translated-title slug.
        title = article.get("title", "")
        title_content = f"title: {title}" if title else ""
        slug_part = (
            self.extract_slug(title_content, article_id)
            if title_content
            else f"article-{article_id}"
        )

        final_slug = f"{canonical_date}-{slug_part}"
        output_filename = f"{final_slug}.md"

        # Collision avoidance
        target = posts_dir / output_filename
        iteration = 1
        while target.exists():
            final_slug = f"{canonical_date}-{slug_part}-{iteration}"
            output_filename = f"{final_slug}.md"
            target = posts_dir / output_filename
            iteration += 1

        return PublicationIdentity(
            final_slug=final_slug,
            canonical_date=canonical_date,
            output_filename=output_filename,
            is_new=True,
        )

    def finalize_slug(
        self,
        identity: PublicationIdentity,
        refined_content: str,
        article_id: str,
        posts_dir: Path,
        extract_slug_fn=None,
    ) -> PublicationIdentity:
        """
        Complete a creation-mode identity after AI editing.

        Derives the slug from refined_content, applies collision avoidance,
        and returns a new PublicationIdentity with all fields populated.

        extract_slug_fn: optional callable(content, article_id) -> str to override
        the default static extract_slug (used so test monkeypatches are respected).

        Only valid to call when identity.is_new is True.

        Raises EmptyArticleIdError when article_id is empty (LAW-B5 fail-closed).
        Raises FinalizeSlugError (typed, with error_code/public_message) when
        called on a locked identity — replaces the bare assert (LAW-B6).
        """
        _require_nonempty_article_id(article_id)
        if not identity.is_new:
            raise FinalizeSlugError()

        canonical_date = identity.canonical_date
        _slug_fn = extract_slug_fn if extract_slug_fn is not None else self.extract_slug
        slug_part = _slug_fn(refined_content, article_id)

        final_slug = f"{canonical_date}-{slug_part}"
        output_filename = f"{final_slug}.md"

        # Collision avoidance
        target_file_path = posts_dir / output_filename
        iteration = 1
        while target_file_path.exists():
            final_slug = f"{canonical_date}-{slug_part}-{iteration}"
            output_filename = f"{final_slug}.md"
            target_file_path = posts_dir / output_filename
            iteration += 1

        return PublicationIdentity(
            final_slug=final_slug,
            canonical_date=canonical_date,
            output_filename=output_filename,
            is_new=True,
        )

    def backfill_slug(self, article_id: str, slug: str) -> bool:
        """Write slug to DB (called when identity comes from FS scan).

        Returns True when the slug was persisted (or idempotently
        re-persisted for the same row), False on any failure (collision,
        missing row, DB outage, missing method). LAW-B7: never raises —
        the caller in :meth:`resolve` branches on the result and raises an
        explicit per-item error instead of silently recovering.
        """
        try:
            _require_nonempty_article_id(article_id)
        except EmptyArticleIdError:
            logger.error("Refusing to backfill slug for empty article_id")
            return False
        if not slug or not str(slug).strip():
            logger.error("Refusing to backfill empty slug for article {}", article_id)
            return False
        if not hasattr(self._db, "set_canonical_slug"):
            logger.error("DB has no set_canonical_slug; backfill failed")
            return False
        try:
            ok = self._db.set_canonical_slug(article_id, slug)
            if ok:
                logger.info("Backfilled canonical slug to DB: {}", slug)
            else:
                logger.error(
                    "Backfill of canonical slug {} for article {} refused "
                    "(collision or missing row)",
                    slug,
                    article_id,
                )
            return bool(ok)
        except Exception as e:
            logger.error("Failed to backfill canonical slug: {}", e)
            return False

    def register_slug(self, article_id: str, slug: str) -> bool:
        """
        Lock a new slug in the DB (called after policy approval, B-02 / F-0018).

        Returns True when the slug is locked for this article — covering both
        fresh inserts and idempotent same-row retries (the repository returns
        True for both; LAW-B5 idempotence).

        Raises SlugCollisionError when set_canonical_slug returns False
        (genuine collision with a different article, overwrite refusal, or
        missing row — all mean the identity is NOT locked for this article).
        Raises IdentityPersistenceError on DB outage/misconfiguration or
        empty inputs. Never returns a conflated False (LAW-B7).
        """
        _require_nonempty_article_id(article_id)
        if not slug or not str(slug).strip():
            raise IdentityPersistenceError(article_id, detail="empty slug refused")
        if not hasattr(self._db, "set_canonical_slug"):
            raise IdentityPersistenceError(
                article_id, detail="DB has no set_canonical_slug"
            )
        try:
            result = self._db.set_canonical_slug(article_id, slug)
        except Exception as e:
            logger.error("Failed to persist canonical slug: {}", e)
            raise IdentityPersistenceError(article_id, detail=str(e)) from e
        if result:
            logger.info("Identity Created: {}", slug)
            return True
        logger.error(
            "Canonical slug {} for article {} not locked (collision or "
            "missing row); failing explicitly instead of reporting success",
            slug,
            article_id,
        )
        raise SlugCollisionError(article_id, slug)

    @staticmethod
    def exclusive_create_file(
        posts_dir: Path, output_filename: str, content: str = ""
    ) -> Path:
        """Atomically claim ``posts_dir/output_filename`` via O_EXCL (plan 121).

        This is the FS-level counterpart to the DB unique-index lock in
        :meth:`register_slug`: retry-vs-retry is serialized by the DB (the
        primary lock — ``register_slug`` raises on collision before any FS
        write), while this primitive closes the residual external-writer
        window where a file appears between the resolver's ``exists()`` scan
        and the later write. Single-process sequential behavior is unchanged
        (the ``exists()`` bump loops in ``resolve``/``finalize_slug`` still
        pick the same names; this method is the atomic commit for the chosen
        name).

        Returns the claimed Path. Raises SlugCollisionError when the file
        already exists (explicit loser — never overwrites). Raises
        IdentityPersistenceError on other OS errors. Includes the
        path-traversal guard (NC-BE-015).

        NOTE (ADR-0011): the write path (TargetRepoWriter.write_article) is
        out of scope for this plan, so production wiring of this primitive
        into the writer is deferred; the DB lock already prevents
        retry-vs-retry overwrites end-to-end (concurrency test proves it).
        """
        target = posts_dir / output_filename
        try:
            resolved_target = target.resolve()
            resolved_posts = posts_dir.resolve()
            resolved_target.relative_to(resolved_posts)
        except ValueError as err:
            raise IdentityPersistenceError(
                "", detail=f"path traversal refused for {output_filename!r}"
            ) from err
        try:
            posts_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(target), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError as err:
            raise SlugCollisionError("", str(output_filename)) from err
        except OSError as err:
            raise IdentityPersistenceError("", detail=str(err)) from err
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
        except OSError as err:
            raise IdentityPersistenceError("", detail=str(err)) from err
        return target

    # ------------------------------------------------------------------
    # Pure helpers
    # ------------------------------------------------------------------

    @staticmethod
    def extract_slug(content: str, fallback_id: str) -> str:
        """
        Extract slug from frontmatter 'slug:' or 'title:' field.

        Applies NFKD normalisation, ASCII encode, special-char sanitise, and dedash.
        This is a pure function — no I/O.
        """
        slug = None

        if "slug:" in content:
            match = re.search(r'slug:\s*"?([^"\n]+)"?', content)
            if match:
                slug = match.group(1).strip()

        if not slug and "title:" in content:
            title_match = re.search(r'title:\s*"?([^"\n]+)"?', content)
            if title_match:
                slug = title_match.group(1).strip()

        if not slug:
            slug = f"article-{fallback_id}"

        # NC-BE-015 S0 GUARD: strict sanitise
        slug = slugify(slug, fallback=f"article-{fallback_id}")

        return slug

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _get_db_slug(self, article_id: str) -> str | None:
        if not hasattr(self._db, "get_canonical_slug"):
            return None
        return self._db.get_canonical_slug(article_id) or None

    @staticmethod
    def _date_from_slug(slug: str) -> str | None:
        match = re.match(r"^(\d{4}-\d{2}-\d{2})-", slug)
        return match.group(1) if match else None

    @staticmethod
    def _datetime_to_date(value: datetime, *, to_utc: bool) -> date:
        if to_utc and value.tzinfo is not None:
            return value.astimezone(timezone.utc).date()
        return value.date()

    @staticmethod
    def _is_missing_date(value: Any) -> bool:
        return (
            value is None
            or value == ""
            or (isinstance(value, str) and not value.strip())
        )

    @staticmethod
    def _parse_date_like(value: Any, *, to_utc: bool = False) -> date | None:
        """Parse a date from any shape the payload can carry.

        Accepts ``datetime``/``date`` objects (naive or aware), ISO-8601
        strings (with or without time/tz), and the space-separated
        ``str(datetime)`` form produced by ``_normalize_article_payload``.
        When ``to_utc=True``, timezone-aware datetimes convert to UTC before
        extracting the calendar date. Returns ``None`` only when the value is
        ``None``/empty or unparseable.
        """
        if PublicationIdentityResolver._is_missing_date(value):
            return None
        if isinstance(value, datetime):
            return PublicationIdentityResolver._datetime_to_date(value, to_utc=to_utc)
        if isinstance(value, date):
            return value
        if not isinstance(value, str):
            value = str(value)

        text = value.strip()
        # ISO-8601 (T separator, optional tz) and str(datetime) space form.
        for candidate in (text.replace("T", " ", 1), text):
            normalized = candidate
            if normalized.endswith(("Z", "z")):
                normalized = normalized[:-1] + "+00:00"
            try:
                parsed = datetime.fromisoformat(normalized)
                return PublicationIdentityResolver._datetime_to_date(
                    parsed, to_utc=to_utc
                )
            except ValueError:
                continue
        return None

    @staticmethod
    def _derive_date(
        article: Dict[str, Any],
        *,
        publication_date: date | datetime | str | None = None,
    ) -> str:
        """Derive canonical date from explicit inputs (Priority 3).

        Deterministic per LAW-B5: when a workflow-materialized UTC
        ``publication_date`` is supplied (plan 267), it wins; otherwise fall
        back to source ``published_date``, then ``collected_date``, else
        quarantine with ``UndatedArticleError``. The runtime clock never enters
        canonical identity — retrying with the persisted date always yields the
        same canonical date.
        """
        if not PublicationIdentityResolver._is_missing_date(publication_date):
            parsed = PublicationIdentityResolver._parse_date_like(
                publication_date, to_utc=True
            )
            if parsed is not None:
                return parsed.strftime("%Y-%m-%d")
            raise UndatedArticleError(
                article.get("id", "unknown"),
                "publication_date",
                detail=f"unparseable value {publication_date!r}",
            )

        for field in ("published_date", "collected_date"):
            raw = article.get(field)
            if PublicationIdentityResolver._is_missing_date(raw):
                continue
            parsed = PublicationIdentityResolver._parse_date_like(raw)
            if parsed is not None:
                return parsed.strftime("%Y-%m-%d")
            raise UndatedArticleError(
                article.get("id", "unknown"),
                field,
                detail=f"unparseable value {raw!r}",
            )
        raise UndatedArticleError(
            article.get("id", "unknown"),
            "published_date/collected_date",
        )
