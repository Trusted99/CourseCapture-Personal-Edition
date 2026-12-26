from collections import Counter
import json
from pathlib import Path

from app.browser.session import (
    edge_cdp_is_available,
    extract_additional_materials_with_edge,
    extract_pending_readings_with_edge,
    start_browser_session,
)
from app.exporter.document_processor import load_course
from app.exporter.export_manager import export_course, export_lesson
from app.core.config import get_project_path
from app.extractor.course_discovery import (
    CourseDiscoveryError,
    validate_course_url,
)
from app.extractor.additional_materials import (
    ADDITIONAL_TYPES,
    SUPPORTED_ADDITIONAL_TYPES,
    AdditionalMaterialError,
    additional_type_counts,
)
from app.extractor.reading_pilot import ReadingPilotError
from app.extractor.url_extractor import validate_url as validate_public_url
from app.extractor.url_session import start_url_extraction
from app.workflow.course_workflow import (
    CourseWorkflowError,
    discover_and_save_course_manifest,
    resume_course_workflow,
    run_course_workflow,
)
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from app.core.config import load_config

console = Console()

def display_banner():
    console.print(
        Panel(
            "[bold cyan]COURSE EXTRACTOR[/bold cyan]\n"
            "[white]Online Learning Content Extraction System[/white]\n"
            "[dim]Version 1.0.0[/dim]",
            border_style="cyan",
            expand=False
        )
    )

def display_menu():
    table = Table(
        title="Main Menu",
        border_style="cyan"
    )

    table.add_column("Option", style="bold cyan")
    table.add_column("Action", style="white")
    table.add_column("Description", style="dim")

    table.add_row("1", "Add New Course", "Discover and save a course outline")
    table.add_row("2", "My Courses", "Manage saved courses and study notes")
    table.add_row("3", "Settings", "View application configuration")
    table.add_row("4", "Exit", "Close the application")

    console.print(table)


def display_extraction_menu():
    table = Table(
        title="New Course",
        border_style="cyan"
    )

    table.add_column("Option", style="bold cyan")
    table.add_column("Extraction Method", style="white")

    table.add_row("1", "Direct URL Extraction")
    table.add_row("2", "Authenticated Edge Browser Extraction")
    table.add_row("3", "Reading-First Course Discovery")
    table.add_row("4", "Bulk Reading Extraction")
    table.add_row("5", "Return to Main Menu")

    console.print(table)


def _display_course_discovery(manifest, manifest_path):
    counts = Counter(
        item.get("type", "unknown")
        for module in manifest["modules"]
        for item in module["items"]
    )
    items = sum(counts.values())
    readings = counts.get("reading", 0)
    summary = [
        f"Course: {manifest['course_title']}",
        f"Modules discovered: {len(manifest['modules'])}",
        f"Total learning items: {items}",
        f"Reading lessons: {readings}",
        f"Video lessons: {counts.get('video', 0)}",
        f"Assignments: {counts.get('assignment', 0)}",
        f"Quizzes: {counts.get('quiz', 0)}",
        f"Practice exercises: {counts.get('practice_exercise', 0)}",
        "Other / unknown: "
        f"{counts.get('other', 0) + counts.get('unknown', 0)}",
        "Reading extraction: " + ("Ready" if readings else "No Reading lessons found"),
        "Course manifest saved successfully:",
        str(manifest_path),
    ]
    console.print(
        Panel(
            Text("\n".join(summary)),
            title="COURSE DISCOVERY COMPLETE",
            border_style="green",
        )
    )

    structure = Table(title="Discovered Course Structure", border_style="cyan")
    structure.add_column("Order", style="bold cyan")
    structure.add_column("Module / Learning item", style="white")
    structure.add_column("Type", style="yellow")
    structure.add_column("Completion", style="dim")
    structure.add_column("Discovery status", style="dim")
    for module in manifest["modules"]:
        if not module["items"]:
            structure.add_row(
                str(module["module_order"]),
                Text(module["module_title"]),
                "—",
                "—",
                "No visible items",
            )
            continue
        for item in module["items"]:
            structure.add_row(
                f"{module['module_order']}.{item['item_order']}",
                Text(f"{module['module_title']} — {item['title']}"),
                item["type"],
                item["completion_status"],
                item["status"],
            )
    console.print(structure)
    for warning in manifest.get("warnings", []):
        console.print(f"Warning: {warning}", markup=False, style="yellow")


def start_reading_first_discovery(course_url=None, page=None):
    if course_url is None:
        course_url = console.input(
            "\n[bold cyan]Enter a Coursera course URL:[/bold cyan] "
        ).strip()
    console.print("[cyan]Discovering the accessible course outline in Edge...[/cyan]")
    try:
        manifest, manifest_path = discover_and_save_course_manifest(
            course_url,
            page=page,
        )
        _display_course_discovery(manifest, manifest_path)
    except (CourseDiscoveryError, OSError, ValueError) as error:
        console.print(
            f"Course discovery failed: {error}",
            style="red",
            markup=False,
        )


def _available_course_manifests():
    courses_directory = Path(get_project_path("data", "courses"))
    if not courses_directory.is_dir():
        return []
    return sorted(
        (
            course_directory / "manifest.json"
            for course_directory in courses_directory.iterdir()
            if course_directory.is_dir()
            and (course_directory / "manifest.json").is_file()
        ),
        key=lambda path: (path.parent.name.casefold(), path.parent.name),
    )


def _read_course_manifest(manifest_path):
    with Path(manifest_path).open("r", encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)
    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("course_title"), str)
        or not manifest["course_title"].strip()
        or not isinstance(manifest.get("modules"), list)
    ):
        raise ValueError("Manifest must include a course title and modules list.")
    for module in manifest["modules"]:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise ValueError("Manifest contains an invalid module.")
        if any(not isinstance(item, dict) for item in module["items"]):
            raise ValueError("Manifest contains an invalid learning item.")
    return manifest


