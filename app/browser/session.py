from app.extractor.content import extract_lesson
from app.extractor.image_assets import fetch_authenticated_image
from app.organizer.course_manager import save_lesson
from urllib.parse import urlparse

from playwright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError
)

from app.core.config import get_project_path
from rich.console import Console
from rich.panel import Panel

console = Console()

CDP_URL = "http://127.0.0.1:9222"


def validate_url(url: str) -> bool:
    """Validate a web address."""

    try:
        parsed = urlparse(url)

        return (
            parsed.scheme in ("http", "https")
            and bool(parsed.netloc)
            and not any(char.isspace() for char in url)
        )

    except ValueError:
        return False


def start_browser_session():
    """Connect to an already authenticated Microsoft Edge session."""

    console.print(
        Panel(
            "[bold cyan]COURSE EXTRACTOR BROWSER CONNECTION[/bold cyan]\n"
            "Connecting to your existing Microsoft Edge session...",
            border_style="cyan"
        )
    )

    with sync_playwright() as playwright:

        try:
            browser = playwright.chromium.connect_over_cdp(
                CDP_URL,
                timeout=10000
            )

            console.print(
                "[green]Connected to Microsoft Edge successfully![/green]"
            )

            if not browser.contexts:
                console.print(
                    "[red]No active browser context found.[/red]"
                )
                return

            context = browser.contexts[0]

            course_name = console.input(
                "\n[bold cyan]Enter the course name: [/bold cyan]"
            ).strip()

            if not course_name:
                console.print(
                    "[red]Course name cannot be empty.[/red]"
                )
                return

            pages = context.pages

            page = pages[-1] if pages else context.new_page()

            console.print(
                Panel(
                    f"[bold]Current page:[/bold] {page.title()}\n"
                    f"[bold]URL:[/bold] {page.url}",
                    title="Connected Browser",
                    border_style="green"
                )
            )

            console.print(
                "\n[bold cyan]GUIDED SESSION[/bold cyan]"
            )

            while True:

                console.print("\n1. Inspect current page")
                console.print("2. Enter lesson URL")
                console.print("3. Continue browsing")
                console.print("4. Disconnect")

                choice = console.input(
                    "\n[bold cyan]Select an option: [/bold cyan]"
                ).strip()

                if choice == "1":

                    console.print(
                        Panel(
                            f"[bold]Title:[/bold] {page.title()}\n"
                            f"[bold]URL:[/bold] {page.url}",
                            title="Page Information",
                            border_style="green"
                        )
                    )

                elif choice == "2":

                    lesson_url = console.input(
                        "\n[cyan]Enter lesson URL: [/cyan]"
                    ).strip()

                    if not validate_url(lesson_url):

                        console.print(
                            "[red]Invalid URL.[/red]"
                        )
                        continue

                    try:

                        response = page.goto(
                            lesson_url,
                            wait_until="domcontentloaded",
                            timeout=60000
                        )

                        if response and response.status >= 400:
                            console.print(
                                f"[yellow]HTTP status: {response.status}[/yellow]"
                            )

                        console.print(
                            Panel(
                                f"[bold]Title:[/bold] {page.title()}\n"
                                f"[bold]URL:[/bold] {page.url}",
                                title="Lesson Preview",
                                border_style="green"
                            )
                        )

                        confirmation = console.input(
                            "\nIs this the correct lesson? (y/n): "
                        ).strip().lower()

                        if confirmation == "y":

                            console.print(
                                "\n[cyan]Extracting lesson content...[/cyan]"
                            )

                            try:

                                lesson = extract_lesson(page)

                                def fetch_image(source_url):
                                    return fetch_authenticated_image(
                                        context,
                                        source_url,
                                        page.url,
                                    )

                                result = save_lesson(
                                    course_name,
                                    lesson,
                                    image_fetcher=fetch_image,
                                )

                                for image_error in result.get(
                                    "image_errors",
                                    []
                                ):
                                    console.print(
                                        f"Image not saved: {image_error}",
                                        style="yellow",
                                        markup=False,
                                    )

                                if result["status"] == "saved":

                                    console.print(
                                        Panel(
                                            f"[bold green]Lesson saved successfully![/bold green]\n\n"
                                            f"[bold]Title:[/bold] {lesson['title']}\n"
                                            f"[bold]Words:[/bold] {lesson['word_count']}\n"
                                            f"[bold]Content blocks:[/bold] {len(lesson['blocks'])}\n"
                                            f"[bold]File:[/bold] {result['path']}",
                                            title="Extraction Complete",
                                            border_style="green"
                                        )
                                    )

                                elif result["status"] == "duplicate":

                                    console.print(
                                        Panel(
                                            "[yellow]This lesson's content has already "
                                            "been extracted.[/yellow]\n\n"
                                            f"Existing file: {result['path']}",
                                            title="Duplicate Detected",
                                            border_style="yellow"
                                        )
                                    )

                            except Exception as error:

                                console.print(
                                    Panel(
                                        f"[bold red]Extraction failed.[/bold red]\n\n{error}",
                                        border_style="red"
                                    )
                                )

                        else:

                            console.print(
                                "[yellow]Lesson not confirmed.[/yellow]"
                            )

                    except PlaywrightTimeoutError:

                        console.print(
                            "[yellow]Page loading timed out. "
                            "Check the browser.[/yellow]"
                        )

                    except Exception as error:

                        console.print(
                            f"[red]Navigation error: {error}[/red]"
                        )

                elif choice == "3":

                    console.print(
                        "[yellow]Continue browsing in Microsoft Edge, "
                        "then return here.[/yellow]"
                    )

                    console.input(
                        "Press ENTER when ready..."
                    )

                    pages = context.pages

                    if pages:
                        page = pages[-1]

                elif choice == "4":

                    console.print(
                        "[green]Disconnecting from Microsoft Edge...[/green]"
                    )
                    break

                else:

                    console.print(
                        "[red]Invalid selection.[/red]"
                    )

            # Disconnect Playwright without intentionally
            # closing your separately launched Microsoft Edge browser.

        except Exception as error:

            console.print(
                Panel(
                    f"[bold red]Could not connect to Microsoft Edge.[/bold red]\n\n"
                    f"{error}\n\n"
                    "Make sure Microsoft Edge is running with remote debugging "
                    "enabled on port 9222.",
                    border_style="red"
                )
            )
