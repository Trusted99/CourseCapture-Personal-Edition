"""Read-only extraction of supported non-Reading course materials."""

import json
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.extractor.content import extract_lesson
from app.extractor.content_types import (
    ADDITIONAL_TYPES,
    SUPPORTED_ADDITIONAL_TYPES,
)
from app.extractor.image_assets import fetch_authenticated_image
from app.extractor.reading_pilot import (
    AuthenticationExpiredError,
    _is_authentication_expired,
    _lesson_heading_locator,
    _url_identity,
    _verify_saved_lesson,
)
from app.organizer.course_manager import (
    find_saved_lesson_by_url,
    mark_course_manifest_item_extracted,
    save_lesson,
)


_RETRYABLE_STATUSES = frozenset(
    {"pending", "not_extracted", "failed", "error"}
)


class AdditionalMaterialError(ValueError):
    """Raised when additional course materials cannot be extracted safely."""


def _selected_type_set(selected_types):
    if isinstance(selected_types, str):
        selected_types = (selected_types,)
    try:
        return {
            item_type.strip().lower()
            for item_type in selected_types
            if isinstance(item_type, str) and item_type.strip()
        }
    except TypeError as error:
        raise AdditionalMaterialError(
            "Selected material types must be an iterable of names."
        ) from error


def _load_manifest(manifest_path):
    try:
        with Path(manifest_path).open("r", encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise AdditionalMaterialError(
            f"Unable to read course manifest {manifest_path}: {error}"
        ) from error

    if not isinstance(manifest, dict) or not isinstance(
        manifest.get("modules"), list
    ):
        raise AdditionalMaterialError(
            "Course manifest has an invalid modules list."
        )
    return manifest


def _order_key(value, fallback_index):
    if isinstance(value, int) and not isinstance(value, bool):
        return value, fallback_index
    return fallback_index, fallback_index


def _ordered_items(manifest):
    ordered_modules = sorted(
        enumerate(manifest["modules"]),
        key=lambda entry: _order_key(
            entry[1].get("module_order")
            if isinstance(entry[1], dict)
            else None,
            entry[0],
        ),
    )
    for module_index, module in ordered_modules:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise AdditionalMaterialError(
                "Course manifest contains an invalid module."
            )
        module_order = module.get("module_order")
        if not isinstance(module_order, int) or isinstance(module_order, bool):
            module_order = module_index + 1
        ordered_module = {**module, "module_order": module_order}
        for item_index, item in sorted(
            enumerate(module["items"]),
            key=lambda entry: _order_key(
                entry[1].get("item_order")
                if isinstance(entry[1], dict)
                else None,
                entry[0],
            ),
        ):
            if not isinstance(item, dict):
                raise AdditionalMaterialError(
                    "Course manifest contains an invalid learning item."
                )
            yield ordered_module, item_index, item


def additional_type_counts(manifest):
    counts = {item_type: 0 for item_type in ADDITIONAL_TYPES}
    for _, _, item in _ordered_items(manifest):
        item_type = str(item.get("type") or "unknown").strip().lower()
        if item_type in counts:
            counts[item_type] += 1
    return counts


def pending_additional_items(manifest, selected_types):
    selected = _selected_type_set(selected_types)
    unsupported = selected - SUPPORTED_ADDITIONAL_TYPES
    if unsupported:
        raise AdditionalMaterialError(
            "Unsupported additional material type(s): "
            + ", ".join(sorted(unsupported))
        )

    pending = []
    for module, _, item in _ordered_items(manifest):
        item_type = str(item.get("type", "")).strip().lower()
        status = str(item.get("status", "")).strip().lower()
        if item_type not in selected or status not in _RETRYABLE_STATUSES:
            continue
        if not isinstance(item.get("title"), str) or not item["title"].strip():
            raise AdditionalMaterialError(
                "A selected additional material has no lesson title."
            )
        if not isinstance(item.get("url"), str) or not item["url"].strip():
            raise AdditionalMaterialError(
                "A selected additional material has no lesson URL."
            )
        pending.append((module, item))
    return pending


def _item_summary(module, item):
    return {
        "module_title": module.get("module_title", ""),
        "module_order": module.get("module_order"),
        "lesson_title": item.get("title", ""),
        "lesson_url": item.get("url", ""),
        "lesson_type": str(item.get("type", "")).strip().lower(),
        "item_order": item.get("item_order"),
    }


def _emit(progress_callback, event, **details):
    if progress_callback is not None:
        progress_callback({"event": event, **details})


def _matching_item(manifest, lesson_url, item_type):
    identity = _url_identity(lesson_url)
    matches = [
        item
        for module in manifest["modules"]
        for item in module["items"]
        if item.get("type") == item_type
        and _url_identity(item.get("url")) == identity
    ]
    if len(matches) != 1:
        raise AdditionalMaterialError(
            "Expected exactly one matching additional material in the manifest."
        )
    return matches[0]


def _extract_selected_item(
    page,
    manifest_path,
    manifest,
    module,
    item,
    browser_context,
):
    course_title = manifest.get("course_title")
    if not isinstance(course_title, str) or not course_title.strip():
        raise AdditionalMaterialError("Course manifest has no course title.")

    item_type = str(item.get("type", "")).strip().lower()
    if item_type not in SUPPORTED_ADDITIONAL_TYPES:
        raise AdditionalMaterialError(
            f"Extraction is not supported for {item_type or 'unknown'} items."
        )

    existing = find_saved_lesson_by_url(course_title, item["url"])
    if existing:
        saved_path = Path(existing["path"])
        saved_lesson = existing["lesson"]
        _verify_saved_lesson(saved_lesson, item)
        save_status = "already_saved"
        image_errors = []
    else:
        if _url_identity(item["url"]) is None:
            raise AdditionalMaterialError(
                "Selected material must use a secure Coursera lesson URL."
            )

        response = page.goto(
            item["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )
        if _is_authentication_expired(page) or (
            response is not None and response.status == 401
        ):
            raise AuthenticationExpiredError(
                "Coursera authentication expired. Sign in again in Edge, then "
                "resume additional-material extraction."
            )
        if response is not None and response.status >= 400:
            raise AdditionalMaterialError(
                f"Opening the selected material returned HTTP {response.status}."
            )
        if _url_identity(page.url) != _url_identity(item["url"]):
            raise AdditionalMaterialError(
                "The browser did not remain on the selected lesson URL."
            )

        try:
            _lesson_heading_locator(page, item["title"]).wait_for(
                state="visible",
                timeout=30000,
            )
        except PlaywrightTimeoutError as error:
            if _is_authentication_expired(page):
                raise AuthenticationExpiredError(
                    "Coursera authentication expired. Sign in again in Edge, "
                    "then resume additional-material extraction."
                ) from error
            raise AdditionalMaterialError(
                f"The selected lesson heading {item['title']!r} did not load."
            ) from error
        page.wait_for_timeout(250)

        try:
            lesson = extract_lesson(page)
        except (ValueError, PlaywrightError) as error:
            if _is_authentication_expired(page):
                raise AuthenticationExpiredError(
                    "Coursera authentication expired. Sign in again in Edge, "
                    "then resume additional-material extraction."
                ) from error
            raise
        lesson["url"] = item["url"]
        _verify_saved_lesson(lesson, item)

        image_fetcher = None
        if browser_context is not None:
            referer = page.url

            def image_fetcher(source_url):
                return fetch_authenticated_image(
                    browser_context,
                    source_url,
                    referer,
                )

        result = save_lesson(
            course_title,
            lesson,
            image_fetcher=image_fetcher,
        )
        if result.get("status") not in ("saved", "duplicate"):
            raise AdditionalMaterialError(
                "The additional material was not saved successfully."
            )
        saved_path = Path(result["path"])
        if not saved_path.is_file():
            raise AdditionalMaterialError(
                "The lesson saver returned a path that does not exist."
            )
        with saved_path.open("r", encoding="utf-8") as saved_file:
            saved_lesson = json.load(saved_file)
        _verify_saved_lesson(saved_lesson, item)
        save_status = result["status"]
        image_errors = result.get("image_errors", [])

    mark_course_manifest_item_extracted(
        manifest_path,
        item["url"],
        item_type,
    )
    return {
        **_item_summary(module, item),
        "saved_path": str(saved_path),
        "saved_lesson": saved_lesson,
        "save_status": save_status,
        "image_errors": image_errors,
    }


def extract_additional_materials(
    page,
    manifest_path,
    browser_context,
    selected_types,
    progress_callback=None,
):
    """Extract selected supported types sequentially without interacting."""

    selected = _selected_type_set(selected_types)
    if not selected:
        raise AdditionalMaterialError("Select at least one supported type.")
    if selected - SUPPORTED_ADDITIONAL_TYPES:
        raise AdditionalMaterialError(
            "One or more selected additional material types are unsupported."
        )

    manifest = _load_manifest(manifest_path)
    pending_queue = pending_additional_items(manifest, selected)
    selected_items = [
        (module, item)
        for module, _, item in _ordered_items(manifest)
        if str(item.get("type", "")).strip().lower() in selected
    ]
    report = {
        "course_title": manifest.get("course_title", ""),
        "selected_types": sorted(selected),
        "pending_at_start": len(pending_queue),
        "already_extracted": [
            _item_summary(module, item)
            for module, item in selected_items
            if str(item.get("status", "")).strip().lower() == "extracted"
        ],
        "successful_extractions": [],
        "reused_saved_lessons": [],
        "failures": [],
        "paused_for_authentication": False,
        "authentication_message": None,
        "pending": [],
    }
    _emit(
        progress_callback,
        "started",
        total=len(pending_queue),
        selected_types=report["selected_types"],
    )

    for position, (module, item) in enumerate(pending_queue, start=1):
        summary = _item_summary(module, item)
        try:
            current_manifest = _load_manifest(manifest_path)
            current_item = _matching_item(
                current_manifest,
                item["url"],
                summary["lesson_type"],
            )
            current_status = str(
                current_item.get("status", "")
            ).strip().lower()
            if current_status == "extracted":
                report["already_extracted"].append(summary)
                _emit(
                    progress_callback,
                    "already_extracted",
                    position=position,
                    total=len(pending_queue),
                    item=summary,
                )
                continue
            if current_status not in _RETRYABLE_STATUSES:
                raise AdditionalMaterialError(
                    "The selected material is no longer eligible for extraction "
                    f"(current status: {current_status or 'unknown'})."
                )

            _emit(
                progress_callback,
                "processing",
                position=position,
                total=len(pending_queue),
                item=summary,
            )
            result = _extract_selected_item(
                page,
                manifest_path,
                current_manifest,
                module,
                current_item,
                browser_context,
            )
        except AuthenticationExpiredError as error:
            failure = {**summary, "error": str(error)}
            report["failures"].append(failure)
            report["paused_for_authentication"] = True
            report["authentication_message"] = str(error)
            _emit(
                progress_callback,
                "authentication_expired",
                position=position,
                total=len(pending_queue),
                item=summary,
                error=str(error),
            )
            break
        except Exception as error:
            failure = {**summary, "error": str(error)}
            report["failures"].append(failure)
            _emit(
                progress_callback,
                "failed",
                position=position,
                total=len(pending_queue),
                item=summary,
                error=str(error),
            )
            continue

        report_key = (
            "reused_saved_lessons"
            if result["save_status"] in ("already_saved", "duplicate")
            else "successful_extractions"
        )
        report[report_key].append(result)
        _emit(
            progress_callback,
            "reused" if report_key == "reused_saved_lessons" else "succeeded",
            position=position,
            total=len(pending_queue),
            item=summary,
            saved_path=result["saved_path"],
        )

    final_manifest = _load_manifest(manifest_path)
    report["pending"] = [
        _item_summary(module, item)
        for module, _, item in _ordered_items(final_manifest)
        if str(item.get("type", "")).strip().lower() in selected
        and str(item.get("status", "")).strip().lower()
        in _RETRYABLE_STATUSES
    ]
    _emit(
        progress_callback,
        "completed",
        successful=len(report["successful_extractions"]),
        reused=len(report["reused_saved_lessons"]),
        failures=len(report["failures"]),
        pending=len(report["pending"]),
        paused_for_authentication=report["paused_for_authentication"],
    )
    return report
