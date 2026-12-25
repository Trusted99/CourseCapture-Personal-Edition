import hashlib
import json
import re
from datetime import datetime, timezone


_BLOCK_TYPE_ALIASES = {
    "p": "paragraph",
    "paragraph": "paragraph",
    "li": "list_item",
    "list_item": "list_item",
    "blockquote": "blockquote",
    "pre": "code",
    "code": "code",
    "table": "table",
    "image": "image",
}

_SOURCE_TYPES = {"direct_url", "edge_browser"}


def _normalize_whitespace(text):
    return re.sub(r"\s+", " ", text).strip()


def _normalize_code(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def normalize_block(block):
    """Return a block using the shared lesson block structure."""

    block_type = block["type"]

    if block_type.startswith("h") and block_type[1:].isdigit():
        block_type = "heading"
        level = int(block["type"][1:])
    elif block_type == "heading":
        level = block.get("level")
    else:
        level = None
        block_type = _BLOCK_TYPE_ALIASES.get(block_type)

    if block_type is None:
        raise ValueError(f"Unsupported lesson block type: {block['type']!r}")

    text = block["text"]

    if block_type == "code":
        text = _normalize_code(text)
    else:
        text = _normalize_whitespace(text)

    normalized = {
        "type": block_type,
        "text": text,
        "data": block.get("data"),
    }

    if block_type == "heading":
        if not isinstance(level, int) or not 1 <= level <= 6:
            raise ValueError("Heading blocks must have a level from 1 to 6.")
        normalized["level"] = level

    if block_type == "table":
        rows = block.get("data")

        if isinstance(rows, list):
            normalized_rows = [
                [_normalize_whitespace(cell) for cell in row]
                for row in rows
            ]
            normalized["data"] = normalized_rows
            normalized["text"] = "\n".join(
                " | ".join(row) for row in normalized_rows
            )

            raw_headers = block.get("header_cells")
            if isinstance(raw_headers, list):
                normalized["header_cells"] = [
                    [
                        bool(raw_headers[row_index][cell_index])
                        if (
                            row_index < len(raw_headers)
                            and isinstance(raw_headers[row_index], list)
                            and cell_index < len(raw_headers[row_index])
                        )
                        else False
                        for cell_index in range(len(row))
                    ]
                    for row_index, row in enumerate(normalized_rows)
                ]

        caption = _normalize_whitespace(block.get("caption") or "")
        if caption:
            normalized["caption"] = caption

    if block_type == "code":
        language = block.get("language")
        if isinstance(language, str) and language.strip():
            normalized["language"] = language.strip().lower()

    if block_type == "image":
        data = block.get("data")
        data_source = data.get("src") if isinstance(data, dict) else None
        source_url = block.get("source_url") or data_source
        alt_text = block.get("alt_text")
        if alt_text is None:
            alt_text = block.get("alt", "")
        alt_text = _normalize_whitespace(alt_text)
        caption = _normalize_whitespace(block.get("caption") or "")
        normalized["text"] = _normalize_whitespace(
            normalized["text"] or caption or alt_text
        )
        normalized_data = dict(data) if isinstance(data, dict) else {}
        if source_url:
            normalized_data["src"] = source_url
        normalized["data"] = normalized_data or None
        normalized.update(
            {
                "source_url": source_url,
                "alt_text": alt_text,
                "alt": alt_text,
                "caption": caption or None,
                "local_path": block.get("local_path"),
                "dimensions": block.get("dimensions"),
            }
        )

    return normalized


def _has_content(block):
    if block["type"] == "image":
        data = block.get("data")
        source = data.get("src") if isinstance(data, dict) else None
        return bool(
            block["text"].strip()
            or block["alt_text"]
            or block["caption"]
            or block["local_path"]
            or source
        )

    if block["type"] == "table":
        rows = block.get("data")
        if isinstance(rows, list):
            return bool(block.get("caption")) or any(
                cell for row in rows for cell in row
            )
        return bool(block["text"].strip() or block.get("caption"))

    return bool(block["text"].strip())


def _links_for_hash(block):
    data = block.get("data")
    links = data.get("links") if isinstance(data, dict) else None
    if not isinstance(links, list):
        return ()
    return tuple(
        (link.get("text") or "", link.get("url") or "")
        for link in links
        if isinstance(link, dict)
    )


def _deduplication_key(block):
    key = (block["type"], block["text"])

    if block["type"] == "heading":
        return key + (block["level"], _links_for_hash(block))

    if block["type"] == "table":
        rows = block.get("data")
        return key + (
            tuple(tuple(row) for row in rows or []),
            tuple(
                tuple(row)
                for row in block.get("header_cells", [])
            ),
            block.get("caption"),
        )

    if block["type"] == "code":
        return key + (block.get("language"),)

    if block["type"] == "image":
        dimensions = block["dimensions"]
        if isinstance(dimensions, dict):
            dimensions = tuple(sorted(dimensions.items()))
        return key + (
            block["source_url"],
            block["alt_text"],
            block["caption"],
            block["local_path"],
            dimensions,
        )

    return key + (_links_for_hash(block),)


def normalize_blocks(blocks):
    """Clean blocks, discard empty content, and remove exact duplicates."""

    normalized_blocks = []
    seen = set()

    for raw_block in blocks:
        block = normalize_block(raw_block)

        if not _has_content(block):
            continue

        key = _deduplication_key(block)
        if key in seen:
            continue

        seen.add(key)
        normalized_blocks.append(block)

    return normalized_blocks


def _hash_normalized_blocks(blocks):
    structured_content = []

    for block in blocks:
        block_type = block["type"]

        if block_type == "heading":
            content = ["heading", block["level"], block["text"]]
            links = _links_for_hash(block)
            if links:
                content.append(["links", links])
            structured_content.append(content)
        elif block_type == "table":
            structured_content.append(
                [
                    "table",
                    block.get("data") or [],
                    block.get("header_cells") or [],
                    block.get("caption") or "",
                ]
            )
        elif block_type == "code":
            structured_content.append(
                ["code", block["text"], block.get("language") or ""]
            )
        elif block_type == "image":
            structured_content.append(
                [
                    "image",
                    block["text"],
                    block["source_url"] or "",
                    block["alt_text"],
                    block["caption"] or "",
                ]
            )
        else:
            content = [block_type, block["text"]]
            links = _links_for_hash(block)
            if links:
                content.append(["links", links])
            structured_content.append(content)

    normalized_text = json.dumps(
        structured_content,
        ensure_ascii=False,
        separators=(",", ":"),
    )

    return hashlib.sha256(
        normalized_text.encode("utf-8")
    ).hexdigest()


def calculate_content_hash(blocks):
    """Calculate the canonical hash for a sequence of lesson blocks."""

    normalized_blocks = normalize_blocks(blocks)
    return _hash_normalized_blocks(normalized_blocks)


def calculate_legacy_content_hash(blocks):
    """Calculate the text-only hash used before image metadata was hashed."""

    normalized_blocks = normalize_blocks(blocks)
    normalized_text = "\n".join(
        block["text"] for block in normalized_blocks
    )
    return hashlib.sha256(
        normalized_text.encode("utf-8")
    ).hexdigest()


def calculate_word_count(blocks):
    """Count words from normalized blocks without flattening structured data."""

    word_count = 0

    for block in blocks:
        if block["type"] == "table":
            rows = block.get("data") or []
            word_count += sum(
                len(cell.split())
                for row in rows
                for cell in row
            )
            word_count += len(
                (block.get("caption") or "").split()
            )
        else:
            word_count += len(block["text"].split())

    return word_count


def build_lesson(title, url, blocks, source_type):
    """Build a lesson with shared metadata and normalized blocks."""

    if source_type not in _SOURCE_TYPES:
        raise ValueError(f"Unsupported lesson source type: {source_type!r}")

    normalized_blocks = normalize_blocks(blocks)
    return {
        "title": title,
        "url": url,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "content_hash": _hash_normalized_blocks(normalized_blocks),
        "word_count": calculate_word_count(normalized_blocks),
        "blocks": normalized_blocks,
        "source_type": source_type,
    }
