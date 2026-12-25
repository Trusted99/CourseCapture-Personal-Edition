from collections import Counter
from pathlib import Path

from app.browser.session import (
    extract_pending_readings_with_edge,
    start_browser_session,
)
from app.exporter.document_processor import load_course
from app.exporter.export_manager import export_course, export_lesson
from app.core.config import get_project_path
from app.extractor.course_discovery import CourseDiscoveryError
from app.extractor.reading_pilot import ReadingPilotError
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

    table.add_row("1", "New Course", "Start a new extraction project")
    table.add_row("2", "View Courses", "View saved course projects")
    table.add_row("3", "Export Notes", "Generate study documents")
    table.add_row("4", "Settings", "View application configuration")
    table.add_row(
        "6",
        "New Course Workflow",
        "Discover, extract Readings, and export course notes",
    )
    table.add_row(
        "7",
        "Resume Course Workflow",
        "Resume pending Readings and export existing notes",
    )
    table.add_row("5", "Exit", "Close the application")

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
            display_extraction_menu()

            extraction_choice = console.input(
                "\n[bold cyan]Select an option:[/bold cyan] "
            )

            if extraction_choice == "1":
                start_url_extraction()

            elif extraction_choice == "2":
                start_browser_session()

            elif extraction_choice == "3":
                start_reading_first_discovery()

            elif extraction_choice == "4":
                start_bulk_reading_extraction()

            elif extraction_choice not in ("5",):
                console.print(
                    "[bold red]Invalid option. Try again.[/bold red]"
                )

        elif choice == "2":
            console.print(
                "[yellow]Course listing will be implemented "
                "in a later milestone.[/yellow]"
            )

        elif choice == "3":
            export_notes()

        elif choice == "4":
            show_settings()

        elif choice == "5":
            console.print(
                "[bold green]Thank you for using Course Extractor![/bold green]"
            )
            break

        elif choice == "6":
            start_course_workflow()

        elif choice == "7":
            start_resume_course_workflow()

        else:
            console.print(
                "[bold red]Invalid option. Try again.[/bold red]"
            )