def _course_library():
    courses_directory = Path(get_project_path("data", "courses"))
    if not courses_directory.is_dir():
        return [], []

    courses = []
    warnings = []
    for course_directory in sorted(
        (
            path
            for path in courses_directory.iterdir()
            if path.is_dir()
        ),
        key=lambda path: (path.name.casefold(), path.name),
    ):
        manifest_path = course_directory / "manifest.json"
        if not manifest_path.is_file():
            if (course_directory / "lessons").exists():
                warnings.append(
                    f"{course_directory.name}: no manifest.json; "
                    "course omitted from the manifest-based library."
                )
            continue
        try:
            manifest = _read_course_manifest(manifest_path)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
            warnings.append(
                f"{manifest_path}: {error}; course omitted."
            )
            continue

        readings = [
            item
            for module in manifest["modules"]
            for item in module["items"]
            if str(item.get("type", "")).strip().lower() == "reading"
        ]
        extracted = sum(
            str(item.get("status", "")).strip().lower() == "extracted"
            for item in readings
        )
        pending = sum(
            str(item.get("status", "")).strip().lower() == "pending"
            for item in readings
        )
        failed = sum(
            str(item.get("status", "")).strip().lower()
            in {"failed", "error"}
            for item in readings
        )

        exports_directory = course_directory / "exports"
        has_word = any(exports_directory.glob("*.docx"))
        has_pdf = any(exports_directory.glob("*.pdf"))
        if has_word and has_pdf:
            notes_status = "Generated (Word + PDF)"
        elif has_word:
            notes_status = "Partial (Word only)"
        elif has_pdf:
            notes_status = "Partial (PDF only)"
        else:
            notes_status = "Not generated"

        courses.append(
            {
                "directory": course_directory,
                "manifest_path": manifest_path,
                "manifest": manifest,
                "title": manifest["course_title"].strip(),
                "module_count": len(manifest["modules"]),
                "reading_count": len(readings),
                "extracted_count": extracted,
                "pending_count": pending,
                "failed_count": failed,
                "notes_status": notes_status,
            }
        )
    return courses, warnings


def _display_course_library(courses):
    table = Table(title="My Courses", border_style="cyan")
    table.add_column("Option", style="bold cyan")
    table.add_column("Course", style="white")
    table.add_column("Modules", justify="right")
    table.add_column("Readings", justify="right")
    table.add_column("Extracted", justify="right", style="green")
    table.add_column("Pending", justify="right", style="yellow")
    table.add_column("Failed", justify="right", style="red")
    table.add_column("Study notes", style="dim")
    for index, course in enumerate(courses, start=1):
        table.add_row(
            str(index),
            course["title"],
            str(course["module_count"]),
            str(course["reading_count"]),
            str(course["extracted_count"]),
            str(course["pending_count"]),
            str(course["failed_count"]),
            course["notes_status"],
        )
    table.add_row("0", "Back to main menu", "", "", "", "", "", "")
    console.print(table)


def _ordered_modules(manifest):
    return sorted(
        enumerate(manifest["modules"]),
        key=lambda entry: (
            entry[1].get("module_order")
            if isinstance(entry[1].get("module_order"), int)
            else entry[0] + 1,
            entry[0],
        ),
    )


def _ordered_items(module):
    return sorted(
        enumerate(module["items"]),
        key=lambda entry: (
            entry[1].get("item_order")
            if isinstance(entry[1].get("item_order"), int)
            else entry[0] + 1,
            entry[0],
        ),
    )


def _display_course_structure(manifest):
    console.print(
        Panel(
            f"[bold]Course:[/bold] {manifest['course_title']}\n"
            f"[bold]Modules:[/bold] {len(manifest['modules'])}",
            title="Course Structure",
            border_style="cyan",
        )
    )
    for fallback_order, module in _ordered_modules(manifest):
        module_order = module.get("module_order", fallback_order + 1)
        module_title = module.get("module_title") or f"Module {module_order}"
        table = Table(
            title=f"{module_order}. {module_title}",
            border_style="blue",
        )
        table.add_column("Item", style="bold cyan")
        table.add_column("Learning item", style="white")
        table.add_column("Type", style="yellow")
        table.add_column("Status", style="dim")
        if not module["items"]:
            table.add_row("—", "No visible learning items", "—", "—")
        for fallback_item_order, item in _ordered_items(module):
            table.add_row(
                str(item.get("item_order", fallback_item_order + 1)),
                item.get("title") or "Untitled item",
                str(item.get("type") or "unknown"),
                str(item.get("status") or "unknown"),
            )
        console.print(table)


def _display_manifest_extraction_report(manifest):
    readings = [
        (module, item)
        for module in manifest["modules"]
        for item in module["items"]
        if str(item.get("type", "")).strip().lower() == "reading"
    ]
    statuses = Counter(
        str(item.get("status") or "unknown").strip().lower()
        for _, item in readings
    )
    details = [
        f"Course: {manifest['course_title']}",
        f"Reading lessons: {len(readings)}",
        f"Extracted: {statuses.get('extracted', 0)}",
        f"Pending: {statuses.get('pending', 0)}",
        f"Failed status recorded: "
        f"{statuses.get('failed', 0) + statuses.get('error', 0)}",
    ]
    console.print(Panel("\n".join(details), title="Extraction Report"))

    table = Table(title="Reading lesson statuses", border_style="cyan")
    table.add_column("Module", style="dim")
    table.add_column("Lesson", style="white")
    table.add_column("Status", style="yellow")
    for module, item in readings:
        table.add_row(
            module.get("module_title", "Unknown module"),
            item.get("title", "Untitled Reading"),
            item.get("status", "unknown"),
        )
    console.print(table)
    console.print(
        "Individual batch failures are reported during extraction; "
        "the manifest currently retains pending status for retry.",
        style="dim",
        markup=False,
    )


