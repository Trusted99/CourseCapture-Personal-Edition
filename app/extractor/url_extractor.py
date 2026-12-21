
import re
import hashlib
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

MAX_PAGE_SIZE = 10 * 1024 * 1024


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

    for element in soup.select(
        "script, style, noscript, nav, footer, header, "
        "aside, form, button, iframe"
    ):
        element.decompose()

    root = (
        soup.find("main")
        or soup.find("article")
        or soup.find(attrs={"role": "main"})
        or soup.body
        or soup
    )

    selectors = [
        "h1", "h2", "h3", "h4",
        "p", "li", "blockquote",
        "pre", "table"
    ]

    blocks = []
    seen = set()

    for element in root.select(",".join(selectors)):

        tag = element.name

        block = {
            "type": tag,
            "text": "",
            "data": None
        }

        if tag == "table":
            rows = []

            for row in element.find_all("tr"):
                cells = row.find_all(["th", "td"])
                row_data = [
                    clean_text(cell.get_text(" ", strip=True))
                    for cell in cells
                ]

                if row_data:
                    rows.append(row_data)

            if not rows:
                continue

            block["data"] = rows
            block["text"] = "\n".join(
                " | ".join(row) for row in rows
            )

        else:
            block["text"] = (
                element.get_text(
                    "\n" if tag == "pre" else " ",
                    strip=True
                )
            )

            if tag == "li":
                block["type"] = "list_item"

        if not block["text"].strip():
            continue

        key = block["type"] + ":" + block["text"]

        if key in seen:
            continue

        seen.add(key)
        blocks.append(block)

    if not blocks:
        raise ValueError(
            "No readable lesson content was found on this webpage."
        )

    normalized_text = "\n".join(
        block["text"] for block in blocks
    )

    content_hash = hashlib.sha256(
        normalized_text.encode("utf-8")
    ).hexdigest()

    return {
        "title": (
            soup.title.get_text(strip=True)
            if soup.title
            else "Untitled Lesson"
        ),
        "url": final_url,
        "extracted_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "content_hash": content_hash,
        "word_count": len(normalized_text.split()),
        "blocks": blocks
    }
