
from rich.console import Console
from rich.panel import Panel

from app.extractor.url_extractor import (
    extract_from_url,
    validate_url
)
from app.extractor.course_discovery import course_url_from_entry_url
from app.extractor.image_assets import fetch_public_image
from app.organizer.course_manager import save_lesson

console = Console()


def start_url_extraction():

    console.print(
        Panel(
            "[bold cyan]DIRECT URL EXTRACTION[/bold cyan]\n"
            "Extract content from publicly accessible webpages.",
            border_style="cyan"
        )
    )

    course_name = console.input(
        "\n[bold cyan]Enter the course name: [/bold cyan]"
    ).strip()

    if not course_name:
        console.print("[red]Course name cannot be empty.[/red]")
        return

    url = console.input(
        "\n[bold cyan]Paste the lesson URL: [/bold cyan]"
    ).strip()

    if not validate_url(url):
        console.print("[red]Invalid webpage URL.[/red]")
        return

    course_url = course_url_from_entry_url(url)
    if course_url:
        console.print(
            "Coursera course page detected; routing to Reading-First course discovery.",
            style="cyan",
            markup=False,
        )
        from app.cli.commands import start_reading_first_discovery

        start_reading_first_discovery(course_url)
        return

    console.print("\n[cyan]Retrieving webpage...[/cyan]")

    try:
        lesson = extract_from_url(url)
        redirected_course_url = course_url_from_entry_url(lesson.get("url"))
        if redirected_course_url:
            console.print(
                "This URL redirected to a Coursera course page; routing to "
                "Reading-First course discovery.",
                style="cyan",
                markup=False,
            )
            from app.cli.commands import start_reading_first_discovery

            start_reading_first_discovery(redirected_course_url)
            return

        console.print(
            Panel(
                f"[bold]Title:[/bold] {lesson['title']}\n"
                f"[bold]Words:[/bold] {lesson['word_count']}\n"
                f"[bold]Content blocks:[/bold] {len(lesson['blocks'])}",
                title="Content Preview",
                border_style="cyan"
            )
        )

        confirmation = console.input(
            "\nSave this lesson? (y/n): "
        ).strip().lower()

        if confirmation != "y":
            console.print("[yellow]Lesson not saved.[/yellow]")
            return

        result = save_lesson(
            course_name,
            lesson,
            image_fetcher=fetch_public_image,
        )

        for image_error in result.get("image_errors", []):
            console.print(
                f"Image not saved: {image_error}",
                style="yellow",
                markup=False,
            )

        if result["status"] == "saved":
            console.print(
                Panel(
                    f"[bold green]Lesson saved successfully![/bold green]\n\n"
                    f"File: {result['path']}",
                    title="Extraction Complete",
                    border_style="green"
                )
            )

        elif result["status"] == "duplicate":
            console.print(
                f"[yellow]Duplicate lesson detected: {result['path']}[/yellow]"
            )

    except Exception as error:
        console.print(
            Panel(
                f"[bold red]Extraction failed.[/bold red]\n\n{error}",
                border_style="red"
            )
        )