def _generate_course_notes(course_directory):
    try:
        manifest = _read_course_manifest(
            Path(course_directory) / "manifest.json"
        )
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        console.print(
            f"Unable to choose course materials for export: {error}",
            style="red",
            markup=False,
        )
        return

    inclusion_menu = Table(title="Course Document Contents", border_style="cyan")
    inclusion_menu.add_column("Option", style="bold cyan")
    inclusion_menu.add_column("Include", style="white")
    inclusion_menu.add_row("1", "Reading lessons only")
    inclusion_menu.add_row("2", "Reading plus selected additional materials")
    inclusion_menu.add_row("3", "All extracted supported materials")
    inclusion_menu.add_row("0", "Return to previous menu")
    inclusion_menu.add_row("m", "Return to main menu")
    console.print(inclusion_menu)
    inclusion_choice = _prompt_menu_choice(
        "\n[bold cyan]Select document contents:[/bold cyan] ",
        {"1", "2", "3"},
    )
    if inclusion_choice in ("back", "main"):
        return

    if inclusion_choice == "1":
        include_types = {"reading"}
    elif inclusion_choice == "2":
        selected_types = _select_extracted_additional_types(manifest)
        if selected_types is None:
            return
        include_types = {"reading", *selected_types}
    else:
        include_types = {"reading", *SUPPORTED_ADDITIONAL_TYPES}

    output_format = _select_export_format()
    if output_format in ("back", "main"):
        return
    with console.status("Generating course study notes...", spinner="dots"):
        result = export_course(
            course_directory,
            format=output_format,
            include_types=include_types,
        )
    _display_export_report(result)


def _select_extracted_additional_types(manifest):
    extracted_counts = {
        item_type: 0
        for item_type in SUPPORTED_ADDITIONAL_TYPES
    }
    for module in manifest["modules"]:
        for item in module["items"]:
            item_type = str(item.get("type", "")).strip().lower()
            status = str(item.get("status", "")).strip().lower()
            if (
                item_type in extracted_counts
                and status == "extracted"
            ):
                extracted_counts[item_type] += 1

    present_types = [
        item_type
        for item_type in (
            "assignment",
            "practice_exercise",
            "quiz",
        )
        if extracted_counts[item_type]
    ]
    if not present_types:
        console.print(
            "No additional supported materials have been extracted; "
            "Reading lessons will be included.",
            style="yellow",
        )
        return set()

    menu = Table(
        title="Extracted Additional Material Types",
        border_style="cyan",
    )
    menu.add_column("Option", style="bold cyan")
    menu.add_column("Type", style="white")
    menu.add_column("Extracted", justify="right")
    option_types = {}
    for index, item_type in enumerate(present_types, start=1):
        option_types[str(index)] = item_type
        menu.add_row(
            str(index),
            item_type.replace("_", " ").title(),
            str(extracted_counts[item_type]),
        )
    menu.add_row("A", "All extracted supported additional types", "")
    menu.add_row("0", "Return to document contents menu", "")
    console.print(menu)

    allowed_choices = set(option_types)
    while True:
        raw_choice = console.input(
            "\n[bold cyan]Select one or more types "
            "(comma-separated), A for all:[/bold cyan] "
        ).strip().casefold()
        if raw_choice == "0":
            return None
        if raw_choice == "a":
            return set(present_types)
        selections = [value.strip() for value in raw_choice.split(",")]
        if selections and all(
            selection in allowed_choices for selection in selections
        ):
            return {
                option_types[selection]
                for selection in selections
            }
        console.print(
            "Choose listed option numbers separated by commas, A, or 0.",
            style="red",
        )


def _display_additional_material_selection(manifest):
    counts = additional_type_counts(manifest)
    type_order = (
        "assignment",
        "practice_exercise",
        "quiz",
        "other",
        "unknown",
    )
    menu = Table(
        title="Additional Course Materials",
        border_style="cyan",
    )
    menu.add_column("Option", style="bold cyan")
    menu.add_column("Type", style="white")
    menu.add_column("Available", justify="right")
    menu.add_column("Extraction support", style="yellow")
    supported_options = {}
    option_number = 1
    for item_type in type_order:
        count = counts[item_type]
        if not count:
            continue
        supported = item_type in SUPPORTED_ADDITIONAL_TYPES
        option = str(option_number) if supported else "—"
        if supported:
            supported_options[option] = item_type
            option_number += 1
        menu.add_row(
            option,
            item_type.replace("_", " ").title(),
            str(count),
            (
                "Read-only content extraction"
                if supported
                else "Not supported yet"
            ),
        )
    if supported_options:
        menu.add_row("A", "Select all supported additional types", "", "")
    menu.add_row("0", "Return to course details", "", "")
    console.print(menu)
    console.print(
        "Supported extraction reads visible lesson content only. It does not "
        "answer questions, interact with controls, or submit activities.",
        style="dim",
        markup=False,
    )
    unsupported_present = [
        item_type
        for item_type in ("other", "unknown")
        if counts[item_type]
    ]
    if unsupported_present:
        console.print(
            "Not extracted: "
            + ", ".join(item_type.title() for item_type in unsupported_present)
            + ". Their lesson pages may require a type-specific extractor.",
            style="yellow",
            markup=False,
        )
    return supported_options


def _display_additional_material_progress(event):
    item = event.get("item", {})
    label = (
        f"{item.get('module_title', '')} — "
        f"{item.get('lesson_title', '')}"
    ).strip(" —")
    event_name = event.get("event")
    if event_name == "started":
        console.print(
            f"Additional-material queue: {event.get('total', 0)} item(s).",
            style="cyan",
        )
    elif event_name == "processing":
        console.print(
            f"Progress {event['position']}/{event['total']}: {label}",
            style="cyan",
        )
    elif event_name == "succeeded":
        console.print(
            f"Extracted {label}: {event['saved_path']}",
            style="green",
        )
    elif event_name == "reused":
        console.print(
            f"Reused saved material {label}: {event['saved_path']}",
            style="blue",
        )
    elif event_name == "failed":
        console.print(
            f"Failed {label}: {event['error']}",
            style="red",
        )
    elif event_name == "authentication_expired":
        console.print(
            "Coursera authentication expired. Sign in again in Edge and "
            "resume this extraction.",
            style="bold red",
        )


