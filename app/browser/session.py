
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
    """Connect to an already authenticated Chrome session."""

    console.print(
        Panel(
            "[bold cyan]COURSE EXTRACTOR BROWSER CONNECTION[/bold cyan]\n"
            "Connecting to your existing Chrome session...",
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
                "[green]Connected to Chrome successfully![/green]"
            )

            if not browser.contexts:
                console.print(
                    "[red]No active browser context found.[/red]"
                )
                return

            context = browser.contexts[0]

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
                                "[bold green]Lesson confirmed![/bold green]"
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
                        "[yellow]Continue browsing in Chrome, "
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
                        "[green]Disconnecting from Chrome...[/green]"
                    )
                    break

                else:

                    console.print(
                        "[red]Invalid selection.[/red]"
                    )

            # Disconnect Playwright without intentionally
            # closing your separately launched Chrome browser.

        except Exception as error:

            console.print(
                Panel(
                    f"[bold red]Could not connect to Chrome.[/bold red]\n\n"
                    f"{error}\n\n"
                    "Make sure Chrome is running with remote debugging "
                    "enabled on port 9222.",
                    border_style="red"
                )
            )
