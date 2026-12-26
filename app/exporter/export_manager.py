"""Coordinate lesson processing and document export."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple, Union

from app.core.config import get_project_path
from app.exporter.document_processor import (
    CourseDocument,
    DocumentProcessingError,
    LessonDocument,
    load_course,
    load_course_from_manifest,
    load_lesson_file,
)
from app.exporter.pdf_exporter import (
    export_course_to_pdf,
    export_lesson_to_pdf,
)
from app.exporter.word_exporter import (
    export_course_to_word,
    export_lesson_to_word,
)
from app.organizer.course_manager import create_slug


_FORMAT_EXTENSIONS = {"word": ".docx", "pdf": ".pdf"}


@dataclass(frozen=True)
class ExportResult:
    """Outcome of one export request, including partial successes."""

    target: str
    course_name: str
    lesson_name: Optional[str]
    requested_format: str
    successful_paths: Dict[str, Path]
    failed_formats: Dict[str, str]
    warnings: Tuple[str, ...] = ()

    @property
    def success(self) -> bool:
        """Whether every requested export completed successfully."""

        return bool(self.successful_paths) and not self.failed_formats

    @property
    def status(self) -> str:
        if self.success:
            return "success"
        if self.successful_paths:
            return "partial"
        return "failed"


def _label(value):
    if isinstance(value, os.PathLike):
        return Path(value).name or str(value)
    if isinstance(value, str):
        return value.strip() or "unknown"
    return str(value)


def _parse_format(value):
    if not isinstance(value, str):
        raise ValueError(
            "Export format must be 'word', 'pdf', or 'both'."
        )

    requested = value.strip().lower()
    if requested == "both":
        return requested, ("word", "pdf")
    if requested in _FORMAT_EXTENSIONS:
        return requested, (requested,)
    raise ValueError(
        f"Unsupported export format {value!r}. "
        "Choose 'word', 'pdf', or 'both'."
    )


def _failure_result(
    target,
    course_name,
    lesson_name,
    requested_format,
    formats,
    reason,
    warnings=(),
):
    failure_keys = formats or (requested_format or "format",)
    return ExportResult(
        target=target,
        course_name=course_name,
        lesson_name=lesson_name,
        requested_format=requested_format,
        successful_paths={},
        failed_formats={key: reason for key in failure_keys},
        warnings=tuple(warnings),
    )


def _is_path_input(identifier, raw_path):
    if not isinstance(identifier, str):
        return True
    return (
        raw_path.is_absolute()
        or raw_path.exists()
        or "/" in identifier
        or "\\" in identifier
    )


def _resolve_course_directory(course_identifier):
    if not isinstance(course_identifier, (str, os.PathLike)):
        raise ValueError("Course must be provided as a name or directory path.")

    raw_value = os.fspath(course_identifier)
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError("Course name or directory path cannot be empty.")

    raw_path = Path(raw_value).expanduser()
    if _is_path_input(course_identifier, raw_path):
        course_directory = raw_path.resolve()
    else:
        courses_root = Path(get_project_path("data", "courses")).resolve()
        course_directory = courses_root / create_slug(raw_value)

    if not course_directory.is_dir():
        raise ValueError(f"Course directory does not exist: {course_directory}")

    lessons_directory = course_directory / "lessons"
    if not lessons_directory.is_dir():
        raise ValueError(
            f"Course has no lessons directory: {lessons_directory}"
        )

    return course_directory


def _resolve_lesson_path(course_directory, lesson_identifier):
    if not isinstance(lesson_identifier, (str, os.PathLike)):
        raise ValueError("Lesson must be provided as a name or JSON path.")

    raw_value = os.fspath(lesson_identifier)
    if not isinstance(raw_value, str) or not raw_value.strip():
        raise ValueError("Lesson name or JSON path cannot be empty.")

    lessons_directory = (course_directory / "lessons").resolve()
    raw_path = Path(raw_value).expanduser()

    if raw_path.is_absolute() or "/" in raw_value or "\\" in raw_value:
        candidates = [raw_path.resolve()]
        if not raw_path.is_absolute():
            candidates.append((course_directory / raw_path).resolve())
        lesson_path = next(
            (candidate for candidate in candidates if candidate.is_file()),
            candidates[0],
        )
    else:
        filename = raw_path.name
        exact_name = (
            filename
            if raw_path.suffix.lower() == ".json"
            else f"{filename}.json"
        )
        exact_path = lessons_directory / exact_name
        if exact_path.is_file():
            lesson_path = exact_path
        else:
            lesson_slug = create_slug(raw_path.stem)
            slug_path = lessons_directory / f"{lesson_slug}.json"
            if slug_path.is_file():
                lesson_path = slug_path
            else:
                matches = sorted(
                    path
                    for path in lessons_directory.glob(f"{lesson_slug}_*.json")
                    if path.is_file()
                )
                if len(matches) > 1:
                    raise ValueError(
                        f"Lesson identifier {raw_value!r} matches multiple "
                        "saved versions; provide an exact lesson JSON path "
                        "or filename."
                    )
                if not matches:
                    raise ValueError(
                        f"Lesson was not found in {lessons_directory}: "
                        f"{raw_value}"
                    )
                lesson_path = matches[0].resolve()

    if lesson_path.suffix.lower() != ".json":
        raise ValueError("Lesson source must be a .json file.")
    if not lesson_path.is_file():
        raise ValueError(f"Lesson file does not exist: {lesson_path}")
    try:
        lesson_path.relative_to(lessons_directory)
    except ValueError as error:
        raise ValueError(
            "Lesson path must be inside the selected course's lessons folder."
        ) from error

    return lesson_path


def _format_warnings(processing_warnings):
    return tuple(
        f"{warning.source_path}: {warning.message}"
        for warning in processing_warnings
    )


def _remove_reserved_files(paths):
    errors = []
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as error:
            errors.append(f"{path}: {error}")
    return errors


def _reserve_output_paths(output_directory, base_name, formats):
    output_directory.mkdir(parents=True, exist_ok=True)
    suffix = 1

    while True:
        candidate_name = (
            base_name if suffix == 1 else f"{base_name}_{suffix}"
        )
        paths = {
            file_format: output_directory
            / f"{candidate_name}{_FORMAT_EXTENSIONS[file_format]}"
            for file_format in formats
        }
        reserved = []
        try:
            for path in paths.values():
                with path.open("xb"):
                    pass
                reserved.append(path)
        except FileExistsError:
            cleanup_errors = _remove_reserved_files(reserved)
            if cleanup_errors:
                raise OSError(
                    "Export name collided and reservation cleanup failed: "
                    + "; ".join(cleanup_errors)
                )
            suffix += 1
            continue
        except OSError as error:
            cleanup_errors = _remove_reserved_files(reserved)
            if cleanup_errors:
                raise OSError(
                    f"{error}; reservation cleanup failed: "
                    + "; ".join(cleanup_errors)
                ) from error
            raise

        return paths


def _render_exports(
    document,
    target,
    course_name,
    lesson_name,
    requested_format,
    formats,
    output_directory,
    base_name,
    warnings,
):
    try:
        output_paths = _reserve_output_paths(
            output_directory,
            base_name,
            formats,
        )
    except OSError as error:
        return _failure_result(
            target,
            course_name,
            lesson_name,
            requested_format,
            formats,
            f"Unable to prepare export files: {error}",
            warnings,
        )

    successful_paths = {}
    failed_formats = {}
    renderer_map = (
        {
            "word": export_lesson_to_word,
            "pdf": export_lesson_to_pdf,
        }
        if isinstance(document, LessonDocument)
        else {
            "word": export_course_to_word,
            "pdf": export_course_to_pdf,
        }
    )

    for file_format in formats:
        output_path = output_paths[file_format]
        try:
            if isinstance(document, LessonDocument):
                result_path = renderer_map[file_format](
                    document,
                    output_path,
                    course_title=course_name,
                )
            else:
                result_path = renderer_map[file_format](
                    document,
                    output_path,
                )
            successful_paths[file_format] = Path(result_path)
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            cleanup_errors = _remove_reserved_files([output_path])
            if cleanup_errors:
                reason += "; failed output cleanup: " + "; ".join(
                    cleanup_errors
                )
            failed_formats[file_format] = reason

    return ExportResult(
        target=target,
        course_name=course_name,
        lesson_name=lesson_name,
        requested_format=requested_format,
        successful_paths=successful_paths,
        failed_formats=failed_formats,
        warnings=tuple(warnings),
    )


def export_lesson(
    course_identifier: Union[str, Path],
    lesson_identifier: Union[str, Path],
    format: str = "both",
) -> ExportResult:
    """Process and export one saved lesson to Word, PDF, or both."""

    course_name = _label(course_identifier)
    lesson_name = _label(lesson_identifier)
    try:
        requested_format, formats = _parse_format(format)
    except ValueError as error:
        requested_format = str(format)
        return _failure_result(
            "lesson",
            course_name,
            lesson_name,
            requested_format,
            (),
            str(error),
        )

    try:
        course_directory = _resolve_course_directory(course_identifier)
        lesson_path = _resolve_lesson_path(
            course_directory,
            lesson_identifier,
        )
        lesson = load_lesson_file(
            lesson_path,
            course_directory=course_directory,
        )
    except (DocumentProcessingError, OSError, TypeError, ValueError) as error:
        return _failure_result(
            "lesson",
            course_name,
            lesson_name,
            requested_format,
            formats,
            str(error),
        )

    return _render_exports(
        document=lesson,
        target="lesson",
        course_name=course_directory.name,
        lesson_name=lesson.title,
        requested_format=requested_format,
        formats=formats,
        output_directory=course_directory / "exports" / "lessons",
        base_name=create_slug(lesson.title),
        warnings=_format_warnings(lesson.warnings),
    )


def export_course(
    course_identifier: Union[str, Path],
    format: str = "both",
    include_types=None,
) -> ExportResult:
    """Export selected extracted course materials, defaulting to Readings."""

    course_name = _label(course_identifier)
    try:
        requested_format, formats = _parse_format(format)
    except ValueError as error:
        return _failure_result(
            "course",
            course_name,
            None,
            str(format),
            (),
            str(error),
        )

    try:
        course_directory = _resolve_course_directory(course_identifier)
        manifest_path = course_directory / "manifest.json"
        course = (
            load_course_from_manifest(
                course_directory,
                include_types=include_types,
            )
            if manifest_path.is_file()
            else load_course(course_directory)
        )
    except (DocumentProcessingError, OSError, TypeError, ValueError) as error:
        return _failure_result(
            "course",
            course_name,
            None,
            requested_format,
            formats,
            str(error),
        )

    warnings = _format_warnings(course.warnings)
    if not course.lessons:
        if not (course_directory / "manifest.json").is_file():
            reason = "Course contains no valid lessons to export."
        elif include_types is None or include_types == "reading" or (
            isinstance(include_types, (tuple, list, set, frozenset))
            and {str(value).strip().lower() for value in include_types}
            == {"reading"}
        ):
            reason = (
                "Course manifest contains no successfully extracted Reading "
                "lessons to export."
            )
        else:
            reason = (
                "Course manifest contains no successfully extracted selected "
                "materials to export."
            )
        return _failure_result(
            "course",
            course.title,
            None,
            requested_format,
            formats,
            reason,
            warnings,
        )

    return _render_exports(
        document=course,
        target="course",
        course_name=course.title,
        lesson_name=None,
        requested_format=requested_format,
        formats=formats,
        output_directory=course_directory / "exports",
        base_name=create_slug(course.title),
        warnings=warnings,
    )
