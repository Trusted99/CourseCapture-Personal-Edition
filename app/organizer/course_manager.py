
import json
import os
import re
import tempfile
from urllib.parse import urlsplit, urlunsplit

from pathlib import Path
from app.core.config import get_project_path
from app.extractor.image_assets import download_lesson_images
from app.extractor.lesson_schema import (
    calculate_content_hash,
    calculate_legacy_content_hash,
    normalize_blocks,
)


def _has_conflicting_structures(existing_blocks, incoming_blocks):
    existing = normalize_blocks(existing_blocks)
    incoming = normalize_blocks(incoming_blocks)

    if [block["type"] for block in existing] != [
        block["type"] for block in incoming
    ]:
        return True

    for existing_block, incoming_block in zip(existing, incoming):
        block_type = existing_block["type"]

        existing_data = existing_block.get("data")
        incoming_data = incoming_block.get("data")
        existing_links = (
            existing_data.get("links")
            if isinstance(existing_data, dict)
            else None
        )
        incoming_links = (
            incoming_data.get("links")
            if isinstance(incoming_data, dict)
            else None
        )
        if existing_links != incoming_links:
            return True

        if block_type == "image":
            for field in ("source_url", "alt_text", "caption"):
                existing_value = existing_block.get(field)
                incoming_value = incoming_block.get(field)
                if (
                    existing_value
                    and incoming_value
                    and existing_value != incoming_value
                ):
                    return True

        if block_type == "table":
            if existing_block.get("data") != incoming_block.get("data"):
                return True
            existing_headers = existing_block.get("header_cells")
            incoming_headers = incoming_block.get("header_cells")
            if (
                existing_headers is not None
                and incoming_headers is not None
                and existing_headers != incoming_headers
            ):
                return True
            existing_caption = existing_block.get("caption")
            incoming_caption = incoming_block.get("caption")
            if (
                existing_caption
                and incoming_caption
                and existing_caption != incoming_caption
            ):
                return True

        if block_type == "heading":
            if existing_block["level"] != incoming_block["level"]:
                return True

        if block_type == "code":
            existing_language = existing_block.get("language")
            incoming_language = incoming_block.get("language")
            if (
                existing_language
                and incoming_language
                and existing_language != incoming_language
            ):
                return True

    return False


def _lesson_url_identity(url):
    if not isinstance(url, str) or not url.strip():
        return None

    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.netloc:
        return None

    return urlunsplit(
        (scheme, parsed.netloc.lower(), parsed.path or "/", parsed.query, "")
    )


def create_slug(text):
    """Convert a name into a safe folder or filename."""

    text = text.lower().strip()

    text = re.sub(r"[^a-z0-9]+", "-", text)

    return text.strip("-") or "untitled"


def get_course_directory(course_name):

    course_slug = create_slug(course_name)

    course_directory = get_project_path(
        "data",
        "courses",
        course_slug
    )

    course_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    return course_directory


def _course_manifest_item_identity(item):
    if not isinstance(item, dict):
        return None
    identity = _lesson_url_identity(item.get("url"))
    if identity is None:
        return None
    parsed = urlsplit(identity)
    return parsed.netloc, parsed.path.rstrip("/").lower(), parsed.query


def _preserve_manifest_item_statuses(manifest, previous_manifest):
    previous_modules = previous_manifest.get("modules")
    if not isinstance(previous_modules, list):
        raise ValueError("Existing course manifest has an invalid modules list.")
    previous_items = {}
    for module in previous_modules:
        if not isinstance(module, dict):
            raise ValueError("Existing course manifest contains an invalid module.")
        items = module.get("items")
        if not isinstance(items, list):
            raise ValueError("Existing course manifest contains an invalid items list.")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Existing course manifest contains an invalid item.")
            identity = _course_manifest_item_identity(item)
            if identity:
                previous_items[(identity, item.get("type"))] = item

    for module in manifest.get("modules", []):
        if not isinstance(module, dict):
            raise ValueError("Course manifest contains an invalid module.")
        items = module.get("items")
        if not isinstance(items, list):
            raise ValueError("Course manifest contains an invalid items list.")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Course manifest contains an invalid item.")
            previous_item = previous_items.get(
                (_course_manifest_item_identity(item), item.get("type"))
            )
            if previous_item and isinstance(previous_item.get("status"), str):
                item["status"] = previous_item["status"]


def _write_json_atomically(path, data, prefix):
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=prefix,
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(data, temporary_file, indent=4, ensure_ascii=False)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def save_course_manifest(manifest):
    """Persist the course outline beside the course's lesson directory."""

    if not isinstance(manifest, dict):
        raise TypeError("Course manifest must be a dictionary.")
    course_title = manifest.get("course_title")
    if not isinstance(course_title, str) or not course_title.strip():
        raise ValueError("Course manifest must include a course title.")

    course_directory = get_course_directory(course_title)
    manifest_path = course_directory / "manifest.json"
    output_manifest = json.loads(json.dumps(manifest, ensure_ascii=False))
    if manifest_path.exists():
        with manifest_path.open("r", encoding="utf-8") as manifest_file:
            previous_manifest = json.load(manifest_file)
        if not isinstance(previous_manifest, dict):
            raise ValueError(f"Existing course manifest is not an object: {manifest_path}")
        _preserve_manifest_item_statuses(output_manifest, previous_manifest)

    _write_json_atomically(manifest_path, output_manifest, ".manifest-")
    return manifest_path


