"""Plan 202: automatic hero images for publications waiting for one.

For each checkpoint parked in ``waiting_for_image``, the art director reads the
edited draft, Codex imagegen (the operator's ChatGPT login) draws the image and
reviews it against the article's accuracy notes, and the result is registered
through ``ImageBriefStore.stage_upload`` as ``ai_generated``. The existing
reconciler then resumes the publication. Attempts per article are capped and
persisted so a failing article cannot drain the plan's image quota.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import subprocess  # nosec B404 - fixed argv, no shell, operator-owned binary
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

import requests

from news_collector.contracts.image_brief import ImageGenerationMetadata
from news_collector.logic.workflows.image_art_director import (
    IMAGE_PROMPT_V2_VERSION,
    ArtDirection,
    direct_art,
    render_prompt,
)
from news_collector.utils.logger import get_logger

logger = get_logger().create_module_logger(__name__)

MIN_WIDTH = 1200
MIN_ASPECT, MAX_ASPECT = 1.6, 1.9
TOOL_NAME = "codex-imagegen"

CODEX_INSTRUCTIONS = """\
Usa tu herramienta de generación de imágenes (imagegen) para crear UNA imagen
apaisada 16:9 con el prompt completo del archivo prompt.txt, sin modificarlo.

Después revisa la imagen que generaste contra la lista de checklist.txt (una
condición por línea). Si alguna condición no se cumple, genera la imagen UNA
sola vez más, con el mismo prompt más una frase que corrija el problema, y
revisa de nuevo. No hagas más de dos generaciones en total.

