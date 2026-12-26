import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from app.extractor.content import extract_lesson
from app.extractor.additional_materials import (
    AdditionalMaterialError,
    extract_additional_materials,
    pending_additional_items,
)
from app.extractor.course_discovery import (
    CourseDiscoveryError,
    course_url_from_entry_url,
    discover_course_outline,
    validate_course_url,
)
from app.extractor.reading_pilot import (
    ReadingPilotError,
    extract_first_pending_reading,
    pending_reading_items,
)
from app.extractor.reading_bulk import (
    extract_pending_readings,
)
from app.extractor.image_assets import fetch_authenticated_image
from app.organizer.course_manager import save_lesson
from urllib.parse import urlparse
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import (
    sync_playwright,
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError
)

from app.core.config import load_config
from rich.console import Console
from rich.panel import Panel

console = Console()

DEFAULT_CDP_PORT = 9222
DEFAULT_STARTUP_TIMEOUT_SECONDS = 25
CDP_CHECK_TIMEOUT_SECONDS = 1
CDP_POLL_INTERVAL_SECONDS = 0.25
INITIAL_BROWSER_URL = "https://www.coursera.org"


class EdgeStartupError(RuntimeError):
    """Raised when Microsoft Edge cannot be started for CDP."""


class BrowserStartupTimeout(TimeoutError):
    """Raised when the CDP endpoint does not appear before the deadline."""


def _browser_settings():
    return load_config().get("browser", {})


def _cdp_endpoint_url(port):
    return f"http://127.0.0.1:{port}"


def _is_cdp_available(endpoint_url, timeout=CDP_CHECK_TIMEOUT_SECONDS):
    """Return whether the local CDP version endpoint responds successfully."""

    try:
        with urlopen(
            f"{endpoint_url}/json/version",
            timeout=timeout,
        ) as response:
            return 200 <= response.status < 300
    except (OSError, URLError, ValueError):
        return False


def _find_edge_executable():
    """Locate a Windows Microsoft Edge installation."""

    if sys.platform != "win32":
        return None

    candidates = []
    for variable in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(variable)
        if root:
            candidates.append(
                os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe")
            )

    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate

    return shutil.which("msedge")


def _edge_profile_directory(configured_path=None):
    if configured_path:
        expanded_path = os.path.expanduser(os.path.expandvars(configured_path))
        return os.path.abspath(expanded_path)

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return os.path.join(
            local_app_data,
            "CourseExtractor",
            "EdgeProfile",
        )

    if sys.platform == "win32":
        return os.path.join(
            os.path.expanduser("~"),
            "AppData",
            "Local",
            "CourseExtractor",
            "EdgeProfile",
        )

    return os.path.join(
        os.path.expanduser("~"),
        ".local",
        "share",
        "CourseExtractor",
        "EdgeProfile",
    )