def _display_additional_material_report(report):
    details = [
        f"Course: {report['course_title']}",
        "Selected types: "
        + ", ".join(
            item_type.replace("_", " ").title()
            for item_type in report["selected_types"]
        ),
        f"Successful extractions: {len(report['successful_extractions'])}",
        f"Reused saved materials: {len(report['reused_saved_lessons'])}",
        f"Already extracted: {len(report['already_extracted'])}",
        f"Failures: {len(report['failures'])}",
        f"Still pending: {len(report['pending'])}",
    ]
    console.print(
        Panel(
            Text("\n".join(details)),
            title=(
                "ADDITIONAL EXTRACTION PAUSED"
                if report["paused_for_authentication"]
                else "ADDITIONAL EXTRACTION COMPLETE"
            ),
            border_style=(
                "yellow" if report["paused_for_authentication"] else "green"
            ),
        )
    )
    for item in report["failures"]:
        console.print(
            f"  {item['module_title']} — {item['lesson_title']}: "
            f"{item['error']}",
            style="red",
            markup=False,
        )
    for item in (
        report["successful_extractions"] + report["reused_saved_lessons"]
    ):
        for image_error in item.get("image_errors", []):
            console.print(
                f"Image asset warning for {item['lesson_title']}: "
                f"{image_error}",
                style="yellow",
                markup=False,
            )
    if report["pending"]:
        console.print(
            "Unfinished items remain pending and can be resumed later.",
            style="yellow",
            markup=False,
        )


def _extract_course_additional_materials(course):
    try:
        manifest = _read_course_manifest(course["manifest_path"])
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
        console.print(
            f"Unable to read course manifest: {error}",
            style="red",
            markup=False,
        )
        return

    counts = additional_type_counts(manifest)
    if not any(counts.values()):
        console.print(
            "This course has no Assignment, Practice Exercise, Quiz, Other, "
            "or Unknown items.",
            style="yellow",
        )
        return

    supported_options = _display_additional_material_selection(manifest)
    if not supported_options:
        console.print(
            "No additional material types in this course are currently "
            "supported for extraction.",
            style="yellow",
        )
        return

    while True:
        raw_choice = console.input(
            "\n[bold cyan]Select types (comma-separated), A for all, "
            "or 0 to return:[/bold cyan] "
        ).strip().casefold()
        if raw_choice in ("0", "back"):
            return
        if raw_choice == "a":
            selected_types = set(supported_options.values())
            break
        selections = [value.strip() for value in raw_choice.split(",")]
        if selections and all(
            selection in set(supported_options) for selection in selections
        ):
            selected_types = {
                supported_options[selection]
                for selection in selections
            }
            break
        console.print(
            "Choose listed option numbers separated by commas, A, or 0.",
            style="red",
        )

    console.print(
        "Extracting selected materials in course order without interacting "
        "with assessments...",
        style="cyan",
    )
    try:
        report = extract_additional_materials_with_edge(
            course["manifest_path"],
            selected_types,
            progress_callback=_display_additional_material_progress,
        )
    except (AdditionalMaterialError, OSError, ValueError) as error:
        console.print(
            f"Additional-material extraction could not start: {error}",
            style="red",
            markup=False,
        )
        return
    _display_additional_material_report(report)


def _extract_course_readings(course):
    manifest_path = course["manifest_path"]
    while True:
        table = Table(title="Extract Lessons", border_style="cyan")
        table.add_column("Option", style="bold cyan")
        table.add_column("Action", style="white")
        table.add_row("1", "Extract pending Reading lessons")
        table.add_row("2", "Direct single-lesson URL extraction")
        table.add_row("0", "Back to course details")
        console.print(table)
        choice = _prompt_menu_choice(
            "\n[bold cyan]Select an extraction action:[/bold cyan] ",
            {"1", "2"},
        )
        if choice in ("back", "main"):
            return
        if choice == "2":
            start_url_extraction()
            return

        console.print(
            "[cyan]Extracting pending Reading lessons in course order...[/cyan]"
        )
        try:
            report = extract_pending_readings_with_edge(
                manifest_path,
                progress_callback=_display_bulk_reading_progress,
            )
            _display_bulk_reading_report(report)
        except (ReadingPilotError, OSError, ValueError) as error:
            console.print(
                f"Reading extraction could not start: {error}",
                style="red",
                markup=False,
            )

        generate = console.input(
            "Generate study notes from currently extracted lessons now? (y/n): "
        ).strip().lower()
        if generate == "y":
            _generate_course_notes(course["directory"])
        return


def _display_course_details_menu(course):
    table = Table(
        title=f"Course: {course['title']}",
        border_style="cyan",
    )
    table.add_column("Option", style="bold cyan")
    table.add_column("Action", style="white")
    table.add_row("1", "View Course Structure")
    table.add_row("2", "Extract Reading Lessons")
    table.add_row("3", "Extract Additional Materials")
    table.add_row("4", "Generate Study Notes")
    table.add_row("5", "View Extraction Report")
    table.add_row("6", "Back to My Courses")
    console.print(table)


def _course_details(course):
    while True:
        try:
            manifest = _read_course_manifest(course["manifest_path"])
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as error:
            console.print(
                f"Unable to read this course manifest: {error}",
                style="red",
                markup=False,
            )
            return

        _display_course_details_menu(course)
        choice = _prompt_menu_choice(
            "\n[bold cyan]Select a course action:[/bold cyan] ",
            {"1", "2", "3", "4", "5", "6"},
        )
        if choice in ("back", "main", "6"):
            return
        if choice == "1":
            _display_course_structure(manifest)
        elif choice == "2":
            _extract_course_readings(course)
        elif choice == "3":
            _extract_course_additional_materials(course)
        elif choice == "4":
            _generate_course_notes(course["directory"])
        elif choice == "5":
            _display_manifest_extraction_report(manifest)