Guarda la imagen final en este directorio como hero.png (cópiala desde donde
la herramienta la guarde) y escribe review.json con este formato exacto:
{"passed": true o false, "generations": 1 o 2, "issues": ["problemas que sigan presentes"]}
No hagas nada más.
"""


# Output that proves the generator itself is unusable, not the article: a broken
# Codex config, an exhausted ChatGPT quota or a logged-out CLI. These must not
# spend an article's attempts (plan 225: a truncated ~/.codex/rules line parked
# two articles for a week), and they pause the queue instead of hammering it.
ENVIRONMENT_ERROR_MARKERS = (
    "error loading rules",
    "error loading config",
    "usage limit",
    "purchase more credits",
    "you've hit",
    "you\u2019ve hit",
    "not logged in",
    "please log in",
    "401 unauthorized",
    "codex cli not found",
)
ENVIRONMENT_BACKOFF_SECONDS = 30 * 60
HEALTH_FILE = "_environment.json"


class ImageEnvironmentError(RuntimeError):
    """The image tool cannot work at all; no article is at fault."""


def is_environment_error(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in ENVIRONMENT_ERROR_MARKERS)


class ImageTool(Protocol):
    def generate(
        self, prompt: str, checklist: list[str], workdir: Path
    ) -> "GeneratedImage": ...


@dataclass(frozen=True)
class GeneratedImage:
    content: bytes
    filename: str
    passed_review: bool
    issues: list[str]


def checklist_for(direction: ArtDirection) -> list[str]:
    return [
        *direction.accuracy_notes,
        f"The main subject is clearly visible: {direction.focal_subject}",
        "The focal point that tells the story sits inside the central half of"
        " the width; backgrounds and textures may fill the frame.",
        "There is no text, letter, number, label, logo or watermark.",
        *(f"It does not show: {item}" for item in direction.avoid),
    ]


def validate_hero(content: bytes) -> tuple[int, int]:
    """Landscape, wide enough for the 1200 px social card; raise ValueError."""
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(content)) as image:
            width, height = image.size
    except (UnidentifiedImageError, OSError) as err:
        raise ValueError("Generated file is not a readable image") from err
    if width < MIN_WIDTH:
        raise ValueError(f"Generated image is {width}px wide; need {MIN_WIDTH}px")
    if not MIN_ASPECT <= width / height <= MAX_ASPECT:
        raise ValueError(f"Generated image ratio {width}x{height} is not ~16:9")
    return width, height


def _save_log(workdir: Path, stdout: Any, stderr: Any) -> None:
    def text(value: Any) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return value or ""

    (workdir / "codex.log").write_text(
        text(stdout) + "\n--- stderr ---\n" + text(stderr), encoding="utf-8"
    )


class CodexImageTool:
    """Runs ``codex exec`` in an isolated scratch directory."""

    tool_name = TOOL_NAME

    def __init__(self, codex_bin: str = "codex", timeout_seconds: int = 900):
        self.codex_bin = codex_bin
        self.timeout_seconds = timeout_seconds

    def generate(
        self, prompt: str, checklist: list[str], workdir: Path
    ) -> GeneratedImage:
        binary = shutil.which(self.codex_bin)
        if binary is None:
            raise ImageEnvironmentError(f"Codex CLI not found: {self.codex_bin!r}")
        (workdir / "prompt.txt").write_text(prompt, encoding="utf-8")
        (workdir / "checklist.txt").write_text("\n".join(checklist), encoding="utf-8")
        # Codex expects a repository; an empty one keeps it inside workdir.
        git = shutil.which("git")
        if git is not None:
            subprocess.run(  # noqa: S603  # nosec B603 - fixed argv
                [git, "init", "-q"], cwd=workdir, check=False, timeout=30
            )
        try:
            result = subprocess.run(  # noqa: S603  # nosec B603 - fixed argv
                [
                    binary,
                    "exec",
                    "--skip-git-repo-check",
                    "-s",
                    "workspace-write",
                    "-C",
                    str(workdir),
                    CODEX_INSTRUCTIONS,
                ],
                cwd=workdir,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as err:
            _save_log(workdir, err.stdout, err.stderr)
            raise RuntimeError(
                f"Codex timed out after {self.timeout_seconds}s (log: {workdir})"
            ) from err
        _save_log(workdir, result.stdout, result.stderr)
        hero = workdir / "hero.png"
        if result.returncode != 0 or not hero.is_file():
            tail = (result.stderr or result.stdout or "").strip()[-300:]
            message = f"Codex produced no image (exit {result.returncode}): {tail}"
            if is_environment_error(f"{result.stderr}\n{result.stdout}"):
                raise ImageEnvironmentError(message)
            raise RuntimeError(message)
        review: dict[str, Any] = {}
        try:
            review = json.loads((workdir / "review.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning(
                "Codex wrote no readable review.json; treating as unreviewed"
            )
        return GeneratedImage(
            content=hero.read_bytes(),
            filename="hero.png",
            passed_review=bool(review.get("passed")),
            issues=[str(i) for i in review.get("issues") or []],
        )


GEMINI_IMAGEN_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_GEMINI_IMAGE_MODEL = "gemini-3.1-flash-image"


_MIME_TO_FILENAME: dict[str, str] = {
    "image/png": "hero.png",
    "image/jpeg": "hero.jpg",
    "image/jpg": "hero.jpg",
    "image/webp": "hero.webp",
}


def _extract_imagen_predict_b64(data: dict[str, Any]) -> tuple[str, str]:
    predictions = data.get("predictions")
    if not isinstance(predictions, list) or not predictions:
        raise RuntimeError("Gemini Imagen returned no predictions")
    first = predictions[0] if isinstance(predictions[0], dict) else {}
    encoded = first.get("bytesBase64Encoded")
    if not isinstance(encoded, str) or not encoded.strip():
        raise RuntimeError("Gemini Imagen prediction missing bytesBase64Encoded")
    mime_type = str(first.get("mimeType") or "image/png").strip().lower()
    return encoded, mime_type


def _extract_generate_content_b64(data: dict[str, Any]) -> tuple[str, str]:
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise RuntimeError("Gemini image model returned no candidates")
    for candidate in candidates:
        parts = (
            (candidate.get("content") or {}).get("parts")
            if isinstance(candidate, dict)
            else None
        )
        for part in parts if isinstance(parts, list) else ():
            inline = (
                part.get("inlineData") or part.get("inline_data")
                if isinstance(part, dict)
                else None
            )
            encoded = inline.get("data") if isinstance(inline, dict) else None
            if isinstance(encoded, str) and encoded.strip():
                mime_type = (
                    str(
                        inline.get("mimeType") or inline.get("mime_type") or "image/png"
                    )
                    .strip()
                    .lower()
                )
                return encoded, mime_type
    raise RuntimeError("Gemini image model returned no inline image data")


def _extract_gemini_image_b64(data: Any, *, is_imagen_predict: bool) -> tuple[str, str]:
    """Extract (base64_payload, mime_type) from Imagen :predict or Gemini :generateContent."""
    if not isinstance(data, dict):
        raise RuntimeError("Gemini image API returned non-object JSON payload")
    if is_imagen_predict:
        return _extract_imagen_predict_b64(data)
    return _extract_generate_content_b64(data)


class GeminiImagenTool:
    """Unattended cloud hero-image generator backed by Gemini image REST APIs.

    Supports native Gemini image models (``gemini-*-image*`` via
    ``:generateContent``) as well as legacy ``imagen-*`` models (via
    ``:predict``), satisfying the ``ImageTool`` protocol without requiring a
    local ChatGPT/Codex CLI login.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_GEMINI_IMAGE_MODEL,
        timeout_seconds: int = 120,
    ):
        self.api_key = (
            api_key
            if api_key is not None
            else (
                os.environ.get("GEMINI_API_KEY")
                or os.environ.get("NOTICIENCIAS__GEMINI__API_KEY")
                or ""
            )
        ).strip()
        self.model = model.strip() or DEFAULT_GEMINI_IMAGE_MODEL
        self.timeout_seconds = max(10, int(timeout_seconds))
        self.tool_name = f"gemini-imagen:{self.model}"

    def _build_request(self, prompt: str) -> tuple[str, dict[str, Any], bool]:
        if self.model.startswith("imagen-"):
            return (
                f"{GEMINI_IMAGEN_API_BASE}/{self.model}:predict",
                {
                    "instances": [{"prompt": prompt}],
                    "parameters": {
                        "sampleCount": 1,
                        "aspectRatio": "16:9",
                        "outputOptions": {"mimeType": "image/png"},
                    },
                },
                True,
            )
        return (
            f"{GEMINI_IMAGEN_API_BASE}/{self.model}:generateContent",
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["IMAGE"],
                    "imageConfig": {"aspectRatio": "16:9"},
                },
            },
            False,
        )

    def generate(
        self, prompt: str, checklist: list[str], workdir: Path
    ) -> GeneratedImage:
        if not self.api_key:
            raise ImageEnvironmentError(
                "Gemini Imagen requires GEMINI_API_KEY (or gemini.api_key)"
            )
        (workdir / "prompt.txt").write_text(prompt, encoding="utf-8")
        (workdir / "checklist.txt").write_text("\n".join(checklist), encoding="utf-8")
        url, payload, is_imagen_predict = self._build_request(prompt)
        try:
            response = requests.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self.api_key,
                },
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as err:
            raise RuntimeError(
                f"Gemini Imagen timed out after {self.timeout_seconds}s"
            ) from err
        except requests.RequestException as err:
            raise RuntimeError(f"Gemini Imagen network error: {err}") from err

        if response.status_code in {401, 403, 429}:
            raise ImageEnvironmentError(
                f"Gemini Imagen unavailable (HTTP {response.status_code})"
            )
        if response.status_code >= 400:
            raise RuntimeError(
                f"Gemini Imagen request failed (HTTP {response.status_code}): "
                f"{response.text[:300]}"
            )

        encoded, mime_type = _extract_gemini_image_b64(
            response.json(), is_imagen_predict=is_imagen_predict
        )

        try:
            raw_bytes = base64.b64decode(encoded, validate=True)
        except Exception as err:
            raise RuntimeError("Gemini Imagen returned invalid base64 image") from err

        filename = _MIME_TO_FILENAME.get(mime_type, "hero.png")
        hero = workdir / filename
        hero.write_bytes(raw_bytes)
        return GeneratedImage(
            content=raw_bytes,
            filename=filename,
            passed_review=True,
            issues=[],
        )


