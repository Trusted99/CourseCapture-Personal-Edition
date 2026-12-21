
from copy import deepcopy
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app.extractor.lesson_schema import build_lesson

MAX_PAGE_SIZE = 10 * 1024 * 1024

CONTENT_ROOT_SELECTORS = (
    "article",
    "main",
    '[role="main"]',
    '[itemprop="articleBody"]',
    '[data-testid*="lesson-content" i]',
    '[data-testid*="course-content" i]',
    '[class*="lesson-content" i]',
    '[id*="lesson-content" i]',
    '[class*="course-content" i]',
    '[id*="course-content" i]',
    '[class*="learning-content" i]',
    '[id*="learning-content" i]',
    '[class*="lecture-content" i]',
    '[id*="lecture-content" i]',
)

CONTENT_BLOCK_SELECTORS = (
    "h1, h2, h3, h4, h5, h6, p, li, blockquote, pre, table, img"
)

EXCLUDED_TAGS = {
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "aside",
    "form",
    "button",
    "iframe",
}

EXCLUDED_ROLES = {
    "navigation",
    "banner",
    "contentinfo",
    "complementary",
}

NOISE_MARKER_PATTERN = re.compile(
    r"advert|cookie|consent|recommend|related|sidebar|promo|"
    r"onetrust|sponsored|(?:^|[-_])ads?(?:[-_]|$)",
    re.IGNORECASE,
)
IMAGE_DECORATIVE_MARKER_PATTERN = re.compile(
    r"\b(?:logo|branding?|favicon|tracking|pixel|spacer|sprite)\b",
    re.IGNORECASE,
)
IMAGE_GENERIC_ALT_PATTERN = re.compile(
    r"\s*(?:(?:site|company|brand|course|organization|university|application)\s+)?"
    r"(?:logo|icon|avatar|tracking pixel|spacer)\s*",
    re.IGNORECASE,
)
CODE_LANGUAGE_CLASS_PATTERN = re.compile(
    r"^(?:language|lang|highlight-source)-([a-z0-9_+#.-]+)$",
    re.IGNORECASE,
)
CODE_LANGUAGE_VALUE_PATTERN = re.compile(
    r"^[a-z0-9_+#.-]+$",
    re.IGNORECASE,
)


def validate_url(url):
    """Validate a public HTTP or HTTPS webpage URL."""
    try:
        parsed = urlparse(url.strip())

        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.netloc)
            and not any(char.isspace() for char in url)
        )
    except ValueError:
        return False


def clean_text(text):
    """Normalize extracted text."""
    return re.sub(r"\s+", " ", text).strip()


def _has_noise_marker(element):
    values = [
        element.get("id", ""),
        element.get("aria-label", ""),
        element.get("title", ""),
        element.get("data-testid", ""),
    ]
    values.extend(element.get("class", []))

    return any(
        NOISE_MARKER_PATTERN.search(str(value))
        for value in values
    )


def _is_noise_element(element, include_header):
    if element.name in EXCLUDED_TAGS:
        return True

    if include_header and element.name == "header":
        return True

    if (element.get("role") or "").lower() in EXCLUDED_ROLES:
        return True

    return _has_noise_marker(element)


def _is_inside_noise(element, boundary, include_header):
    current = element

    while current is not None:
        if _is_noise_element(current, include_header):
            return True

        if current is boundary:
            break

        current = current.parent

    return False


def _select_content_root(soup):
    fallback_root = soup.body or soup

    for selector in CONTENT_ROOT_SELECTORS:
        for candidate in soup.select(selector):
            if not _is_inside_noise(candidate, soup, include_header=True):
                return candidate, False

    return fallback_root, True


def _has_overlapping_parent(element, root):
    current = element.parent

    while current is not None:
        if current.name in ("table", "pre"):
            return True

        if (
            current.name == "li"
            and element.name not in ("li", "table", "pre", "blockquote", "img")
        ):
            return True

        if (
            current.name == "blockquote"
            and element.name not in ("blockquote", "table", "pre", "li", "img")
        ):
            return True

        if current is root:
            break

        current = current.parent

    return False


def _text_without_nested_blocks(element):
    clone = deepcopy(element)

    for nested in clone.find_all(
        ["ul", "ol", "pre", "table", "blockquote"]
    ):
        nested.decompose()

    return clean_text(clone.get_text(" ", strip=True))


def _code_language(element):
    code_element = element.find("code")
    candidates = [candidate for candidate in (code_element, element) if candidate]
    attributes = (
        "data-code-language",
        "data-language",
        "data-lang",
        "language",
        "lang",
    )

    for candidate in candidates:
        for attribute in attributes:
            value = candidate.get(attribute)
            if isinstance(value, str):
                value = value.strip()
                match = CODE_LANGUAGE_CLASS_PATTERN.fullmatch(value)
                if match:
                    return match.group(1).lower()
                if CODE_LANGUAGE_VALUE_PATTERN.fullmatch(value):
                    return value.lower()

        for class_name in candidate.get("class", []):
            match = CODE_LANGUAGE_CLASS_PATTERN.fullmatch(class_name)
            if match:
                return match.group(1).lower()

    return None


def _code_text(element):
    clone = deepcopy(element)
    for line_break in clone.find_all("br"):
        line_break.replace_with("\n")
    return clone.get_text()


def _table_caption(element):
    caption = element.find("caption", recursive=False)
    if caption:
        return clean_text(caption.get_text(" ", strip=True))

    figure = element.find_parent("figure")
    caption = figure.find("figcaption") if figure else None
    return (
        clean_text(caption.get_text(" ", strip=True))
        if caption
        else ""
    )