def find_saved_lesson_by_url(course_name, lesson_url):
    """Find an existing saved lesson by its canonical source URL."""

    lesson_identity = _lesson_url_identity(lesson_url)
    if lesson_identity is None:
        raise ValueError("A valid lesson URL is required.")

    lessons_directory = get_course_directory(course_name) / "lessons"
    if not lessons_directory.is_dir():
        return None

    matches = []
    for lesson_path in lessons_directory.glob("*.json"):
        with lesson_path.open("r", encoding="utf-8") as lesson_file:
            lesson = json.load(lesson_file)
        if (
            isinstance(lesson, dict)
            and _lesson_url_identity(lesson.get("url")) == lesson_identity
        ):
            matches.append((lesson_path, lesson))

    if not matches:
        return None

    lesson_path, lesson = max(
        matches,
        key=lambda match: match[0].stat().st_mtime,
    )
    return {"path": str(lesson_path), "lesson": lesson}


def mark_course_manifest_item_extracted(
    manifest_path,
    lesson_url,
    item_type,
    allowed_statuses=("pending", "not_extracted", "failed", "error"),
):
    """Mark one verified manifest item as extracted without changing others."""

    manifest_path = Path(manifest_path)
    with manifest_path.open("r", encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)

    if not isinstance(manifest, dict) or not isinstance(
        manifest.get("modules"), list
    ):
        raise ValueError("Course manifest has an invalid modules list.")

    lesson_identity = _lesson_url_identity(lesson_url)
    if lesson_identity is None:
        raise ValueError("A valid lesson URL is required.")
    if not isinstance(item_type, str) or not item_type.strip():
        raise ValueError("A learning item type is required.")

    matching_items = []
    for module in manifest["modules"]:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise ValueError("Course manifest contains an invalid module.")
        for item in module["items"]:
            if not isinstance(item, dict):
                raise ValueError("Course manifest contains an invalid item.")
            if (
                item.get("type") == item_type
                and _lesson_url_identity(item.get("url")) == lesson_identity
            ):
                matching_items.append(item)

    if len(matching_items) != 1:
        raise ValueError(
            "Expected exactly one matching learning item in the course manifest."
        )

    item = matching_items[0]
    if item.get("status") == "extracted":
        return manifest_path
    if item.get("status") not in allowed_statuses:
        raise ValueError(
            "The learning item status does not allow extraction completion."
        )

    item["status"] = "extracted"
    _write_json_atomically(
        manifest_path,
        manifest,
        ".manifest-status-",
    )
    return manifest_path


def mark_course_manifest_reading_extracted(manifest_path, lesson_url):
    """Mark one pending Reading as extracted without changing other entries."""

    return mark_course_manifest_item_extracted(
        manifest_path,
        lesson_url,
        "reading",
        allowed_statuses=("pending",),
    )


def save_lesson(course_name, lesson, image_fetcher=None):

    course_directory = get_course_directory(
        course_name
    )

    lessons_directory = course_directory / "lessons"

    lessons_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    content_hash = lesson["content_hash"]
    lesson_url = _lesson_url_identity(lesson.get("url"))
    changed_versions = []

    # Check for previously saved identical content.
    for existing_file in lessons_directory.glob("*.json"):

        try:
            with open(
                existing_file,
                "r",
                encoding="utf-8"
            ) as file:

                existing_lesson = json.load(file)

            if not isinstance(existing_lesson, dict):
                continue

            if (
                lesson_url
                and _lesson_url_identity(existing_lesson.get("url"))
                == lesson_url
            ):
                changed_versions.append(existing_file)

            existing_blocks = existing_lesson.get("blocks")
            if isinstance(existing_blocks, list):
                same_content = (
                    calculate_content_hash(existing_blocks) == content_hash
                )
                if not same_content:
                    same_content = (
                        calculate_legacy_content_hash(existing_blocks)
                        == calculate_legacy_content_hash(lesson["blocks"])
                        and not _has_conflicting_structures(
                            existing_blocks,
                            lesson["blocks"],
                        )
                    )
            else:
                same_content = (
                    existing_lesson.get("content_hash") == content_hash
                )

            if same_content:

                return {
                    "status": "duplicate",
                    "change_status": "duplicate",
                    "path": str(existing_file)
                }

        except (
            json.JSONDecodeError,
            OSError,
            KeyError,
            TypeError,
            ValueError,
        ):
            continue

    image_errors = []
    if image_fetcher is not None:
        asset_directory = (
            course_directory
            / "assets"
            / f"{create_slug(lesson['title'])}_{content_hash[:10]}"
        )
        image_errors = download_lesson_images(
            lesson,
            course_directory,
            asset_directory,
            image_fetcher,
        )

    lesson_slug = create_slug(lesson["title"])

    suffix = 0
    while True:
        filename = f"{lesson_slug}_{content_hash[:10]}"
        if suffix:
            filename = f"{filename}_{suffix}"
        file_path = lessons_directory / f"{filename}.json"

        try:
            with open(file_path, "x", encoding="utf-8") as file:
                json.dump(
                    lesson,
                    file,
                    indent=4,
                    ensure_ascii=False,
                )
            break
        except FileExistsError:
            suffix += 1

    result = {
        "status": "saved",
        "path": str(file_path),
        "change_status": "updated" if changed_versions else "new",
    }
    if changed_versions:
        previous_path = max(
            changed_versions,
            key=lambda path: path.stat().st_mtime,
        )
        result["previous_path"] = str(previous_path)
    if image_fetcher is not None:
        result["image_errors"] = image_errors

    return result
