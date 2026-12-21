from app.browser.session import start_browser_session
from app.extractor.url_session import start_url_extraction
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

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
    table.add_row("3", "Return to Main Menu")

    console.print(table)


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

            elif extraction_choice != "3":
                console.print(
                    "[bold red]Invalid option. Try again.[/bold red]"
                )

        elif choice == "2":
            console.print(
                "[yellow]Course listing will be implemented "
                "in a later milestone.[/yellow]"
            )

        elif choice == "3":
            console.print(
                "[yellow]Document export will be implemented "
                "in Milestone 5.[/yellow]"
            )

        elif choice == "4":
            show_settings()

        elif choice == "5":
            console.print(
                "[bold green]Thank you for using Course Extractor![/bold green]"
            )
            break

        else:
            console.print(
                "[bold red]Invalid option. Try again.[/bold red]"
            )