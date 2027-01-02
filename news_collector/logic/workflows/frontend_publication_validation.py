"""Backend-driven validation of generated publication artifacts against the frontend."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess  # nosec B404 - deliberate: runs frontend validation commands (no user input in argv)
import tempfile
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence, cast

from news_collector.contracts import MANIFEST_FILENAME
from news_collector.contracts.frontend_schema import AstroPost
from news_collector.contracts.publication_validation import (
    FrontendCheckResult,
    PublicationFailureClass,
    PublicationValidationSummary,
)
from news_collector.editorial.classifier import EditorialClassifier
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger("FrontendPublicationValidation")

FIXTURE_ARTICLE_ID = "smoke-test-ci-fixture"
FIXTURE_POST_FILENAME = "_smoke-test.md"
FIXTURE_IMAGE_FILENAME = "_smoke-test.png"
# The frontend only accepts first-party hero images (JSON-LD must point at
# https://noticiencias.com/_astro/...), so the fixture stages a real local asset
# exactly like a published post does instead of linking a remote placeholder.
_FIXTURE_REMOTE_IMAGE_LINE = "image: https://example.com/placeholder.jpg"
_FIXTURE_LOCAL_IMAGE_LINE = f"image: ~/assets/images/{FIXTURE_IMAGE_FILENAME}"

# (command, cwd, timeout_seconds) -> completed process; raises
# subprocess.TimeoutExpired when the command outlives the timeout.
CommandRunner = Callable[[Sequence[str], Path, float], subprocess.CompletedProcess[str]]

# --- Production-path fixture generation ------------------------------------
#
# The smoke fixture is produced through the exact same code path a real
# article takes (EditorAgent.process_article), instead of hand-building an
# AstroPost and serializing it. This means the fixture exercises the real
# schema v2 fail-closed gate (GeneratedArticleValidationError /
# "editorial_v2_incomplete") and the real YAML frontmatter assembly, so a
# regression there is caught by this CI fixture instead of only by unit
# tests that call process_article() directly.
#
# The LLM provider is stubbed deterministically (no network calls) following
# the same pattern used by tests/unit/editorial/test_enrichment_fields.py's
# setUp: headline/critic stages are overridden to return fixed values, and
# Stage 6 (editorial enrichment) is exercised for real via a stubbed
# _send_prompt so its own validation/backfill logic runs unmodified.

_FIXTURE_RAW_CONTENT = (
    "Este es el contenido de origen sintético utilizado por el smoke test de "
    "publicación de Noticiencias. Describe, a modo de ejemplo, un hallazgo "
    "científico ficticio sobre el comportamiento de un sistema de prueba bajo "
    "condiciones controladas, con suficiente longitud como para superar el "
    "umbral mínimo de contenido configurado en el backend. El propósito de "
    "este texto no es informar sobre un descubrimiento real, sino ejercitar "
    "el mismo camino de código de producción — traducción, adaptación "
    "editorial, generación de titulares y enriquecimiento editorial — que "
    "procesa cualquier artículo real antes de publicarse en el sitio."
)

_FIXTURE_ARTICLE_BODY = (
    "Este artículo es un fixture generado automáticamente por el smoke test "
    "de publicación del backend de Noticiencias. Su único propósito es "
    "ejercitar, de punta a punta, el mismo camino de ensamblado que produce "
    "un artículo real: traducción científica, adaptación editorial, "
    "generación de titulares con su crítico, y enriquecimiento editorial de "
    "esquema v2 con todos sus campos obligatorios.\n\n"
    "## Cómo funciona la verificación de extremo a extremo\n\n"
    "El contenido no describe ningún hallazgo real; es deliberadamente "
    "sintético y se genera de forma determinista, sin llamadas a un proveedor "
    "de lenguaje real, para que la validación de publicación sea reproducible "
    "en cada ejecución de la integración continua. Durante la prueba, el "
    "pipeline ejecuta las etapas reales de limpieza de texto, validación de "
    "estructura de encabezados, construcción del frontmatter estructurado "
    "y verificación de los campos obligatorios del contrato compartido entre "
    "el colector y el repositorio del sitio estático en Astro.\n\n"
    "Para asegurar que la validación sea fiel al entorno de producción, este "
    "documento sintético mantiene una extensión narrativa representativa y "
    "secciones completas con párrafos desarrollados, evitando que los "
    "controles de calidad de contenido del sitio rechacen el fixture por "
    "brevedad excesiva o por secciones incompletas. De este modo, cualquier "
    "fallo detectado durante el smoke test corresponde a una ruptura genuina "
    "del esquema de publicación, de los enlaces de imagen o de las reglas de "
    "compilación del sitio.\n\n"
    "## Alcance y limpieza posterior al ensayo\n\n"
    "Una vez completadas las comprobaciones de metadatos, taxonomía, "
    "calidad de contenido y compilación estática, el flujo de validación "
    "restaura el árbol de trabajo del repositorio del sitio y elimina tanto "
    "este archivo temporal como su imagen asociada. El ensayo nunca abre "
    "solicitudes de cambio ni modifica contenido público real. Si este "
    "archivo llega a aparecer publicado en el sitio, significa que el paso "
    "de limpieza posterior a la validación falló y debe revisarse antes de "
    "continuar con nuevos despliegues.\n\n"
    "Al mantener esta comprobación automatizada en cada cambio del colector, "
    "el equipo editorial y de ingeniería puede verificar que los encabezados, "
    "las rutas canónicas, las atribuciones de fuentes y las reglas de longitud "
    "siguen alineados antes de que cualquier noticia real llegue a producción, "
    "reduciendo regresiones silenciosas entre ambos repositorios."
)

_FIXTURE_HEADLINES = {
    "direct": "Publication Smoke Test Article",
    "question": "¿Sigue funcionando el contrato de publicación v2?",
    "benefit": "Verifica de punta a punta el contrato de publicación.",
    "excerpt": (
        "Artículo sintético generado por el smoke test de publicación para "
        "verificar el contrato de esquema v2 de extremo a extremo."
    ),
    # Explicit, specific tags — without these, process_article falls back to
    # the raw category ("ciencia"), which is on the frontend's stop-tags
    # denylist (scripts/check-tags.js). A stop-tag only produces a lint
    # warning (not a build failure), but a real article's tags always come
    # from the headline stage, never the category fallback, so specific
    # tags here keep the fixture faithful to production shape.
    "tags": ["prueba de publicación", "fixture de integración continua"],
}

# Schema-valid EnrichmentSchema payload (news_collector/components/editorial/
# ai_editor.py:EnrichmentSchema). Individual keys are dropped by
# _enrichment_response_json() to build the missing-field regression variants
# exercised by tests/unit/logic/workflows/test_frontend_publication_validation_fixture.py.
_FIXTURE_ENRICHMENT_PAYLOAD: dict = {
    "summary_points": [
        "Este es un fixture sintético generado por el smoke test de publicación.",
        "Ejercita el mismo camino de código que procesa un artículo real.",
    ],
    "glossary": [
        {
            "term": "Fixture",
            "definition": (
                "Artículo sintético generado deterministamente para validar "
                "el contrato de publicación en integración continua."
            ),
        },
    ],
    "fact_check": [
        {
            "label": "Este artículo es un fixture sintético de CI, no una noticia real.",
            "status": "confirmed",
        },
    ],
    "why_it_matters": [
        (
            "Permite verificar que el pipeline de publicación real produce "
            "contenido que pasa el contrato de esquema v2 antes de que un "
            "artículo real llegue a los mismos gates."
        ),
    ],
    "confidence": "Alta — contenido sintético generado deterministamente para CI.",
    "sources": [
        {
            "title": "Noticiencias CI Smoke Test",
            "url": "https://example.com/smoke-test-ci-fixture-source",
            "publisher": "Noticiencias CI Smoke Test",
            "date": "2026-01-01",
        }
    ],
}


def _fixture_raw_text(*, include_source_metadata: bool = True) -> dict:
    """Build the raw_text dict passed to EditorAgent.process_article().

    Shape matches what process_article expects from a real collected
    article (news_collector/components/editorial/ai_editor.py:1701-1724).

    ``include_source_metadata=False`` omits ``url``/``source_name`` so the
    Stage 6 sources backfill (ai_editor.py:1409-1421) cannot fire — used
    only by the "sources" missing-field regression test, which must prove
    the V2 gate itself rejects an empty sources list rather than relying on
    the backfill to silently paper over it.
    """
    raw_text: dict = {
        "title": "Publication Smoke Test Article",
        "summary": _FIXTURE_RAW_CONTENT,
        "content": _FIXTURE_RAW_CONTENT,
        "image_url": "https://example.com/placeholder.jpg",
        "image_alt": "Smoke test placeholder image",
        "category": "ciencia",
    }
    if include_source_metadata:
        raw_text["url"] = "https://example.com/smoke-test-ci-fixture-source"
        raw_text["source_name"] = "Noticiencias CI Smoke Test"
        raw_text["source_id"] = "smoke-test-ci-fixture-source"
        # The synthetic CI report describes its own test, not third-party news.
        raw_text["source_first_party"] = True
    return raw_text


def _enrichment_response_json(omit_field: str | None = None) -> str:
    """Serialize the fixture's Stage 6 LLM response, optionally omitting
    one field. Omitting (rather than emptying) a key lets Pydantic apply
    its unvalidated default for that one field (news_collector/components/
    editorial/ai_editor.py:EnrichmentSchema — Pydantic v2 does not validate
    defaults), so only that single field ends up empty in the result
    instead of poisoning the whole enrichment payload via a ValidationError
    (which is what an explicit invalid/empty value would do instead)."""
    payload = {
        key: value
        for key, value in _FIXTURE_ENRICHMENT_PAYLOAD.items()
        if key != omit_field
    }
    return json.dumps(payload, ensure_ascii=False)


class _NullCategoryClassifier(EditorialClassifier):
    """Deterministic no-op classifier for CI fixture generation. Always
    declines classification so category resolution falls back to the
    raw/metadata category (matches the stubbing pattern used by
    tests/unit/editorial/test_enrichment_fields.py's setUp)."""

    def __init__(self) -> None:
        # No LLM provider: the fixture never classifies, it always declines.
        pass

    def try_classify_article(
        self,
        title: str,
        summary: str,
        content: str = "",
        *,
        allowed_categories: Sequence[str] | None = None,
        allow_editorial: bool = True,
    ) -> str | None:
        return None


def _build_fixture_editor_agent(*, enrichment_omit_field: str | None = None):
    """Construct a deterministic EditorAgent for CI fixture generation.

    Stubs the LLM provider so every pipeline stage returns fixed,
    schema-valid output — no network calls are made, and the fixture is
    reproducible across runs. Stage 6 (editorial enrichment) is NOT stubbed
    directly: instead, `_send_prompt` is stubbed to return a JSON payload
    for the enrichment call specifically, so EditorAgent's own
    `_generate_enrichment_fields` (schema validation + sources backfill)
    runs for real. This is required for the sources-omission regression
    case to actually exercise the real gate (see _fixture_raw_text).

    Stage 7 (Phase 2c fact-check verification) follows the same pattern:
    only its network seam (`_send_fact_check_prompt`, which talks to the
    dedicated `fact_check_provider`) is stubbed, so `_verify_fact_check_claims`
    still runs for real — including the overwrite-all rule and the
    "disputed" gate — against a deterministic "confirmed" verdict, instead
    of making a real Ollama call from this CI fixture.
    """
    from news_collector.components.editorial.ai_editor import EditorAgent
    from news_collector.components.editorial.editorial_critic_gate import CriticVerdict

    agent = EditorAgent("http://fixture.invalid", "fixture-model")
    agent.category_resolver._classifier = _NullCategoryClassifier()
    agent._critic_pass = lambda *args, **kwargs: (True, None, True)  # type: ignore[method-assign]
    agent._critic_editorial_pass = lambda *args, **kwargs: CriticVerdict(  # type: ignore[method-assign]
        True
    )
    agent._generate_headlines = lambda *args, **kwargs: dict(  # type: ignore[method-assign]
        _FIXTURE_HEADLINES
    )

    enrichment_system_prompt = agent.prompts.get("enrichment", {}).get("system", "")
    enrichment_response = _enrichment_response_json(omit_field=enrichment_omit_field)

    def _stub_send_prompt(
        prompt: str, system: str | None = None, model: str | None = None
    ) -> str:
        if (
            enrichment_system_prompt
            and system
            and system.startswith(enrichment_system_prompt)
        ):
            return enrichment_response
        return _FIXTURE_ARTICLE_BODY

    def _stub_fact_check_prompt(prompt: str, system: str) -> dict[str, object]:
        if "## Borrador completo a auditar" in prompt:
            return {"overall_status": "clean", "material_findings": []}
        import re as _re

        match = _re.search(
            r"<<AFIRMACIONES_NO_CONFIABLES>>\n(.*?)\n<<FIN_AFIRMACIONES_NO_CONFIABLES>>",
            prompt,
            _re.DOTALL,
        )
        if match:
            claims = json.loads(match.group(1))
            return {
                "verdicts": [
                    {
                        "id": c["id"],
                        "status": "confirmed",
                        "reason": "Respaldado en el fixture determinista.",
                        "evidence_quote": "",
                    }
                    for c in claims
                ]
            }
        return {"status": "confirmed"}

    agent._send_prompt = _stub_send_prompt  # type: ignore[method-assign]
    agent._send_fact_check_prompt = _stub_fact_check_prompt  # type: ignore[method-assign]
    return agent


def render_fixture_markdown(
    *,
    enrichment_omit_field: str | None = None,
    include_source_metadata: bool = True,
) -> str:
    """Render the CI smoke-test fixture through the real production
    assembly path (EditorAgent.process_article), so it exercises exactly
    the same code — including the V2 fail-closed gate — as a real article.

    With no arguments this produces the complete, publishable fixture used
    by `_stage_fixture`/`run_frontend_publication_validation`. The keyword
    arguments exist only for the missing-field regression tests in
    tests/unit/logic/workflows/test_frontend_publication_validation_fixture.py,
    which call this with one enrichment field omitted to prove
    process_article raises GeneratedArticleValidationError
    (error_code="editorial_v2_incomplete") before any writer/Git side
    effect — production callers never pass them.
    """
    with tempfile.TemporaryDirectory(prefix="noticiencias-fixture-cache-") as cache_dir:
        agent = _build_fixture_editor_agent(enrichment_omit_field=enrichment_omit_field)
        agent.cache_dir = Path(cache_dir)
        raw_text = _fixture_raw_text(include_source_metadata=include_source_metadata)
        return cast(
            str,
            agent.process_article(
                raw_text,
                override_date="2026-01-01",
                explicit_article_id=FIXTURE_ARTICLE_ID,
            ),
        )


# Plan 246: every gate command has a ceiling, so a hung ``npm`` fails the
# validation instead of blocking the admin worker forever. Measured on the
# production host (publication_attempts/*.frontend_validation.json, Sep-Dec
# 2026): build usually takes 150-600 s and once took 3126 s and still
# succeeded; lint/validate/test steps stay under 70 s. The ceilings catch
# hangs, not slow-but-healthy runs.
CHECK_TIMEOUT_SECONDS: dict[str, int] = {
    "npm_ci": 3600,
    "build": 3600,
}
DEFAULT_CHECK_TIMEOUT_SECONDS = 600


def _check_timeout_seconds(check_name: str) -> int:
    return CHECK_TIMEOUT_SECONDS.get(check_name, DEFAULT_CHECK_TIMEOUT_SECONDS)


def _decode_timeout_stream(stream: str | bytes | None) -> str:
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


def _default_command_runner(
    command: Sequence[str], cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    # Vitest writes transformed modules to TMPDIR. Keep its scratch space
    # off shared tmpfs, whose inode quota can fail every suite at once.
    scratch = (
        tempfile.TemporaryDirectory(dir=cwd.resolve(), prefix=".audit-")
        if list(command) == ["npm", "run", "test:audit"]
        else nullcontext()
    )
    with scratch as directory:
        return subprocess.run(  # noqa: S603
            list(command),
            cwd=str(cwd),
            env={**os.environ, "TMPDIR": directory} if directory else None,
            text=True,
            capture_output=True,
            check=False,
            timeout=timeout,
        )


# --- Dependency fingerprint (plan 133) -------------------------------------
#
# Every publish runs this validation gate (lint/validate/build/dist/audit)
# against the target checkout. ``npm ci`` is the dominant fixed cost of the
# gate and is only needed when the checkout's dependency manifests changed,
# so a fingerprint of ``package.json`` + ``package-lock.json`` is compared
# against a marker written outside the checkout (next to the runtime
# artifacts): the writer commits with a broad ``git add -A``, so an in-tree
# marker could be committed to the frontend repository.
#
# Install decision (see `frontend_dependencies_need_install`): the tree is
# (re)installed when it has no ``node_modules``, or when the recorded
# fingerprint no longer matches the manifests. A tree with ``node_modules``
# but no marker (an operator-provisioned checkout, the e2e harness's fixture)
# is used as-is — the pre-plan behaviour — and the current fingerprint is
# recorded with ``provenance="assumed"`` so that any *later* manifest change
# still triggers an install.

DEPENDENCY_FINGERPRINT_FILES = ("package.json", "package-lock.json")
FRONTEND_DEPENDENCY_MARKER_DIRNAME = "frontend_deps"
DEPENDENCY_MARKER_PROVENANCE_INSTALLED = "installed"
DEPENDENCY_MARKER_PROVENANCE_ASSUMED = "assumed"


def _canonical_manifest_bytes(path: Path) -> bytes:
    """Formatting-insensitive bytes for one JSON manifest.

    The validation gate formats the whole checkout (`npx prettier --write`),
    so a byte-level comparison would read a re-indented or
    newline-normalised ``package.json`` as a dependency change and force an
    install the dependencies did not need. Canonical JSON (sorted keys, fixed
    separators) keeps the fingerprint sensitive to dependency changes only.
    Content that is not valid JSON is compared verbatim, so an unparsable
    manifest still changes the fingerprint.
    """
    if not path.exists():
        return b"<missing>"
    try:
        raw = path.read_bytes()
    except OSError:
        return b"<unreadable>"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return raw
    if not isinstance(payload, (dict, list)):
        return raw
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def frontend_dependency_fingerprint(frontend_root: Path) -> str | None:
    """Stable sha256 over the checkout's dependency manifests.

    Hashes the canonical content of ``package.json`` + ``package-lock.json``
    (see `_canonical_manifest_bytes`). Returns ``None`` when the checkout has
    no ``package.json`` (nothing to install; callers skip frontend validation
    entirely for those).
    """
    root = Path(frontend_root)
    if not (root / "package.json").exists():
        return None
    digest = hashlib.sha256()
    for name in DEPENDENCY_FINGERPRINT_FILES:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_canonical_manifest_bytes(root / name))
        digest.update(b"\0")
    return digest.hexdigest()


def frontend_dependency_marker_path(frontend_root: Path, marker_dir: Path) -> Path:
    """Marker path for one checkout, keyed by its resolved location."""
    key = hashlib.sha256(
        str(Path(frontend_root).resolve()).encode("utf-8")
    ).hexdigest()[:16]
    return Path(marker_dir) / f"npm_ci_{key}.json"


def read_frontend_dependency_marker(marker_path: Path) -> str | None:
    """Return the fingerprint recorded in the marker, or ``None`` when the
    marker is absent, unreadable, or malformed.

    Only ``lock_sha256`` is read: the marker's ``provenance`` /
    ``schema_version`` fields are diagnostic and never affect the
    install/skip comparison.
    """
    try:
        payload = json.loads(Path(marker_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    fingerprint = payload.get("lock_sha256")
    return fingerprint if isinstance(fingerprint, str) else None


def write_frontend_dependency_marker(
    marker_path: Path,
    fingerprint: str,
    *,
    provenance: str = DEPENDENCY_MARKER_PROVENANCE_INSTALLED,
) -> None:
    """Record that *fingerprint*'s dependencies are present in the checkout.

    ``provenance`` distinguishes a marker written after a real ``npm ci``
    (``"installed"``) from one written by observing a tree that already had
    ``node_modules`` (``"assumed"``).
    """
    marker = Path(marker_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "lock_sha256": fingerprint,
                "schema_version": 1,
                "provenance": provenance,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def frontend_dependencies_need_install(frontend_root: Path, marker_path: Path) -> bool:
    """True when ``npm ci`` must run for this checkout.

    Rules, in order:

    - no ``node_modules`` (a fresh clone) → install;
    - no ``package.json`` → install (callers skip validation entirely for
      checkouts without a frontend workspace);
    - no marker for this checkout → do not install (preserve the pre-plan
      behaviour for a tree whose dependencies have unrecorded provenance) and
      record the current fingerprint with ``provenance="assumed"`` so the next
      manifest change is detected;
    - marker fingerprint differs from the manifests → install;
    - marker fingerprint matches → skip the install.

    Why the assumption is safe: it grants nothing the previous
    ``node_modules.exists()`` rule did not already grant (using dependencies
    whose provenance was never checked), and it removes that rule's one real
    blind spot — it converts "some lock change happened at some point" into
    "any lock change *after this observation* is detected". A change that
    happened before the first observation is undetectable under either rule,
    i.e. it is unchanged behaviour, not a regression.
    """
    root = Path(frontend_root)
    if not (root / "node_modules").exists():
        return True
    fingerprint = frontend_dependency_fingerprint(root)
    if fingerprint is None:
        return True
    recorded = read_frontend_dependency_marker(marker_path)
    if recorded is None:
        logger.warning(
            {
                "event": "publication.frontend_dependencies.assumed",
                "target_dir": str(root),
                "marker_path": str(Path(marker_path)),
                "lock_sha256": fingerprint,
                "message": (
                    "No recorded dependency install for this checkout; assuming "
                    "the installed tree matches its manifests. A later manifest "
                    "change will trigger npm ci."
                ),
            }
        )
        write_frontend_dependency_marker(
            marker_path,
            fingerprint,
            provenance=DEPENDENCY_MARKER_PROVENANCE_ASSUMED,
        )
        return False
    return recorded != fingerprint


def _record_installed_dependencies(
    check_name: str, success: bool, root: Path, marker_path: Path | None
) -> None:
    """Record which manifests a successful ``npm ci`` satisfied (plan 133).

    No-op for any other check, for a failed install, and when the caller did
    not request a marker. Kept out of the validation loop so that loop's
    complexity is unchanged.
    """
    if not success or marker_path is None or check_name != "npm_ci":
        return
    fingerprint = frontend_dependency_fingerprint(root)
    if fingerprint is not None:
        write_frontend_dependency_marker(
            marker_path,
            fingerprint,
            provenance=DEPENDENCY_MARKER_PROVENANCE_INSTALLED,
        )


def _classify_failure(
    check_name: str,
    output: str,
) -> PublicationFailureClass:
    # Suite filenames mention taxonomy even on infrastructure failures.
    if check_name == "test_audit":
        return "frontend_audit_failure"
    lowered = output.lower()
    if (
        "duplicate permalink" in lowered
        or "permalink" in lowered
        and "duplicate" in lowered
    ):
        return "permalink_collision"
    # NB: never match bare "tags"/"categories": every lint run echoes
    # "npm run check:tags" and prints a "[check:tags] ... tag warnings"
    # banner, which used to make *any* lint failure look like a taxonomy one.
    if (
        "have tag errors" in lowered
        or "tag violations" in lowered
        or "tag contains disallowed" in lowered
        or "taxonomy" in lowered
    ):
        return "taxonomy_contract_violation"
    if (
        "refinery_manifest" in lowered
        or "published content sidecar check found" in lowered
        or "stale manifest entry" in lowered
        or "escapes posts directory" in lowered
        or "must map to a non-empty filename" in lowered
    ):
        return "sidecar_missing_or_malformed"
    if check_name == "build":
        return "frontend_build_failure"
    if check_name == "test_dist":
        return "frontend_dist_failure"
    return "schema_mismatch"


def _load_manifest(manifest_path: Path) -> tuple[dict[str, str], str | None]:
    if not manifest_path.exists():
        return {}, None
    original_text = manifest_path.read_text(encoding="utf-8")
    parsed = json.loads(original_text)
    if not isinstance(parsed, dict):
        raise ValueError("refinery manifest must be a JSON object")
    normalized = {
        str(key): str(value)
        for key, value in parsed.items()
        if isinstance(key, str) and isinstance(value, str)
    }
    return normalized, original_text


def _fixture_png_bytes() -> bytes:
    """A small valid 1200x630 PNG for the fixture's local hero image."""
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (1200, 630), (23, 46, 77)).save(buffer, format="PNG")
    return buffer.getvalue()


def _use_local_fixture_image(markdown: str) -> str:
    """Point the rendered fixture at the staged local image.

    Fails loudly when the rendered frontmatter no longer carries the remote
    placeholder line, instead of silently validating a different post.
    """
    if markdown.count(_FIXTURE_REMOTE_IMAGE_LINE) != 1:
        raise ValueError(
            "smoke fixture image line not found in the rendered frontmatter: "
            f"expected exactly one {_FIXTURE_REMOTE_IMAGE_LINE!r}"
        )
    return markdown.replace(_FIXTURE_REMOTE_IMAGE_LINE, _FIXTURE_LOCAL_IMAGE_LINE)


def _stage_fixture(frontend_root: Path) -> dict[str, str | None]:
    posts_dir = frontend_root / "src" / "content" / "posts"
    posts_dir.mkdir(parents=True, exist_ok=True)
    post_path = posts_dir / FIXTURE_POST_FILENAME
    manifest_path = posts_dir / MANIFEST_FILENAME

    manifest, original_manifest_text = _load_manifest(manifest_path)
    manifest[FIXTURE_ARTICLE_ID] = FIXTURE_POST_FILENAME

    images_dir = frontend_root / "src" / "assets" / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    image_path = images_dir / FIXTURE_IMAGE_FILENAME
    image_path.write_bytes(_fixture_png_bytes())

    post_path.write_text(
        _use_local_fixture_image(render_fixture_markdown()), encoding="utf-8"
    )
    manifest_path.write_text(
        f"{json.dumps(manifest, indent=2, sort_keys=True)}\n", encoding="utf-8"
    )

    return {
        "post_path": str(post_path),
        "manifest_path": str(manifest_path),
        "image_path": str(image_path),
        "original_manifest_text": original_manifest_text,
    }


def _cleanup_fixture(frontend_root: Path, staged: dict[str, str | None]) -> None:
    post_path = Path(staged["post_path"] or "")
    manifest_path = Path(staged["manifest_path"] or "")
    if post_path.exists():
        post_path.unlink()
    image_path = Path(staged.get("image_path") or "")
    if image_path.name == FIXTURE_IMAGE_FILENAME and image_path.exists():
        image_path.unlink()

    original_manifest_text = staged.get("original_manifest_text")
    if original_manifest_text is None:
        if manifest_path.exists():
            manifest_path.unlink()
        return

    manifest_path.write_text(original_manifest_text, encoding="utf-8")


def _record_check(
    name: str,
    command: Sequence[str],
    cwd: Path,
    runner: CommandRunner,
) -> FrontendCheckResult:
    started = time.perf_counter()
    timeout = _check_timeout_seconds(name)
    try:
        completed = runner(command, cwd, timeout)
    except subprocess.TimeoutExpired as exc:
        duration = time.perf_counter() - started
        logger.error(
            "Frontend check {} timed out after {}s: {}",
            name,
            timeout,
            " ".join(command),
        )
        return FrontendCheckResult(
            name=name,
            command=" ".join(command),
            success=False,
            returncode=-1,
            duration_seconds=duration,
            stdout=_decode_timeout_stream(exc.stdout),
            stderr=(
                f"timeout: {' '.join(command)} exceeded {timeout}s\n"
                + _decode_timeout_stream(exc.stderr)
            ),
            failure_class="frontend_check_timeout",
        )
    duration = time.perf_counter() - started
    output = f"{completed.stdout}\n{completed.stderr}".strip()
    success = int(completed.returncode) == 0
    return FrontendCheckResult(
        name=name,
        command=" ".join(command),
        success=success,
        returncode=int(completed.returncode),
        duration_seconds=duration,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
        failure_class=None if success else _classify_failure(name, output),
    )


def run_frontend_publication_validation(
    frontend_root: Path,
    *,
    summary_output_path: Path | None = None,
    command_runner: CommandRunner | None = None,
    stage_fixture: bool = True,
    post_path: Path | None = None,
    install_dependencies: bool = True,
    dependency_marker_path: Path | None = None,
) -> PublicationValidationSummary:
    """Run the frontend gate (lint/validate/build/dist/audit) on a checkout.

    The executed check list is unchanged. ``install_dependencies`` only adds
    or omits the leading ``npm ci``; when it runs and succeeds and
    *dependency_marker_path* is given, the manifests it installed are
    fingerprinted into that marker so a later call on the same checkout can
    skip the install (plan 133).
    """
    runner = command_runner or _default_command_runner
    root = Path(frontend_root).resolve()
    checks: list[FrontendCheckResult] = []
    manifest_path = root / "src" / "content" / "posts" / MANIFEST_FILENAME

    staged: dict[str, str | None]
    cleanup_fixture = False
    if stage_fixture:
        try:
            staged = _stage_fixture(root)
            cleanup_fixture = True
        except Exception as exc:
            summary = PublicationValidationSummary(
                generated_at=datetime.now(timezone.utc).isoformat(),
                frontend_root=str(root),
                post_path=str(
                    root / "src" / "content" / "posts" / FIXTURE_POST_FILENAME
                ),
                manifest_path=str(manifest_path),
                success=False,
                overall_failure_class="sidecar_missing_or_malformed",
                checks=[
                    FrontendCheckResult(
                        name="stage_fixture",
                        command="stage fixture",
                        success=False,
                        returncode=1,
                        stderr=str(exc),
                        failure_class="sidecar_missing_or_malformed",
                    )
                ],
                artifacts={"validation_mode": "fixture"},
            )
            if summary_output_path:
                summary_output_path.parent.mkdir(parents=True, exist_ok=True)
                summary_output_path.write_text(
                    json.dumps(summary.model_dump(mode="json"), indent=2),
                    encoding="utf-8",
                )
            return summary
    else:
        staged = {
            "post_path": str(post_path.resolve()) if post_path else "",
            "manifest_path": str(manifest_path),
            "original_manifest_text": None,
        }

    commands: list[tuple[str, list[str]]] = []
    if install_dependencies:
        # Use --legacy-peer-deps to tolerate transient peer dependency conflicts
        # in the front-end repo's package-lock.json. The smoke test validates the
        # generated post against real front-end gates, not the lockfile's purity.
        commands.append(("npm_ci", ["npm", "ci", "--legacy-peer-deps"]))
    # Regenerate shared sidecars in this checkout; article PRs do not commit them.
    commands.append(
        (
            "sync_hero_placeholders",
            ["npm", "run", "sync:hero-placeholders"],
        )
    )
    # This ensures new article images pass check:image-derivatives. The
    # command works without R2 credentials and only writes the local manifest.
    commands.append(
        (
            "publish_image_derivatives",
            ["npm", "run", "publish:image-derivatives"],
        )
    )
    # Format the post file with Prettier before lint.
    # The LLM-generated markdown may have minor formatting issues.
    post_path_str = staged.get("post_path") or ""
    if post_path_str:
        commands.append(
            (
                "format_post",
                ["npx", "prettier", "--write", post_path_str],
            )
        )
    commands.extend(
        [
            ("lint", ["npm", "run", "lint"]),
            ("validate_content", ["npm", "run", "validate:content"]),
            ("build", ["npm", "run", "build"]),
            ("test_dist", ["npm", "run", "test:dist"]),
            ("test_audit", ["npm", "run", "test:audit"]),
        ]
    )

    overall_failure: PublicationFailureClass | None = None
    try:
        for name, command in commands:
            result = _record_check(name, command, root, runner)
            checks.append(result)
            _record_installed_dependencies(
                name, result.success, root, dependency_marker_path
            )
            if not result.success:
                overall_failure = result.failure_class
                break
    finally:
        if cleanup_fixture:
            _cleanup_fixture(root, staged)

    summary = PublicationValidationSummary(
        generated_at=datetime.now(timezone.utc).isoformat(),
        frontend_root=str(root),
        post_path=staged["post_path"] or "",
        manifest_path=staged["manifest_path"] or "",
        success=overall_failure is None,
        overall_failure_class=overall_failure,
        checks=checks,
        artifacts={
            "validation_mode": "fixture" if stage_fixture else "current_state",
            "fixture_article_id": FIXTURE_ARTICLE_ID,
            "fixture_post_filename": FIXTURE_POST_FILENAME,
        },
    )

    if summary_output_path:
        summary_output_path.parent.mkdir(parents=True, exist_ok=True)
        summary_output_path.write_text(
            json.dumps(summary.model_dump(mode="json"), indent=2),
            encoding="utf-8",
        )

    return summary


def validate_post_frontmatter_fast(
    post_path: Path,
) -> tuple[bool, PublicationFailureClass | None, str | None]:
    """Fast, dependency-free frontmatter validation of a generated post.

    Parses the post's YAML frontmatter and validates it against the backend
    mirror of the frontend contract (AstroPost) — catching shape violations
    (e.g. ``sources[].date: null``, which the frontend Zod schema rejects)
    in milliseconds, without npm ci / prettier / build.

    Returns (ok, failure_class, error_message). failure_class is
    'taxonomy_contract_violation' for schema violations (the class the
    frontend validation would report), None when the post is valid.
    """
    try:
        text = post_path.read_text(encoding="utf-8")
    except OSError as exc:
        return False, "sidecar_missing_or_malformed", f"cannot read post: {exc}"

    if not text.startswith("---"):
        return (
            False,
            "taxonomy_contract_violation",
            "post does not start with YAML frontmatter",
        )

    parts = text.split("---", 2)
    if len(parts) < 3:
        return (
            False,
            "taxonomy_contract_violation",
            "frontmatter block not closed",
        )

    import yaml

    try:
        data = yaml.safe_load(parts[1])
    except yaml.YAMLError as exc:
        return False, "taxonomy_contract_violation", f"invalid YAML: {exc}"

    if not isinstance(data, dict):
        return False, "taxonomy_contract_violation", "frontmatter is not a mapping"

    # sources[].date must be a string or absent — never null (the frontend
    # Zod schema is z.string().optional(), which rejects explicit null).
    for idx, src in enumerate(data.get("sources") or []):
        if isinstance(src, dict) and src.get("date") is None and "date" in src:
            return (
                False,
                "taxonomy_contract_violation",
                f"sources[{idx}].date is null; omit the key instead (frontend "
                "schema rejects explicit null)",
            )

    try:
        AstroPost.model_validate(data)
    except Exception as exc:  # pydantic ValidationError
        return False, "taxonomy_contract_violation", f"schema violation: {exc}"

    return True, None, None