def _launch_edge(executable, endpoint_url, profile_directory, initial_url):
    port = endpoint_url.rsplit(":", 1)[1]
    os.makedirs(profile_directory, exist_ok=True)
    arguments = [
        executable,
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_directory}",
        initial_url,
    ]
    try:
        return subprocess.Popen(
            arguments,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise EdgeStartupError(f"Microsoft Edge failed to start: {error}") from error


def _wait_for_cdp(endpoint_url, process, timeout, poll_interval=CDP_POLL_INTERVAL_SECONDS):
    deadline = time.monotonic() + timeout

    while True:
        remaining = deadline - time.monotonic()
        if _is_cdp_available(
            endpoint_url,
            timeout=min(CDP_CHECK_TIMEOUT_SECONDS, max(0.1, remaining)),
        ):
            return

        if process.poll() is not None:
            raise EdgeStartupError(
                "Microsoft Edge exited before its debugging endpoint became available."
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BrowserStartupTimeout(
                f"Timed out after {timeout:g} seconds waiting for {endpoint_url}."
            )

        time.sleep(min(poll_interval, remaining))


def _ensure_edge_cdp():
    """Reuse local CDP when available, otherwise launch Edge with its app profile."""

    try:
        settings = _browser_settings()
        port = int(settings.get("cdp_port", DEFAULT_CDP_PORT))
        if not 1 <= port <= 65535:
            raise ValueError("Browser CDP port must be between 1 and 65535.")
        endpoint_url = _cdp_endpoint_url(port)
        console.print("[cyan]Checking Microsoft Edge connection...[/cyan]")

        if _is_cdp_available(endpoint_url):
            console.print("[green]Existing Edge debugging session detected.[/green]")
            return endpoint_url

        executable = _find_edge_executable()
        if not executable:
            console.print(
                "[bold red]Could not locate Microsoft Edge.[/bold red] "
                "Install Edge or add msedge.exe to PATH."
            )
            return False

        profile_directory = _edge_profile_directory(
            settings.get("profile_directory")
        )
        startup_timeout = float(
            settings.get(
                "startup_timeout_seconds",
                DEFAULT_STARTUP_TIMEOUT_SECONDS,
            )
        )
        if startup_timeout <= 0:
            raise ValueError("Browser startup timeout must be greater than zero.")

        initial_url = settings.get("initial_url", INITIAL_BROWSER_URL)
        console.print("[cyan]Launching Microsoft Edge...[/cyan]")
        process = _launch_edge(
            executable,
            endpoint_url,
            profile_directory,
            initial_url,
        )
        console.print("[cyan]Waiting for browser connection...[/cyan]")
        _wait_for_cdp(endpoint_url, process, startup_timeout)
        return endpoint_url
    except BrowserStartupTimeout as error:
        console.print(
            f"[bold red]Browser connection timed out.[/bold red] {error}"
        )
    except EdgeStartupError as error:
        console.print(f"[bold red]Edge failed to start.[/bold red] {error}")
    except (OSError, TypeError, ValueError) as error:
        console.print(
            f"[bold red]Could not prepare Microsoft Edge startup.[/bold red] {error}"
        )
    return False


def _existing_edge_cdp_endpoint():
    settings = _browser_settings()
    port = int(settings.get("cdp_port", DEFAULT_CDP_PORT))
    if not 1 <= port <= 65535:
        raise ValueError("Browser CDP port must be between 1 and 65535.")
    endpoint_url = _cdp_endpoint_url(port)
    return endpoint_url if _is_cdp_available(endpoint_url) else None


def edge_cdp_is_available():
    """Check for an existing CDP endpoint without launching another browser."""

    return _existing_edge_cdp_endpoint() is not None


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


def connect_to_edge(playwright, endpoint_url):
    """Connect Playwright to the existing Edge CDP endpoint."""

    if not endpoint_url:
        return None
    return playwright.chromium.connect_over_cdp(
        endpoint_url,
        timeout=10000,
    )


def discover_course_with_edge(course_url, require_existing_browser=False):
    """Use the existing authenticated Edge session to inspect a course outline."""

    if not validate_course_url(course_url):
        raise CourseDiscoveryError(
            "Enter a secure Coursera course URL ending in /learn/<course-slug>."
        )
    if require_existing_browser:
        endpoint_url = _existing_edge_cdp_endpoint()
        if endpoint_url is None:
            raise CourseDiscoveryError(
                "No existing Microsoft Edge CDP session is available. "
                "Open the authenticated Edge session and retry."
            )
    else:
        endpoint_url = _ensure_edge_cdp()
    if not endpoint_url:
        return None

    try:
        with sync_playwright() as playwright:
            browser = connect_to_edge(playwright, endpoint_url)
            if browser is None:
                raise CourseDiscoveryError(
                    "Could not connect to the existing Edge debugging session."
                )
            if not browser.contexts:
                raise CourseDiscoveryError(
                    "No active Edge browser context was found. Open Coursera in Edge "
                    "and retry."
                )
            context = browser.contexts[0]
            pages = context.pages
            page = pages[-1] if pages else context.new_page()
            return discover_course_outline(page, course_url)
    except CourseDiscoveryError:
        raise
    except PlaywrightError as error:
        raise CourseDiscoveryError(
            f"Could not use the authenticated Edge session: {error}"
        ) from error


def extract_first_pending_reading_with_edge(manifest_path):
    """Extract one pending Reading through the existing authenticated Edge CDP."""

    endpoint_url = _ensure_edge_cdp()
    if not endpoint_url:
        raise ReadingPilotError(
            "Microsoft Edge is unavailable. Open the authenticated Edge session "
            "and retry."
        )

    try:
        with sync_playwright() as playwright:
            browser = connect_to_edge(playwright, endpoint_url)
            if browser is None or not browser.contexts:
                raise ReadingPilotError(
                    "No active Edge browser context was found. Open Coursera in "
                    "Edge and retry."
                )
            context = browser.contexts[0]
            pages = context.pages
            page = pages[-1] if pages else context.new_page()
            return extract_first_pending_reading(
                page,
                manifest_path,
                context,
            )
    except ReadingPilotError:
        raise
    except PlaywrightError as error:
        raise ReadingPilotError(
            f"Could not use the authenticated Edge session: {error}"
        ) from error


def extract_pending_readings_with_edge(manifest_path, progress_callback=None):
    """Extract pending Readings using one connection to the existing Edge session."""

    manifest_path = Path(manifest_path)
    with manifest_path.open("r", encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)
    if not pending_reading_items(manifest):
        return extract_pending_readings(
            None,
            manifest_path,
            None,
            progress_callback=progress_callback,
        )

    endpoint_url = _ensure_edge_cdp()
    if not endpoint_url:
        raise ReadingPilotError(
            "Microsoft Edge is unavailable. Open the authenticated Edge session "
            "and retry."
        )

    try:
        with sync_playwright() as playwright:
            browser = connect_to_edge(playwright, endpoint_url)
            if browser is None or not browser.contexts:
                raise ReadingPilotError(
                    "No active Edge browser context was found. Open Coursera in "
                    "Edge and retry."
                )
            context = browser.contexts[0]
            pages = context.pages
            page = pages[-1] if pages else context.new_page()
            return extract_pending_readings(
                page,
                manifest_path,
                context,
                progress_callback=progress_callback,
            )
    except ReadingPilotError:
        raise
    except PlaywrightError as error:
        raise ReadingPilotError(
            f"Could not use the authenticated Edge session: {error}"
        ) from error


def extract_additional_materials_with_edge(
    manifest_path,
    selected_types,
    progress_callback=None,
):
    """Extract selected additional course items using authenticated Edge."""

    manifest_path = Path(manifest_path)
    with manifest_path.open("r", encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)
    if not pending_additional_items(manifest, selected_types):
        return extract_additional_materials(
            None,
            manifest_path,
            None,
            selected_types,
            progress_callback=progress_callback,
        )

    endpoint_url = _ensure_edge_cdp()
    if not endpoint_url:
        raise AdditionalMaterialError(
            "Microsoft Edge is unavailable. Open the authenticated Edge "
            "session and retry."
        )

    try:
        with sync_playwright() as playwright:
            browser = connect_to_edge(playwright, endpoint_url)
            if browser is None or not browser.contexts:
                raise AdditionalMaterialError(
                    "No active Edge browser context was found. Open the "
                    "authenticated Edge session and retry."
                )
            context = browser.contexts[0]
            pages = context.pages
            page = pages[-1] if pages else context.new_page()
            return extract_additional_materials(
                page,
                manifest_path,
                context,
                selected_types,
                progress_callback=progress_callback,
            )
    except AdditionalMaterialError:
        raise
    except PlaywrightError as error:
        raise AdditionalMaterialError(
            f"Could not use the authenticated Edge session: {error}"
        ) from error


def start_browser_session():
    """Connect to an authenticated Microsoft Edge session over CDP."""

    console.print(
        Panel(
            "[bold cyan]COURSE EXTRACTOR BROWSER CONNECTION[/bold cyan]\n"
            "Preparing your Microsoft Edge session...",
            border_style="cyan"
        )
    )

    endpoint_url = _ensure_edge_cdp()
    if not endpoint_url:
        return

    with sync_playwright() as playwright:

        try:
            browser = connect_to_edge(playwright, endpoint_url)

            console.print(
                "[green]Connected to Microsoft Edge successfully![/green]"
            )
            console.print(
                "[yellow]Please sign in to your course platform if required.[/yellow]"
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

                    course_entry_url = course_url_from_entry_url(lesson_url)
                    if course_entry_url:
                        console.print(
                            "Coursera course page detected; routing to "
                            "Reading-First course discovery.",
                            style="cyan",
                            markup=False,
                        )
                        from app.cli.commands import start_reading_first_discovery

                        start_reading_first_discovery(course_entry_url, page=page)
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

                        redirected_course_url = course_url_from_entry_url(page.url)
                        if redirected_course_url:
                            console.print(
                                "This URL redirected to a Coursera course page; "
                                "routing to Reading-First course discovery.",
                                style="cyan",
                                markup=False,
                            )
                            from app.cli.commands import start_reading_first_discovery

                            start_reading_first_discovery(
                                redirected_course_url,
                                page=page,
                            )
                            continue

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
                    "Check that the Edge debugging endpoint is available and "
                    "try again.",
                    border_style="red"
                )
            )