def my_courses(selected_course_directory=None):
    courses, warnings = _course_library()
    for warning in warnings:
        console.print(f"Warning: {warning}", style="yellow", markup=False)
    if not courses:
        console.print(
            "[yellow]No valid saved course manifests were found.[/yellow]"
        )
        return

    _display_course_library(courses)
    if selected_course_directory is not None:
        selected_path = Path(selected_course_directory).resolve()
        selected = next(
            (
                course
                for course in courses
                if course["directory"].resolve() == selected_path
            ),
            None,
        )
        if selected is None:
            console.print(
                "[yellow]The newly added course is not available in the "
                "course library.[/yellow]"
            )
            return
        _course_details(selected)
        return

    choice = _prompt_menu_choice(
        "\n[bold cyan]Select a course:[/bold cyan] ",
        {str(index) for index in range(1, len(courses) + 1)},
    )
    if choice in ("back", "main"):
        return
    _course_details(courses[int(choice) - 1])


def add_new_course(course_url=None):
    course_name = console.input(
        "\n[bold cyan]Enter the course name:[/bold cyan] "
    ).strip()
    if not course_name:
        console.print("Course name cannot be empty.", style="red", markup=False)
        return None

    access_methods = Table(title="Course Access Method", border_style="cyan")
    access_methods.add_column("Option", style="bold cyan")
    access_methods.add_column("Method", style="white")
    access_methods.add_row("A", "Authenticated Microsoft Edge browser")
    access_methods.add_row("B", "Public LMS / course URL")
    console.print(access_methods)
    access_method = console.input(
        "\n[bold cyan]Select access method (A/B):[/bold cyan] "
    ).strip().casefold()

    if access_method in {"b", "2"}:
        platform_name = console.input(
            "\n[bold cyan]Enter the LMS/platform name:[/bold cyan] "
        ).strip()
        public_url = console.input(
            "\n[bold cyan]Enter the public course page URL:[/bold cyan] "
        ).strip()
        if not validate_public_url(public_url):
            console.print(
                "Invalid public course URL. Enter a valid HTTP or HTTPS URL.",
                style="red",
                markup=False,
            )
            return None
        if not platform_name:
            console.print("LMS/platform name cannot be empty.", style="red")
            return None
        console.print(
            f"Public course discovery is not currently supported for "
            f"{platform_name}. The existing public URL extractor handles "
            "individual lesson pages, not course manifests or bulk Reading "
            "discovery. No course was saved or extracted.",
            style="yellow",
            markup=False,
        )
        return None

    if access_method not in {"a", "1"}:
        console.print(
            "Select A for authenticated Edge or B for a public course URL.",
            style="red",
            markup=False,
        )
        return None

    platform_name = (
        console.input(
            "\n[bold cyan]LMS/platform name [Coursera]:[/bold cyan] "
        ).strip()
        or "Coursera"
    )
    if platform_name.casefold() != "coursera":
        console.print(
            f"Authenticated course discovery is not supported for "
            f"{platform_name}. Coursera is the only supported course "
            "discovery platform.",
            style="yellow",
            markup=False,
        )
        return None

    if course_url is None:
        course_url = console.input(
            "\n[bold cyan]Enter the Coursera course URL:[/bold cyan] "
        ).strip()
    if not validate_course_url(course_url):
        console.print(
            "Invalid course URL. Enter a secure Coursera course URL such as "
            "https://www.coursera.org/learn/course-name.",
            style="red",
            markup=False,
        )
        return None

    try:
        browser_available = edge_cdp_is_available()
    except (TypeError, ValueError) as error:
        console.print(
            f"Could not check the configured Edge connection: {error}",
            style="red",
            markup=False,
        )
        return None
    if not browser_available:
        console.print(
            "No existing Microsoft Edge CDP session is available. Start the "
            "Course Extractor Edge session and sign in to Coursera before "
            "continuing. This workflow will not launch another browser.",
            style="yellow",
            markup=False,
        )
        return None

    console.print("[cyan]Discovering the course structure in Edge...[/cyan]")
    try:
        manifest, manifest_path = discover_and_save_course_manifest(
            course_url,
            course_name=course_name,
            platform_name=platform_name,
            require_existing_browser=True,
        )
    except (CourseDiscoveryError, OSError, TypeError, ValueError) as error:
        console.print(
            f"Course discovery failed: {error}",
            style="red",
            markup=False,
        )
        if "sign in" in str(error).casefold() or "authenticated" in str(error).casefold():
            console.print(
                "Sign in to Coursera in the connected Edge session, then retry.",
                style="yellow",
                markup=False,
            )
        return None

    _display_course_discovery(manifest, manifest_path)
    counts = Counter(
        item.get("type", "unknown")
        for module in manifest["modules"]
        for item in module["items"]
    )
    type_counts = Table(title="Learning Items by Type", border_style="cyan")
    type_counts.add_column("Type", style="white")
    type_counts.add_column("Count", justify="right", style="yellow")
    for item_type, count in sorted(counts.items()):
        type_counts.add_row(item_type.replace("_", " ").title(), str(count))
    console.print(type_counts)
    console.print(
        Panel(
            f"[bold]Course:[/bold] {manifest['course_title']}\n"
            f"[bold]Platform:[/bold] {manifest.get('platform', platform_name)}\n"
            f"[bold]Manifest:[/bold] {manifest_path}",
            title="Course Ready for Reading Extraction",
            border_style="cyan",
        )
    )

    console.print(
        "[cyan]Starting sequential extraction of pending Reading lessons...[/cyan]"
    )
    try:
        extraction_report = extract_pending_readings_with_edge(
            manifest_path,
            progress_callback=_display_bulk_reading_progress,
        )
        _display_bulk_reading_report(extraction_report)
    except (ReadingPilotError, OSError, ValueError) as error:
        console.print(
            f"Reading extraction could not complete: {error}",
            style="red",
            markup=False,
        )

    console.print(
        "[cyan]Choose whether to generate course study documents.[/cyan]"
    )
    _generate_course_notes(Path(manifest_path).parent)
    return Path(manifest_path).parent


