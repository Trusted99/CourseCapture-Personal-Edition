"""Coordinate course discovery, Reading extraction, and document export."""

import json
from dataclasses import dataclass
from pathlib import Path

from app.browser.session import (
    discover_course_with_edge,
    extract_pending_readings_with_edge,
)
from app.exporter.export_manager import ExportResult, export_course
from app.extractor.course_discovery import (
    CourseDiscoveryError,
    course_url_from_entry_url,
    discover_course_outline,
    validate_course_url,
)
from app.extractor.reading_pilot import ReadingPilotError
from app.organizer.course_manager import save_course_manifest


class CourseWorkflowError(ValueError):
    """Raised when a workflow cannot safely start from its input data."""


@dataclass(frozen=True)
class CourseWorkflowResult:
    operation: str
    manifest_path: Path
    manifest: dict
    extraction_report: dict
    extraction_error: str
    export_result: ExportResult


def _emit(progress_callback, event, **details):
    if progress_callback is not None:
        progress_callback({"event": event, **details})


def _validate_manifest(manifest):
    if not isinstance(manifest, dict):
        raise CourseWorkflowError("Course manifest must contain an object.")
    title = manifest.get("course_title")
    if not isinstance(title, str) or not title.strip():
        raise CourseWorkflowError("Course manifest is missing its course title.")
    modules = manifest.get("modules")
    if not isinstance(modules, list):
        raise CourseWorkflowError("Course manifest is missing its modules list.")
    for module in modules:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise CourseWorkflowError(
                "Course manifest contains an invalid module or items list."
            )
        if any(not isinstance(item, dict) for item in module["items"]):
            raise CourseWorkflowError(
                "Course manifest contains an invalid learning item."
            )
    return manifest


def _validate_discovered_outline(manifest):
    _validate_manifest(manifest)
    item_count = sum(
        len(module["items"])
        for module in manifest["modules"]
    )
    if not manifest["modules"] or not item_count:
        raise CourseDiscoveryError(
            "Course discovery returned an empty outline; no manifest was saved."
        )


def discover_and_save_course_manifest(
    course_url,
    page=None,
    course_name=None,
    platform_name=None,
    require_existing_browser=False,
):
    """Validate, discover, and persist a course outline using existing services."""

    if course_name is not None and (
        not isinstance(course_name, str) or not course_name.strip()
    ):
        raise CourseWorkflowError("Course name cannot be empty.")
    if platform_name is not None and (
        not isinstance(platform_name, str) or not platform_name.strip()
    ):
        raise CourseWorkflowError("Platform name cannot be empty.")

    canonical_url = course_url_from_entry_url(course_url) or course_url
    if not validate_course_url(canonical_url):
        raise CourseDiscoveryError(
            "Enter a secure Coursera course URL ending in /learn/<course-slug>."
        )
    if page is not None:
        manifest = discover_course_outline(page, canonical_url)
    elif require_existing_browser:
        manifest = discover_course_with_edge(
            canonical_url,
            require_existing_browser=True,
        )
    else:
        manifest = discover_course_with_edge(canonical_url)
    if manifest is None:
        raise CourseDiscoveryError(
            "Could not connect to the authenticated Edge session. Open Edge, "
            "sign in to Coursera, and retry."
        )
    _validate_discovered_outline(manifest)
    if course_name is not None:
        manifest["course_title"] = course_name.strip()
    if platform_name is not None:
        manifest["platform"] = platform_name.strip()
    manifest_path = save_course_manifest(manifest)
    return manifest, Path(manifest_path)


def _load_manifest(manifest_path):
    path = Path(manifest_path)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise CourseWorkflowError(
            f"Unable to read saved course manifest {path}: {error}"
        ) from error
    return _validate_manifest(manifest)


def _extract_and_export(
    manifest,
    manifest_path,
    operation,
    progress_callback,
):
    _emit(
        progress_callback,
        "stage",
        stage="extraction",
        course_title=manifest["course_title"],
    )
    extraction_report = {}
    extraction_error = ""
    try:
        extraction_report = extract_pending_readings_with_edge(
            manifest_path,
            progress_callback=progress_callback,
        )
    except (ReadingPilotError, OSError, ValueError) as error:
        extraction_error = str(error)
        _emit(
            progress_callback,
            "extraction_error",
            error=extraction_error,
        )

    _emit(
        progress_callback,
        "stage",
        stage="export",
        course_title=manifest["course_title"],
    )
    export_result = export_course(
        Path(manifest_path).parent,
        format="both",
    )
    result = CourseWorkflowResult(
        operation=operation,
        manifest_path=Path(manifest_path),
        manifest=manifest,
        extraction_report=extraction_report,
        extraction_error=extraction_error,
        export_result=export_result,
    )
    _emit(
        progress_callback,
        "complete",
        course_title=manifest["course_title"],
        extraction_error=extraction_error,
        export_status=export_result.status,
    )
    return result


def run_course_workflow(course_url, progress_callback=None):
    """Discover a course, extract its pending Readings, and export both formats."""

    _emit(progress_callback, "stage", stage="discovery")
    manifest, manifest_path = discover_and_save_course_manifest(course_url)
    _emit(
        progress_callback,
        "discovery_complete",
        manifest=manifest,
        manifest_path=manifest_path,
    )
    return _extract_and_export(
        manifest,
        manifest_path,
        "new",
        progress_callback,
    )


def resume_course_workflow(manifest_path, progress_callback=None):
    """Resume pending Reading extraction from a saved course manifest."""

    manifest_path = Path(manifest_path).resolve()
    if not manifest_path.is_file():
        raise CourseWorkflowError(
            f"Saved course manifest does not exist: {manifest_path}"
        )
    manifest = _load_manifest(manifest_path)
    return _extract_and_export(
        manifest,
        manifest_path,
        "resume",
        progress_callback,
    )
