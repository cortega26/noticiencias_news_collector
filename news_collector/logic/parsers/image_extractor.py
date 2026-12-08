import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from news_collector.editorial.hero_alt import is_boilerplate_alt
from news_collector.utils.logger import get_logger
from news_collector.utils.security import validate_url_safety

logger = get_logger().create_module_logger(__name__)

MAX_IMAGE_REDIRECTS = 5
MIN_IMAGE_BYTES = 5000
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _below_min_size(content_length: Optional[str]) -> bool:
    """True when a declared size is under 5 KB or unparsable (fail closed)."""
    if not content_length:
        return False
    try:
        return int(content_length) < MIN_IMAGE_BYTES
    except ValueError:
        return True


@dataclass
class ImageCandidate:
    url: str
    source: str  # 'feed', 'og:image', 'twitter:image', 'dom'
    score: float = 0.0
    width: Optional[int] = None
    height: Optional[int] = None
    alt: Optional[str] = None


_SITE_LOGO_RE = re.compile(r"(?<![a-z])logo(?![a-z]{3})")
_MAX_ALT_LENGTH = 300


def _clean_alt(value: Any) -> Optional[str]:
    """Normalize a source description; reject unusable alt text.

    Empty, sub-5-char, or boilerplate values are dropped so the Images-desk
    block still applies when the source has no real description.
    """
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if len(text) < 5 or is_boilerplate_alt(text):
        return None
    return text[:_MAX_ALT_LENGTH].rstrip()


def _meta_content(soup: BeautifulSoup, attrs: Dict[str, Any]) -> Optional[str]:
    tag = soup.find("meta", attrs=attrs)
    if not tag:
        return None
    content = tag.get("content")
    return str(content) if content else None


def _dom_alt(img: Any) -> Optional[str]:
    """Alt from the `img` attribute, else the nearest figure caption."""
    alt = _clean_alt(img.get("alt"))
    if alt:
        return alt
    figure = img.find_parent("figure")
    if figure is None:
        return None
    caption = figure.find("figcaption")
    if caption is None:
        return None
    return _clean_alt(caption.get_text(" ", strip=True))


def is_site_logo_url(url: str) -> bool:
    """True for brand-logo filenames (avoids substrings like "analogous")."""
    return bool(_SITE_LOGO_RE.search(url.lower().split("?")[0].rsplit("/", 1)[-1]))