def _display_manifest_selection(manifests):
    table = Table(title="Courses with Saved Manifests", border_style="cyan")
    table.add_column("Option", style="bold cyan")
    table.add_column("Course", style="white")
    for index, manifest_path in enumerate(manifests, start=1):
        table.add_row(
            str(index),
            manifest_path.parent.name.replace("-", " ").title(),
        )
    table.add_row("0", "Return to main menu")
    console.print(table)


def _display_bulk_reading_progress(event):
    name = event.get("event")
    item = event.get("item", {})
    label = (
        f"{item.get('module_title', '')} — "
        f"{item.get('lesson_title', '')}"
    ).strip(" —")

    if name == "started":
        console.print(
            Text(
                f"Reading extraction queue: {event['total']} pending lesson(s).",
                style="cyan",
            )
        )
    elif name == "processing":
        message = (
            f"Progress {event['position']}/{event['total']}: {label}"
        )
        console.print(Text(message, style="cyan"))
    elif name == "succeeded":
        console.print(
            Text(
                f"Extracted {label}: {event['saved_path']}",
                style="green",
            )
        )
    elif name == "reused":
        console.print(
            Text(
                f"Already saved {label}: {event['saved_path']}",
                style="blue",
            )
        )
    elif name == "failed":
        console.print(
            Text(f"Failed {label}: {event['error']}", style="red")
        )
    elif name == "authentication_expired":
        console.print(
            Text(
                "Authentication expired. Restore the authenticated Edge "
                "session, then rerun to resume pending lessons.",
                style="bold red",
            )
        )


def _display_bulk_reading_report(report):
    title = (
        "BULK READING EXTRACTION PAUSED"
        if report["paused_for_authentication"]
        else "BULK READING EXTRACTION COMPLETE"
    )
    details = [
        f"Course: {report['course_title']}",
        f"Total Reading lessons: {report['total_readings']}",
        f"Pending at start: {report['pending_at_start']}",
        f"Successful extractions: {len(report['successful_extractions'])}",
        f"Reused saved lessons: {len(report['reused_saved_lessons'])}",
        f"Already extracted: {len(report['already_extracted'])}",
        f"Failures: {len(report['failures'])}",
        f"Still pending: {len(report['pending'])}",
    ]
    console.print(
        Panel(
            Text("\n".join(details)),
            title=title,
            border_style="yellow" if report["paused_for_authentication"] else "green",
        )
    )

    if report["already_extracted"]:
        console.print("[bold]Already-extracted Reading lessons:[/bold]")
        for item in report["already_extracted"]:
            console.print(
                Text(
                    f"  {item['module_title']} — {item['lesson_title']}",
                    style="dim",
                )
            )
    if report["failures"]:
        console.print("[bold red]Failed Reading lessons:[/bold red]")
        for item in report["failures"]:
            console.print(
                Text(
                    f"  {item['module_title']} — {item['lesson_title']}: "
                    f"{item['error']}",
                    style="red",
                )
            )
    if report["pending"]:
        console.print("[bold yellow]Lessons still pending:[/bold yellow]")
        for item in report["pending"]:
            console.print(
                Text(
                    f"  {item['module_title']} — {item['lesson_title']}",
                    style="yellow",
                )
            )
    if report["non_reading_statuses"]:
        table = Table(
            title="Non-Reading items skipped (manifest statuses)",
            border_style="cyan",
        )
        table.add_column("Type", style="white")
        table.add_column("Status", style="yellow")
        table.add_column("Count", justify="right", style="dim")
        for entry in report["non_reading_statuses"]:
            table.add_row(
                entry["type"],
                entry["status"],
                str(entry["count"]),
            )
        console.print(table)
    if report["paused_for_authentication"]:
        console.print(
            "Sign in to Coursera in the existing Edge session and rerun this "
            "operation. Pending lessons were left unchanged.",
            style="yellow",
            markup=False,
        )


def _display_course_workflow_progress(event):
    event_name = event.get("event")
    if event_name == "stage":
        messages = {
            "discovery": "Stage 1/3: Discovering the course outline...",
            "extraction": "Stage 2/3: Extracting pending Reading lessons...",
            "export": "Stage 3/3: Generating Word and PDF course notes...",
        }
        message = messages.get(event.get("stage"))
        if message:
            console.print(Text(message, style="bold cyan"))
        return

    if event_name == "discovery_complete":
        manifest = event["manifest"]
        counts = Counter(
            item.get("type", "unknown")
            for module in manifest["modules"]
            for item in module["items"]
        )
        console.print(
            Text(
                f"Discovered {len(manifest['modules'])} modules and "
                f"{sum(counts.values())} learning items "
                f"({counts.get('reading', 0)} Readings).",
                style="green",
            )
        )
        console.print(
            Text(f"Manifest saved: {event['manifest_path']}", style="dim")
        )
        return

    if event_name == "extraction_error":
        console.print(
            Text(
                "Reading extraction could not start: "
                f"{event['error']}. Restore the authenticated Edge session "
                "and resume this course.",
                style="bold red",
            )
        )
        return

    _display_bulk_reading_progress(event)