def build_image_tool(cfg: Any, *, gemini_api_key: str | None = None) -> ImageTool:
    """Instantiate the configured image generation backend."""
    backend = str(getattr(cfg, "backend", "codex") or "codex").strip().lower()
    if backend == "gemini_imagen":
        return GeminiImagenTool(
            api_key=gemini_api_key,
            model=str(getattr(cfg, "imagen_model", DEFAULT_GEMINI_IMAGE_MODEL)),
            timeout_seconds=min(int(getattr(cfg, "timeout_seconds", 120)), 300),
        )
    return CodexImageTool(
        str(getattr(cfg, "codex_bin", "codex")),
        int(getattr(cfg, "timeout_seconds", 900)),
    )


class ImageAutoGenerator:
    """Scans parked publications and fills in their missing hero images."""

    def __init__(
        self,
        *,
        store: Any,
        checkpoints: Any,
        tool: ImageTool,
        provider_factory: Callable[[], Any],
        state_dir: Path,
        max_attempts: int = 2,
    ):
        self.store = store
        self.checkpoints = checkpoints
        self.tool = tool
        self.provider_factory = provider_factory
        self.state_dir = Path(state_dir)
        self.max_attempts = max_attempts
        self._paused_until = 0.0
        self._clock: Callable[[], float] = lambda: datetime.now(
            timezone.utc
        ).timestamp()

    # -- attempt ledger -----------------------------------------------------
    def _state_path(self, slug: str) -> Path:
        return self.state_dir / f"{self.store.brief_path(slug).stem}.json"

    def attempts(self, slug: str) -> int:
        try:
            data = json.loads(self._state_path(slug).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        return int(data.get("attempts", 0))

    def _record(self, slug: str, *, error: str | None) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "attempts": self.attempts(slug) + 1,
            "last_error": error,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._state_path(slug).write_text(json.dumps(payload), encoding="utf-8")

    # -- work ----------------------------------------------------------------
    def pending(self) -> list[Any]:
        """Waiting checkpoints whose brief is not ready and still has attempts."""
        found = []
        for run_id, _ in self.checkpoints.waiting():
            for cp in self.checkpoints.all(run_id).values():
                if cp.status != "waiting_for_image" or not cp.image_brief_slug:
                    continue
                if self.store.ready_for_article(cp.article_id, cp.image_brief_slug):
                    continue
                if self.attempts(cp.image_brief_slug) >= self.max_attempts:
                    continue
                found.append(cp)
        return found

    # -- environment health ------------------------------------------------
    def environment_health(self) -> dict[str, Any] | None:
        """Last generator-wide failure, or None when the tool last worked."""
        try:
            return dict(
                json.loads((self.state_dir / HEALTH_FILE).read_text(encoding="utf-8"))
            )
        except (OSError, ValueError):
            return None

    def _environment_failed(self, slug: str, err: Exception) -> None:
        previous = self.environment_health() or {}
        now = datetime.now(timezone.utc).isoformat()
        payload = {
            "error": str(err)[:500],
            "since": previous.get("since") or now,
            "last_seen": now,
            "failures": int(previous.get("failures", 0)) + 1,
            "article": slug,
        }
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / HEALTH_FILE).write_text(json.dumps(payload), encoding="utf-8")
        self._paused_until = self._clock() + ENVIRONMENT_BACKOFF_SECONDS
        logger.error(
            "Image autogen PAUSED {} min: the image tool is unusable ({}); "
            "no article attempt was spent. Fix the tool, then it resumes.",
            ENVIRONMENT_BACKOFF_SECONDS // 60,
            payload["error"],
        )

    def _environment_ok(self) -> None:
        path = self.state_dir / HEALTH_FILE
        if path.exists():
            path.unlink()
            logger.info("Image autogen tool recovered")

    def run_once(self) -> int:
        """Generate at most one image; return how many were registered."""
        if self._clock() < self._paused_until:
            return 0
        for cp in self.pending():
            slug = cp.image_brief_slug
            try:
                self.generate_for(cp)
            except ImageEnvironmentError as err:
                self._environment_failed(slug, err)
                return 0
            except Exception as err:  # noqa: BLE001 - one article never stops the queue
                logger.warning("Image autogen failed for {}: {}", slug, err)
                self._record(slug, error=str(err)[:500])
                continue
            self._record(slug, error=None)
            self._environment_ok()
            return 1
        return 0

    def generate_for(self, cp: Any) -> Any:
        brief = self.store.load_brief(cp.image_brief_slug)
        if brief is None or brief.article_id != str(cp.article_id):
            raise ValueError(f"No brief {cp.image_brief_slug!r} for this article")
        direction = direct_art(
            self.provider_factory(), dict(cp.draft.frontmatter), cp.draft.content
        )
        prompt = render_prompt(direction)
        # Codex works outside /tmp, in a folder kept only when it fails so the
        # log can be inspected (see the attempt ledger's last_error).
        work_root = self.state_dir / "work"
        work_root.mkdir(parents=True, exist_ok=True)
        workdir = Path(tempfile.mkdtemp(prefix=f"{brief.slug}-", dir=work_root))
        image = self.tool.generate(prompt, checklist_for(direction), workdir)
        shutil.rmtree(workdir, ignore_errors=True)
        width, height = validate_hero(image.content)
        if not image.passed_review:
            logger.warning(
                "Generated image for {} kept with review issues: {}",
                brief.slug,
                image.issues,
            )
        return self.store.stage_upload(
            brief=brief,
            filename=image.filename,
            content=image.content,
            draft_alt_text=direction.alt_text_es,
            topic=brief.topic,
            news_angle=brief.news_angle,
            scientific_domain=brief.scientific_domain,
            subject_scene=direction.focal_subject,
            image_origin="ai_generated",
            generation_metadata=ImageGenerationMetadata(
                prompt=prompt,
                tool=str(getattr(self.tool, "tool_name", TOOL_NAME)),
                sha256=hashlib.sha256(image.content).hexdigest(),
                width=width,
                height=height,
            ),
            generated_prompt=prompt,
            prompt_version=IMAGE_PROMPT_V2_VERSION,
        )


def start_autogen_thread(
    generator: ImageAutoGenerator, stop: threading.Event, interval_seconds: int
) -> threading.Thread:
    """Background loop owned by the serving process; ``stop`` ends it."""

    def loop() -> None:
        while not stop.is_set():
            try:
                generator.run_once()
            except Exception:  # noqa: BLE001 - keep the loop alive
                logger.exception("Image autogen scan failed")
            stop.wait(interval_seconds)

    thread = threading.Thread(target=loop, name="image-autogen", daemon=True)
    thread.start()
    return thread