def _image_dimension(value):
    if not value:
        return None

    match = re.match(r"\s*(\d+)", str(value))
    return int(match.group(1)) if match else None


def _is_relevant_image(element, alt_text, caption, figure, source_url):
    metadata = [
        source_url or "",
        element.get("id", ""),
        element.get("title", ""),
        *element.get("class", []),
    ]

    if any(
        IMAGE_DECORATIVE_MARKER_PATTERN.search(str(value))
        for value in metadata
    ):
        return False

    if (
        alt_text
        and IMAGE_GENERIC_ALT_PATTERN.fullmatch(alt_text)
        and not caption
    ):
        return False

    width = _image_dimension(element.get("width"))
    height = _image_dimension(element.get("height"))
    if width == 1 or height == 1:
        return False

    if (
        width is not None
        and height is not None
        and width <= 24
        and height <= 24
        and not alt_text
        and not caption
    ):
        return False

    if (
        element.get("role") == "presentation"
        or element.get("aria-hidden") == "true"
    ) and not caption:
        return False

    return bool(alt_text or caption or figure)


def fetch_webpage(url):
    """Retrieve publicly accessible webpage HTML."""

    if not validate_url(url):
        raise ValueError("Please provide a valid HTTP or HTTPS URL.")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120 Safari/537.36"
        )
    }

    with requests.get(
        url,
        headers=headers,
        timeout=30,
        stream=True
    ) as response:

        response.raise_for_status()

        content_type = response.headers.get(
            "Content-Type", ""
        ).lower()

        if "text/html" not in content_type:
            raise ValueError(
                "The URL does not return an HTML webpage."
            )

        content_length = response.headers.get("Content-Length")

        if content_length and int(content_length) > MAX_PAGE_SIZE:
            raise ValueError("The webpage is too large to process.")

        chunks = []
        total_size = 0

        for chunk in response.iter_content(8192):
            total_size += len(chunk)

            if total_size > MAX_PAGE_SIZE:
                raise ValueError("The webpage exceeds the size limit.")

            chunks.append(chunk)

        html = b"".join(chunks)

        return html, response.url


def extract_from_url(url):
    """Extract structured content from a public webpage."""

    html, final_url = fetch_webpage(url)

    soup = BeautifulSoup(html, "html.parser")
    root, body_fallback = _select_content_root(soup)

    blocks = []

    for element in root.select(CONTENT_BLOCK_SELECTORS):

        if _is_inside_noise(
            element,
            root,
            include_header=body_fallback
        ):
            continue

        if _has_overlapping_parent(element, root):
            continue

        tag = element.name

        block = {
            "type": tag,
            "text": "",
            "data": None
        }

        if tag == "img":
            figure = element.find_parent("figure")
            alt_text = clean_text(
                element.get("alt") or element.get("aria-label") or ""
            )
            caption_element = (
                figure.find("figcaption") if figure else None
            )
            caption = (
                clean_text(caption_element.get_text(" ", strip=True))
                if caption_element
                else ""
            )

            relative_source = (
                element.get("data-src")
                or element.get("data-original")
                or element.get("src")
            )
            image_source = (
                urljoin(final_url, relative_source)
                if relative_source
                else None
            )

            if not _is_relevant_image(
                element,
                alt_text,
                caption,
                figure,
                image_source,
            ):
                continue

            dimensions = {
                "width": _image_dimension(element.get("width")),
                "height": _image_dimension(element.get("height")),
            }
            block.update(
                {
                    "type": "image",
                    "text": caption or alt_text,
                    "data": {"src": image_source},
                    "source_url": image_source,
                    "alt_text": alt_text,
                    "alt": alt_text,
                    "caption": caption or None,
                    "local_path": None,
                    "dimensions": dimensions,
                }
            )

        elif tag == "table":
            rows = []
            header_cells = []
            caption = _table_caption(element)

            for row in element.find_all("tr"):
                if row.find_parent("table") is not element:
                    continue

                cells = row.find_all(["th", "td"], recursive=False)
                is_header_row = row.find_parent("thead") is not None
                row_data = [
                    clean_text(cell.get_text(" ", strip=True))
                    for cell in cells
                ]

                rows.append(row_data)
                header_cells.append(
                    [
                        (
                            is_header_row
                            or cell.name == "th"
                            or bool(cell.get("scope"))
                        )
                        for cell in cells
                    ]
                )

            if not rows and not caption:
                continue

            block.update(
                {
                    "data": rows,
                    "header_cells": header_cells,
                    "caption": caption or None,
                    "text": "\n".join(
                        " | ".join(row) for row in rows
                    ),
                }
            )

        else:
            if tag in ("li", "blockquote"):
                block["text"] = _text_without_nested_blocks(element)
            elif tag == "pre":
                block["text"] = _code_text(element)
                language = _code_language(element)
                if language:
                    block["language"] = language
            else:
                block["text"] = clean_text(
                    element.get_text(" ", strip=True)
                )

            if tag == "li":
                block["type"] = "list_item"

        if not block["text"].strip() and tag != "img":
            continue

        blocks.append(block)

    lesson = build_lesson(
        title=(
            soup.title.get_text(strip=True)
            if soup.title
            else "Untitled Lesson"
        ),
        url=final_url,
        blocks=blocks,
        source_type="direct_url",
    )

    if not lesson["blocks"]:
        raise ValueError(
            "No readable lesson content was found on this webpage."
        )

    return lesson