def _display_course_workflow_report(result):
    extraction = result.extraction_report
    if extraction:
        readings_discovered = extraction.get("total_readings", 0)
        newly_extracted = len(extraction.get("successful_extractions", []))
        reused = len(extraction.get("reused_saved_lessons", []))
        already_extracted = len(extraction.get("already_extracted", []))
        failures = len(extraction.get("failures", []))
        pending = len(extraction.get("pending", []))
        skipped = sum(
            item.get("count", 0)
            for item in extraction.get("non_reading_statuses", [])
        )
    else:
        items = [
            item
            for module in result.manifest["modules"]
            for item in module["items"]
        ]
        readings = [
            item for item in items if item.get("type") == "reading"
        ]
        readings_discovered = len(readings)
        newly_extracted = reused = failures = 0
        already_extracted = sum(
            item.get("status") == "extracted"
            for item in readings
        )
        pending = sum(item.get("status") == "pending" for item in readings)
        skipped = len(items) - readings_discovered

    details = [
        f"Course: {result.manifest['course_title']}",
        f"Reading lessons discovered: {readings_discovered}",
        f"Newly extracted this run: {newly_extracted}",
        f"Reused saved lessons: {reused}",
        f"Already extracted before this run: {already_extracted}",
        f"Failed Reading lessons: {failures}",
        f"Non-Reading items skipped: {skipped}",
        f"Reading lessons still pending: {pending}",
        f"Manifest: {result.manifest_path}",
    ]
    console.print(
        Panel(
            Text("\n".join(details)),
            title=(
                "COURSE WORKFLOW COMPLETE"
                if result.export_result.success
                else "COURSE WORKFLOW FINISHED WITH WARNINGS"
            ),
            border_style="green" if result.export_result.success else "yellow",
        )
    )
    if extraction and extraction.get("paused_for_authentication"):
        console.print(
            "Authentication expired. Sign in to Coursera in the existing "
            "Edge session, then choose Resume Course Workflow.",
            style="bold yellow",
            markup=False,
        )
    if result.extraction_error:
        console.print(
            "Extraction did not complete: "
            f"{result.extraction_error}. Restore the authenticated Edge "
            "session and resume this course.",
            style="bold red",
            markup=False,
        )
    _display_export_report(result.export_result)


def start_course_workflow(course_url=None):
    if course_url is None:
        course_url = console.input(
            "\n[bold cyan]Paste a Coursera course URL:[/bold cyan] "
        ).strip()
    if not course_url:
        console.print("A course URL is required.", style="red", markup=False)
        return

    try:
        result = run_course_workflow(
            course_url,
            progress_callback=_display_course_workflow_progress,
        )
    except (CourseDiscoveryError, CourseWorkflowError, OSError, TypeError, ValueError) as error:
        console.print(
            f"Course workflow could not start: {error}",
            style="red",
            markup=False,
        )
        return
    _display_course_workflow_report(result)


def start_resume_course_workflow(manifest_path=None):
    if manifest_path is None:
        manifests = _available_course_manifests()
        if not manifests:
            console.print(
                "[yellow]No saved course manifests are available to resume.[/yellow]"
            )
            return
        _display_manifest_selection(manifests)
        choice = _prompt_menu_choice(
            "\n[bold cyan]Select a course to resume:[/bold cyan] ",
            {str(index) for index in range(1, len(manifests) + 1)},
        )
        if choice in ("back", "main"):
            return
        manifest_path = manifests[int(choice) - 1]

    console.print("[cyan]Resuming pending Reading lessons from the saved manifest...[/cyan]")
    try:
        result = resume_course_workflow(
            manifest_path,
            progress_callback=_display_course_workflow_progress,
        )
    except (CourseWorkflowError, ReadingPilotError, OSError, TypeError, ValueError) as error:
        console.print(
            f"Course resume could not start: {error}",
            style="red",
            markup=False,
        )
        return
    _display_course_workflow_report(result)


def start_bulk_reading_extraction(manifest_path=None):
    if manifest_path is None:
        manifests = _available_course_manifests()
        if not manifests:
            console.print(
                "[yellow]No saved course manifests are available.[/yellow]"
            )
            return
        _display_manifest_selection(manifests)
        choice = _prompt_menu_choice(
            "\n[bold cyan]Select a course manifest:[/bold cyan] ",
            {str(index) for index in range(1, len(manifests) + 1)},
        )
        if choice in ("back", "main"):
            return
        manifest_path = manifests[int(choice) - 1]

    console.print(
        "[cyan]Starting sequential Reading extraction from the saved manifest...[/cyan]"
    )
    try:
        report = extract_pending_readings_with_edge(
            manifest_path,
            progress_callback=_display_bulk_reading_progress,
        )
        _display_bulk_reading_report(report)
    except (ReadingPilotError, OSError, ValueError) as error:
        console.print(
            f"Bulk Reading extraction could not start: {error}",
            style="red",
            markup=False,
        )


def show_settings():
    config = load_config()

    console.print(
        Panel(
            f"[bold]Application:[/bold] "
            f"{config['application']['name']}\n"
            f"[bold]Version:[/bold] "
            f"{config['application']['version']}\n"
            f"[bold]Browser:[/bold] "
            f"{config['browser']['default']}\n"
            f"[bold]Guided Mode:[/bold] "
            f"{config['browser']['guided_mode']}\n"
            f"[bold]Export Formats:[/bold] "
            f"{', '.join(config['export']['formats'])}",
            title="Application Settings",
            border_style="green"
        )
    )


def _available_courses():
    courses_directory = Path(get_project_path("data", "courses"))
    if not courses_directory.is_dir():
        return []

    return sorted(
        (
            course_directory
            for course_directory in courses_directory.iterdir()
            if course_directory.is_dir()
            and (course_directory / "lessons").is_dir()
        ),
        key=lambda path: (path.name.casefold(), path.name),
    )


def _prompt_menu_choice(prompt, choices):
    while True:
        choice = console.input(prompt).strip().lower()
        if choice == "0":
            return "back"
        if choice == "m":
            return "main"
        if choice in choices:
            return choice
        console.print("[bold red]Invalid option. Try again.[/bold red]")


