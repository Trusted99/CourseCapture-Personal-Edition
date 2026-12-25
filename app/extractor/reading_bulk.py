"""Sequential, resumable extraction of pending Reading items."""

import json
from collections import Counter
from pathlib import Path

from app.extractor.reading_pilot import (
    AuthenticationExpiredError,
    ReadingPilotError,
    extract_pending_reading_by_url,
    pending_reading_items,
)


def _load_manifest(manifest_path):
    with Path(manifest_path).open("r", encoding="utf-8") as manifest_file:
        return json.load(manifest_file)


def _manifest_item_status(manifest, lesson_url):
    matches = [
        item
        for module in manifest["modules"]
        for item in module["items"]
        if item.get("type") == "reading" and item.get("url") == lesson_url
    ]
    if len(matches) != 1:
        raise ReadingPilotError(
            "Expected exactly one matching Reading item in the current manifest."
        )
    return matches[0].get("status")


def _item_summary(module, item):
    return {
        "module_title": module.get("module_title", ""),
        "module_order": module.get("module_order"),
        "lesson_title": item.get("title", ""),
        "lesson_url": item.get("url", ""),
        "item_order": item.get("item_order"),
    }


def _emit(progress_callback, event, **details):
    if progress_callback is not None:
        progress_callback({"event": event, **details})


def _non_reading_status_counts(manifest):
    counts = Counter(
        (item.get("type", "unknown"), item.get("status", "unknown"))
        for module in manifest["modules"]
        for item in module["items"]
        if item.get("type") != "reading"
    )
    return [
        {"type": item_type, "status": status, "count": count}
        for (item_type, status), count in sorted(counts.items())
    ]


def extract_pending_readings(page, manifest_path, browser_context, progress_callback=None):
    """Process the manifest's pending Reading items sequentially and report outcomes."""

    manifest = _load_manifest(manifest_path)
    pending_queue = pending_reading_items(manifest)
    reading_items = [
        (module, item)
        for module in manifest["modules"]
        for item in module["items"]
        if item.get("type") == "reading"
    ]
    report = {
        "course_title": manifest.get("course_title", ""),
        "total_readings": len(reading_items),
        "pending_at_start": len(pending_queue),
        "already_extracted": [
            _item_summary(module, item)
            for module, item in reading_items
            if item.get("status") == "extracted"
        ],
        "successful_extractions": [],
        "reused_saved_lessons": [],
        "failures": [],
        "paused_for_authentication": False,
        "authentication_message": None,
        "pending": [],
        "non_reading_statuses": _non_reading_status_counts(manifest),
    }

    _emit(
        progress_callback,
        "started",
        total=len(pending_queue),
        course_title=report["course_title"],
    )

    for position, (module, item) in enumerate(pending_queue, start=1):
        summary = _item_summary(module, item)
        try:
            current_manifest = _load_manifest(manifest_path)
            current_status = _manifest_item_status(
                current_manifest,
                item["url"],
            )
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
            if current_status != "pending":
                raise ReadingPilotError(
                    "Reading is no longer pending "
                    f"(current status: {current_status!r})."
                )

            _emit(
                progress_callback,
                "processing",
                position=position,
                total=len(pending_queue),
                item=summary,
            )
            result = extract_pending_reading_by_url(
                page,
                manifest_path,
                item["url"],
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

        if result["save_status"] in ("already_saved", "duplicate"):
            report["reused_saved_lessons"].append(
                {**summary, "saved_path": result["saved_path"]}
            )
            _emit(
                progress_callback,
                "reused",
                position=position,
                total=len(pending_queue),
                item=summary,
                saved_path=result["saved_path"],
            )
        else:
            report["successful_extractions"].append(
                {**summary, "saved_path": result["saved_path"]}
            )
            _emit(
                progress_callback,
                "succeeded",
                position=position,
                total=len(pending_queue),
                item=summary,
                saved_path=result["saved_path"],
            )

    final_manifest = _load_manifest(manifest_path)
    report["pending"] = [
        _item_summary(module, item)
        for module, item in pending_reading_items(final_manifest)
    ]
    report["non_reading_statuses"] = _non_reading_status_counts(final_manifest)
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
