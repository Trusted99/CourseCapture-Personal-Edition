"""Load saved lesson JSON into a shared, renderer-independent model."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from app.extractor.lesson_schema import (
    calculate_content_hash,
    calculate_word_count,
    normalize_block,
)


_SUPPORTED_BLOCK_TYPES = {
    "heading",
    "paragraph",
    "list_item",
    "blockquote",
    "code",
    "table",
    "image",
}


class DocumentProcessingError(ValueError):
    """Raised when a lesson file cannot be normalized for export."""


@dataclass(frozen=True)
class ProcessingWarning:
    source_path: Path
    message: str
    block_index: Optional[int] = None


@dataclass(frozen=True)
class ContentBlock:
    """A normalized block that Word and PDF renderers can share."""

    type: str
    text: str
    level: Optional[int] = None
    language: Optional[str] = None
    list_style: Optional[str] = None
    rows: Tuple[Tuple[str, ...], ...] = ()
    header_cells: Tuple[Tuple[bool, ...], ...] = ()
    caption: Optional[str] = None
    source_url: Optional[str] = None
    alt_text: str = ""
    local_path: Optional[str] = None
    resolved_image_path: Optional[Path] = None
    image_available: Optional[bool] = None


@dataclass(frozen=True)
class LessonDocument:
    title: str
    url: str
    extracted_at: Optional[str]
    source_type: str
    content_hash: str
    word_count: int
    blocks: Tuple[ContentBlock, ...]
    source_path: Path
    warnings: Tuple[ProcessingWarning, ...] = ()


@dataclass(frozen=True)
class CourseDocument:
    title: str
    course_directory: Path
    lessons: Tuple[LessonDocument, ...]
    warnings: Tuple[ProcessingWarning, ...] = ()


def _validate_lesson_data(data, source_path):
    if not isinstance(data, dict):
        raise DocumentProcessingError(
            f"{source_path.name}: lesson JSON must contain an object."
        )

    blocks = data.get("blocks")
    if not isinstance(blocks, list):
        raise DocumentProcessingError(
            f"{source_path.name}: lesson must contain a blocks list."
        )

    return blocks


def _normalize_lesson_blocks(raw_blocks, source_path, course_directory):
    normalized_blocks = []
    schema_blocks = []
    warnings = []

    for index, raw_block in enumerate(raw_blocks):
        if not isinstance(raw_block, dict):
            raise DocumentProcessingError(
                f"{source_path.name}: block {index} must be an object."
            )

        block_type = raw_block.get("type")
        if not isinstance(block_type, str):
            raise DocumentProcessingError(
                f"{source_path.name}: block {index} has no valid type."
            )

        if "text" not in raw_block:
            if block_type == "image":
                raw_block = {**raw_block, "text": ""}
            else:
                raise DocumentProcessingError(
                    f"{source_path.name}: block {index} has no text."
                )
        elif not isinstance(raw_block["text"], str):
            raise DocumentProcessingError(
                f"{source_path.name}: block {index} text must be a string."
            )

        if block_type == "table":
            raw_rows = raw_block.get("data")
            if raw_rows is not None and (
                not isinstance(raw_rows, list)
                or any(
                    not isinstance(row, list)
                    or any(not isinstance(cell, str) for cell in row)
                    for row in raw_rows
                )
            ):
                raise DocumentProcessingError(
                    f"{source_path.name}: table block {index} has invalid rows."
                )
            raw_headers = raw_block.get("header_cells")
            if raw_headers is not None and (
                not isinstance(raw_headers, list)
                or any(
                    not isinstance(header_row, list)
                    or any(not isinstance(value, bool) for value in header_row)
                    for header_row in raw_headers
                )
            ):
                raise DocumentProcessingError(
                    f"{source_path.name}: table block {index} has invalid headers."
                )

        try:
            block = normalize_block(raw_block)
        except (KeyError, TypeError, ValueError) as error:
            raise DocumentProcessingError(
                f"{source_path.name}: invalid block {index}: {error}"
            ) from error

        if block["type"] not in _SUPPORTED_BLOCK_TYPES:
            raise DocumentProcessingError(
                f"{source_path.name}: unsupported block type "
                f"{block['type']!r} at block {index}."
            )

        if block["type"] == "table":
            rows = block.get("data")
            if rows is None:
                rows = []
            if not isinstance(rows, list) or any(
                not isinstance(row, list)
                or any(not isinstance(cell, str) for cell in row)
                for row in rows
            ):
                raise DocumentProcessingError(
                    f"{source_path.name}: table block {index} has invalid rows."
                )

            headers = block.get("header_cells")
            if headers is None:
                headers = [[False] * len(row) for row in rows]
            if (
                not isinstance(headers, list)
                or len(headers) != len(rows)
                or any(
                    not isinstance(header_row, list)
                    or len(header_row) != len(row)
                    or any(not isinstance(value, bool) for value in header_row)
                    for header_row, row in zip(headers, rows)
                )
            ):
                raise DocumentProcessingError(
                    f"{source_path.name}: table block {index} has invalid headers."
                )

            block["data"] = rows
            block["header_cells"] = headers

        if block["type"] == "image":
            source_url = block.get("source_url")
            if source_url is not None and not isinstance(source_url, str):
                warnings.append(
                    ProcessingWarning(
                        source_path=source_path,
                        message=(
                            f"Image block {index}: source URL is invalid; "
                            "image URL omitted."
                        ),
                        block_index=index,
                    )
                )
                block["source_url"] = None

            image_path, image_warning = _resolve_image_path(
                block.get("local_path"),
                course_directory,
            )
            if image_warning:
                warnings.append(
                    ProcessingWarning(
                        source_path=source_path,
                        message=f"Image block {index}: {image_warning}",
                        block_index=index,
                    )
                )
        else:
            image_path = None

        schema_blocks.append(block)
        normalized_blocks.append(_to_content_block(block, image_path))

    return (
        tuple(normalized_blocks),
        tuple(warnings),
        schema_blocks,
    )


def _resolve_image_path(local_path, course_directory):
    if local_path is None or local_path == "":
        return None, None

    if not isinstance(local_path, str):
        return None, "image path is not a string; image omitted."

    if local_path.lower().startswith(("http://", "https://")):
        return None, "remote image paths are not loaded; image metadata retained."

    try:
        course_root = Path(course_directory).resolve()
        candidate = (course_root / Path(local_path)).resolve()
    except (OSError, RuntimeError, ValueError):
        return None, "image path could not be resolved; image omitted."
    try:
        candidate.relative_to(course_root)
    except ValueError:
        return None, "image path is outside the course directory; image omitted."

    if not candidate.is_file():
        return None, "local image file is missing; image metadata retained."

    return candidate, None


def _to_content_block(block, resolved_image_path):
    block_type = block["type"]
    rows = block.get("data") if block_type == "table" else None
    headers = block.get("header_cells") if block_type == "table" else None
    list_style = None
    if block_type == "list_item":
        list_style = "bullet"
        list_data = block.get("data")
        if isinstance(list_data, dict):
            ordered = list_data.get("ordered")
            if isinstance(ordered, bool):
                list_style = "number" if ordered else "bullet"
            else:
                style = list_data.get("list_style") or list_data.get("list_type")
                if isinstance(style, str):
                    if style.lower() in ("ordered", "ol", "number", "numbered"):
                        list_style = "number"
                    elif style.lower() in ("unordered", "ul", "bullet"):
                        list_style = "bullet"

    return ContentBlock(
        type=block_type,
        text=block["text"],
        level=block.get("level"),
        language=block.get("language"),
        list_style=list_style,
        rows=tuple(tuple(row) for row in rows or []),
        header_cells=tuple(
            tuple(row) for row in headers or []
        ),
        caption=block.get("caption"),
        source_url=block.get("source_url"),
        alt_text=block.get("alt_text", ""),
        local_path=(
            block.get("local_path")
            if isinstance(block.get("local_path"), str)
            else None
        ),
        resolved_image_path=resolved_image_path,
        image_available=(
            resolved_image_path is not None
            if block_type == "image"
            else None
        ),
    )


def load_lesson_file(path, course_directory=None):
    """Load one lesson, normalizing legacy content without editing its JSON."""

    source_path = Path(path).resolve()
    if course_directory is None:
        if source_path.parent.name.lower() == "lessons":
            course_directory = source_path.parent.parent
        else:
            course_directory = source_path.parent
    course_root = Path(course_directory).resolve()

    try:
        data = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise DocumentProcessingError(
            f"Unable to read {source_path.name}: {error}"
        ) from error

    raw_blocks = _validate_lesson_data(data, source_path)
    blocks, warnings, normalized_schema_blocks = _normalize_lesson_blocks(
        raw_blocks,
        source_path,
        course_root,
    )

    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        title = source_path.stem

    url = data.get("url")
    if not isinstance(url, str):
        url = ""

    extracted_at = data.get("extracted_at")
    if not isinstance(extracted_at, str):
        extracted_at = None

    source_type = data.get("source_type")
    if not isinstance(source_type, str) or not source_type.strip():
        source_type = "unknown"

    content_hash = data.get("content_hash")
    if not isinstance(content_hash, str) or not content_hash.strip():
        content_hash = calculate_content_hash(normalized_schema_blocks)

    word_count = data.get("word_count")
    if (
        isinstance(word_count, bool)
        or not isinstance(word_count, int)
        or word_count < 0
    ):
        word_count = calculate_word_count(normalized_schema_blocks)

    return LessonDocument(
        title=title.strip(),
        url=url,
        extracted_at=extracted_at,
        source_type=source_type,
        content_hash=content_hash,
        word_count=word_count,
        blocks=blocks,
        source_path=source_path,
        warnings=warnings,
    )


def load_course(course_directory):
    """Load valid lesson JSON files in deterministic filename order."""

    course_root = Path(course_directory).resolve()
    lessons_directory = course_root / "lessons"
    lessons = []
    warnings = []

    if lessons_directory.is_dir():
        lesson_paths = sorted(
            lessons_directory.glob("*.json"),
            key=lambda path: (path.name.casefold(), path.name),
        )
        for lesson_path in lesson_paths:
            try:
                lesson = load_lesson_file(
                    lesson_path,
                    course_directory=course_root,
                )
            except DocumentProcessingError as error:
                warnings.append(
                    ProcessingWarning(
                        source_path=lesson_path,
                        message=str(error),
                    )
                )
                continue

            lessons.append(lesson)
            warnings.extend(lesson.warnings)

    return CourseDocument(
        title=course_root.name,
        course_directory=course_root,
        lessons=tuple(lessons),
        warnings=tuple(warnings),
    )