def _display_export_report(result, additional_warnings=()):
    format_labels = {
        "word": "Microsoft Word (.docx)",
        "pdf": "PDF (.pdf)",
        "both": "Microsoft Word (.docx) and PDF (.pdf)",
    }
    requested_format = format_labels.get(
        result.requested_format.lower(),
        result.requested_format,
    )
    details = [
        f"[bold]Course:[/bold] {result.course_name}",
    ]
    if result.lesson_name:
        details.append(f"[bold]Lesson:[/bold] {result.lesson_name}")
    details.append(f"[bold]Requested format:[/bold] {requested_format}")
    console.print(Panel("\n".join(details), title="Export report"))

    if result.successful_paths:
        console.print("[bold green]Generated files:[/bold green]")
        for file_format, output_path in result.successful_paths.items():
            label = format_labels.get(file_format, file_format)
            console.print(f"  {label}: {Path(output_path)}")
    else:
        console.print("[yellow]No files were generated.[/yellow]")

    if result.failed_formats:
        console.print("[bold red]Failed formats:[/bold red]")
        for file_format, reason in result.failed_formats.items():
            label = format_labels.get(file_format, file_format)
            console.print(f"  {label}: {reason}")

    warnings = tuple(dict.fromkeys((*result.warnings, *additional_warnings)))
    if warnings:
        console.print("[bold yellow]Warnings:[/bold yellow]")
        for warning in warnings:
            console.print(f"  {warning}")


def _display_course_selection(courses):
    table = Table(title="Available Courses", border_style="cyan")
    table.add_column("Option", style="bold cyan")
    table.add_column("Course", style="white")
    for index, course_directory in enumerate(courses, start=1):
        table.add_row(str(index), course_directory.name.replace("-", " ").title())
    table.add_row("0", "Return to main menu")
    console.print(table)


def _display_lesson_selection(lessons):
    table = Table(title="Available Lessons", border_style="cyan")
    table.add_column("Option", style="bold cyan")
    table.add_column("Lesson", style="white")
    for index, lesson in enumerate(lessons, start=1):
        table.add_row(str(index), lesson.title)
    table.add_row("0", "Return to export scope")
    table.add_row("m", "Return to main menu")
    console.print(table)


def export_notes():
    while True:
        courses = _available_courses()
        if not courses:
            console.print(
                "[yellow]No courses with saved lessons are available to export.[/yellow]"
            )
            return

        _display_course_selection(courses)
        course_choice = _prompt_menu_choice(
            "\n[bold cyan]Select a course:[/bold cyan] ",
            {str(index) for index in range(1, len(courses) + 1)},
        )
        if course_choice in ("back", "main"):
            return
        course_directory = courses[int(course_choice) - 1]

        while True:
            table = Table(title="Export Scope", border_style="cyan")
            table.add_column("Option", style="bold cyan")
            table.add_column("Action", style="white")
            table.add_row("1", "Export an individual lesson")
            table.add_row("2", "Export existing course notes (no extraction)")
            table.add_row("0", "Return to course selection")
            table.add_row("m", "Return to main menu")
            console.print(table)
            scope_choice = _prompt_menu_choice(
                "\n[bold cyan]Select an export scope:[/bold cyan] ",
                {"1", "2"},
            )
            if scope_choice == "main":
                return
            if scope_choice == "back":
                break

            additional_warnings = ()
            if scope_choice == "1":
                course_document = load_course(course_directory)
                lessons = course_document.lessons
                additional_warnings = tuple(
                    f"{warning.source_path}: {warning.message}"
                    for warning in course_document.warnings
                )
                if not lessons:
                    console.print(
                        "[yellow]No valid lessons are available in this course.[/yellow]"
                    )
                    for warning in additional_warnings:
                        console.print(f"  {warning}")
                    continue

                while True:
                    _display_lesson_selection(lessons)
                    lesson_choice = _prompt_menu_choice(
                        "\n[bold cyan]Select a lesson:[/bold cyan] ",
                        {str(index) for index in range(1, len(lessons) + 1)},
                    )
                    if lesson_choice == "main":
                        return
                    if lesson_choice == "back":
                        break
                    selected_lesson = lessons[int(lesson_choice) - 1]

                    while True:
                        format_choice = _select_export_format()
                        if format_choice == "main":
                            return
                        if format_choice == "back":
                            break
                        _run_export(
                            course_directory,
                            selected_lesson.source_path,
                            format_choice,
                            additional_warnings,
                        )
                        return
                    continue
                continue

            while True:
                format_choice = _select_export_format()
                if format_choice == "main":
                    return
                if format_choice == "back":
                    break
                _run_export(course_directory, None, format_choice)
                return


def _select_export_format():
    table = Table(title="Output Format", border_style="cyan")
    table.add_column("Option", style="bold cyan")
    table.add_column("Format", style="white")
    table.add_row("1", "Microsoft Word (.docx)")
    table.add_row("2", "PDF (.pdf)")
    table.add_row("3", "Both Word and PDF")
    table.add_row("0", "Return to previous menu")
    table.add_row("m", "Return to main menu")
    console.print(table)
    choice = _prompt_menu_choice(
        "\n[bold cyan]Select an output format:[/bold cyan] ",
        {"1", "2", "3"},
    )
    return {"1": "word", "2": "pdf", "3": "both"}.get(choice, choice)


def _run_export(course_directory, lesson_path, output_format, warnings=()):
    target = f"lesson in {course_directory.name}" if lesson_path else course_directory.name
    console.print(f"[cyan]Exporting {target}...[/cyan]")
    with console.status("Generating study documents...", spinner="dots"):
        if lesson_path is None:
            result = export_course(course_directory, format=output_format)
        else:
            result = export_lesson(
                course_directory,
                lesson_path,
                format=output_format,
            )
    _display_export_report(result, warnings)


def run_application():

    display_banner()

    while True:

        display_menu()

        choice = console.input(
            "\n[bold cyan]Select an option:[/bold cyan] "
        )

        if choice == "1":
            add_new_course()

        elif choice == "2":
            my_courses()

        elif choice == "3":
            show_settings()

        elif choice == "4":
            console.print(
                "[bold green]Thank you for using Course Extractor![/bold green]"
            )
            break

        else:
            console.print(
                "[bold red]Invalid option. Try again.[/bold red]"
            )