class ImageExtractor:
    """
    Robust image extractor for news articles.
    Implements a multi-layer strategy: Metadata -> DOM -> Heuristics.
    """

    # known tracking pixels or icons to ignore
    BLACKLIST_PATTERNS = [
        r"logo",
        r"icon",
        r"avatar",
        r"width=\d{1,2}&",  # very small explicitly
        r"tracker",
        r"pixel",
        r"ads",
        r"banner",
        r"social",
        r"share",
        r"button",
        r"spacer",
        r"placeholder",
    ]

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        url_guard: Callable[[str], None] = validate_url_safety,
    ):
        self.session = session or requests.Session()
        # Plan 249: image URLs come from feeds and article HTML, so every URL
        # and every redirect hop is checked against private/loopback targets
        # before a request is made. Injectable so tests need no real DNS.
        self._url_guard = url_guard

    def extract_candidates(self, html: str, base_url: str) -> List[ImageCandidate]:
        """
        Extracts valid image candidates from HTML content.
        Returns a sorted list of candidates (best first).
        """
        if not html:
            return []

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[ImageCandidate] = []
        seen_urls: Set[str] = set()

        # 1. Metadata Extraction (High Confidence)
        self._extract_metadata(soup, base_url, candidates, seen_urls)

        # 2. DOM Heuristics
        self._extract_from_dom(soup, base_url, candidates, seen_urls)

        # 3. Score and Sort
        self._score_candidates(candidates)
        candidates.sort(key=lambda x: x.score, reverse=True)

        return candidates

    def _extract_metadata(
        self,
        soup: BeautifulSoup,
        base_url: str,
        candidates: List[ImageCandidate],
        seen: Set[str],
    ):
        """Extracts images from OpenGraph and Twitter meta tags."""
        meta_tags: List[Dict[str, Any]] = [
            {"property": "og:image"},
            {"property": "og:image:secure_url"},
            {"name": "twitter:image"},
            {"name": "twitter:image:src"},
            {"itemprop": "image"},
        ]
        og_alt = _clean_alt(_meta_content(soup, {"property": "og:image:alt"}))
        twitter_alt = _clean_alt(_meta_content(soup, {"name": "twitter:image:alt"}))

        for tag_query in meta_tags:
            tag = soup.find("meta", attrs=tag_query)
            if tag:
                content = tag.get("content")
                if content:
                    url = self._normalize_url(str(content), base_url)
                    # Sites often fall back to a generic brand logo in og:image.
                    if url and self._is_site_logo(url):
                        continue
                    if url and url not in seen:
                        key = str(list(tag_query.values())[0])
                        if key.startswith("og:"):
                            alt = og_alt
                        elif key.startswith("twitter:"):
                            alt = twitter_alt
                        else:
                            alt = None
                        candidates.append(
                            ImageCandidate(
                                url=url,
                                source=f"meta:{key}",
                                score=10.0,
                                alt=alt,
                            )
                        )
                        seen.add(url)

    def _extract_from_dom(  # noqa: C901
        self,
        soup: BeautifulSoup,
        base_url: str,
        candidates: List[ImageCandidate],
        seen: Set[str],
    ):
        """Extracts images from the main article body."""
        # Focus on the article content to avoid sidebars/footers
        article_body = (
            soup.find("article")
            or soup.find("main")
            or soup.find("div", class_=re.compile(r"content|article|entry|post"))
            or soup
        )

        images = article_body.find_all("img")
        for img in images:
            # Handle lazy loading
            src = (
                img.get("data-src")
                or img.get("data-original")
                or img.get("data-lazy-src")
                or img.get("src")
            )

            if src:
                url = self._normalize_url(str(src), base_url)
                if url and url not in seen:
                    # Filter out likely icons/logos based on filename
                    if self._is_blacklisted(url):
                        continue

                    # basic heuristic scoring based on attributes
                    score = 1.0
                    w_attr = img.get("width")
                    h_attr = img.get("height")
                    width = self._parse_dimension(
                        str(w_attr) if w_attr is not None else None
                    )
                    height = self._parse_dimension(
                        str(h_attr) if h_attr is not None else None
                    )

                    if width and width < 150:
                        continue  # too small
                    if height and height < 150:
                        continue

                    if width and width > 600:
                        score += 2.0

                    # Penalize if likely logo based on class/id
                    c_attr = img.get("class")
                    if isinstance(c_attr, list):
                        classes = " ".join(str(c) for c in c_attr)
                    else:
                        classes = str(c_attr) if c_attr else ""
                    i_attr = img.get("id")
                    if isinstance(i_attr, list):
                        ids = " ".join(str(i) for i in i_attr)
                    else:
                        ids = str(i_attr) if i_attr else ""
                    if "logo" in classes.lower() or "logo" in ids.lower():
                        continue

                    candidates.append(
                        ImageCandidate(
                            url=url,
                            source="dom",
                            score=score,
                            width=width,
                            height=height,
                            alt=_dom_alt(img),
                        )
                    )
                    seen.add(url)

    def _probe(self, url: str) -> requests.Response:
        """HEAD the image (GET on 405), following redirects by hand.

        ``allow_redirects=True`` would let a public URL bounce to a private
        address, so each hop is validated by the URL guard before it is
        requested. Raises ``ValueError`` for an unsafe hop or too many hops.
        """
        current = url
        for _ in range(MAX_IMAGE_REDIRECTS + 1):
            self._url_guard(current)
            resp = self.session.head(current, timeout=5, allow_redirects=False)
            if resp.status_code == 405:  # Method Not Allowed
                resp = self.session.get(
                    current, stream=True, timeout=5, allow_redirects=False
                )
                resp.close()
            location = resp.headers.get("Location")
            if resp.status_code not in _REDIRECT_STATUSES or not location:
                return resp
            current = urljoin(current, location)
        raise ValueError(f"Too many redirects (>{MAX_IMAGE_REDIRECTS})")

    def validate_image(self, candidate: ImageCandidate) -> bool:
        """
        Validates an image candidate by checking headers (and potentially size).
        """
        try:
            resp = self._probe(candidate.url)
        except ValueError as e:
            # SSRF guard or redirect limit: a feed pointing at an internal
            # address is worth seeing, not a debug-level detail.
            logger.warning(f"Image URL rejected for {candidate.url}: {e}")
            return False
        except Exception as e:
            logger.debug(f"Image validation error for {candidate.url}: {e}")
            return False

        if resp.status_code != 200:
            logger.debug(
                f"Image validation failed for {candidate.url}: Status {resp.status_code}"
            )
            return False

        content_type = resp.headers.get("Content-Type", "").lower()
        if not content_type.startswith("image/"):
            logger.debug(
                f"Image validation failed for {candidate.url}: Invalid Content-Type {content_type}"
            )
            return False

        content_length = resp.headers.get("Content-Length")
        if _below_min_size(content_length):
            logger.debug(
                f"Image validation failed for {candidate.url}: Too small ({content_length} bytes)"
            )
            return False

        return True

    def _normalize_url(self, url: str, base_url: str) -> Optional[str]:
        try:
            full_url = urljoin(base_url, url.strip())
            parsed = urlparse(full_url)
            if not parsed.scheme or not parsed.netloc:
                return None
            if parsed.scheme not in ("http", "https"):
                return None
            return full_url
        except Exception:
            return None

    def _is_site_logo(self, url: str) -> bool:
        return is_site_logo_url(url)

    def _is_blacklisted(self, url: str) -> bool:
        url_lower = url.lower()
        return any(re.search(pattern, url_lower) for pattern in self.BLACKLIST_PATTERNS)

    def _parse_dimension(self, value: Optional[str]) -> Optional[int]:
        if not value:
            return None
        try:
            # handle "100px" or just "100"
            return int(float(re.sub(r"[^\d.]", "", value)))
        except ValueError:
            return None

    def _score_candidates(self, candidates: List[ImageCandidate]):
        # normalize scores if needed
        pass
