"""Extract and save exactly one pending Reading lesson from a course manifest."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.extractor.content import extract_lesson
from app.extractor.image_assets import fetch_authenticated_image
from app.organizer.course_manager import (
    find_saved_lesson_by_url,
    mark_course_manifest_reading_extracted,
    save_lesson,
)


class ReadingPilotError(ValueError):
    """Raised when the selected Reading cannot be safely extracted."""


class AuthenticationExpiredError(ReadingPilotError):
    """Raised when Coursera requires the user to sign in again."""


def select_first_pending_reading(manifest):
    """Return the first pending Reading and its parent module in course order."""

    pending = pending_reading_items(manifest)
    if not pending:
        raise ReadingPilotError("No pending Reading lesson was found in the manifest.")
    return pending[0]


def _url_identity(url):
    if not isinstance(url, str) or any(character.isspace() for character in url):
        return None
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
    except ValueError:
        return None

    if (
        parsed.scheme.lower() != "https"
        or not parsed.netloc
        or not hostname
        or parsed.username
        or parsed.password
        or (
            hostname.lower() != "coursera.org"
            and not hostname.lower().endswith(".coursera.org")
        )
    ):
        return None

    hostname = hostname.lower()
    if hostname == "www.coursera.org":
        hostname = "coursera.org"
    return hostname, (parsed.path or "/").rstrip("/").lower()


def _normalize_title(title):
    if not isinstance(title, str):
        return ""
    return re.sub(r"\s+", " ", title).strip().casefold()


def _has_meaningful_content(lesson):
    blocks = lesson.get("blocks")
    if not isinstance(blocks, list):
        return False
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if isinstance(block.get("text"), str) and block["text"].strip():
            return True
        if block.get("type") == "image":
            data = block.get("data")
            source = data.get("src") if isinstance(data, dict) else None
            if source or block.get("source_url") or block.get("alt_text"):
                return True
    return False


def _verify_saved_lesson(lesson, selected_item):
    if not isinstance(lesson, dict):
        raise ReadingPilotError("Saved lesson JSON is not an object.")
    if _url_identity(lesson.get("url")) != _url_identity(selected_item["url"]):
        raise ReadingPilotError(
            "The saved lesson URL does not match the selected Reading."
        )
    if _normalize_title(lesson.get("title")) != _normalize_title(
        selected_item["title"]
    ):
        raise ReadingPilotError(
            "The saved lesson title does not match the selected Reading."
        )
    if not _has_meaningful_content(lesson):
        raise ReadingPilotError(
            "The saved lesson contains no meaningful Reading content."
        )


def _load_manifest(manifest_path):
    manifest_path = Path(manifest_path)
    with manifest_path.open("r", encoding="utf-8") as manifest_file:
        return json.load(manifest_file)


def pending_reading_items(manifest):
    """Return pending Reading items in their stored module/item order."""

    if not isinstance(manifest, dict) or not isinstance(
        manifest.get("modules"), list
    ):
        raise ReadingPilotError("Course manifest has an invalid modules list.")
    pending = []
    for module in manifest["modules"]:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise ReadingPilotError("Course manifest contains an invalid module.")
        for item in module["items"]:
            if not isinstance(item, dict):
                raise ReadingPilotError("Course manifest contains an invalid item.")
            if item.get("type") == "reading" and item.get("status") == "pending":
                if not isinstance(item.get("title"), str) or not item["title"].strip():
                    raise ReadingPilotError(
                        "A pending Reading has no lesson title."
                    )
                if not isinstance(item.get("url"), str) or not item["url"].strip():
                    raise ReadingPilotError(
                        "A pending Reading has no lesson URL."
                    )
                pending.append((module, item))
    return pending


def _is_authentication_expired(page):
    try:
        parsed = urlsplit(page.url)
        hostname = parsed.hostname or ""
    except (AttributeError, ValueError):
        hostname = ""
        parsed = None

    if (
        parsed is not None
        and (
            hostname.lower() == "coursera.org"
            or hostname.lower().endswith(".coursera.org")
        )
        and re.search(r"/(?:login|log-in|signin|sign-in|auth)(?:/|$)", parsed.path, re.I)
    ):
        return True

    evaluate = getattr(page, "evaluate", None)
    if not callable(evaluate):
        return False
    return bool(
        evaluate(
            """() => {
              const visible = element => {
                if (!element || !element.getClientRects().length) return false;
                const style = window.getComputedStyle(element);
                return style.display !== 'none' && style.visibility !== 'hidden';
              };
              const passwordInput = Array.from(
                document.querySelectorAll('input[type="password"]')
              ).some(visible);
              const heading = Array.from(
                document.querySelectorAll('h1, h2, [role="heading"]')
              ).some(element =>
                /^(?:sign in|log in|session expired)$/i.test(
                  (element.innerText || '').trim()
                )
              );
              const bodyText = (document.body?.innerText || '').toLowerCase();
              return passwordInput || heading ||
                /(?:your )?session (?:has )?expired|sign in to continue/.test(bodyText);
            }"""
        )
    )


def _find_pending_reading(manifest, lesson_url):
    identity = _url_identity(lesson_url)
    if identity is None:
        raise ReadingPilotError("The selected Reading URL is invalid.")
    matches = []
    for module in manifest["modules"]:
        if not isinstance(module, dict) or not isinstance(
            module.get("items"), list
        ):
            raise ReadingPilotError("Course manifest contains an invalid module.")
        for item in module["items"]:
            if not isinstance(item, dict):
                raise ReadingPilotError("Course manifest contains an invalid item.")
            if (
                item.get("type") == "reading"
                and _url_identity(item.get("url")) == identity
            ):
                matches.append((module, item))
    if len(matches) != 1:
        raise ReadingPilotError(
            "Expected exactly one matching Reading in the course manifest."
        )
    module, item = matches[0]
    if item.get("status") != "pending":
        raise ReadingPilotError("The selected Reading is no longer pending.")
    if not isinstance(item.get("title"), str) or not item["title"].strip():
        raise ReadingPilotError("The selected Reading has no lesson title.")
    return module, item


def _lesson_heading_locator(page, title):
    """Resolve the lesson heading without combining page and content headings."""

    def resolve_unique_heading(heading):
        count = heading.count()
        if not count:
            return None

        matching_text = [
            text
            for text in heading.all_inner_texts()
            if _normalize_title(text) == _normalize_title(title)
        ]
        if len(matching_text) == 1:
            if count == 1:
                return heading
            words = [
                re.escape(word)
                for word in re.sub(r"\s+", " ", title).strip().split(" ")
            ]
            exact_text = re.compile(
                r"^\s*" + r"\s+".join(words) + r"\s*$",
                re.IGNORECASE,
            )
            narrowed = heading.filter(has_text=exact_text)
            if narrowed.count() == 1:
                return narrowed
        if count > 1:
            raise ReadingPilotError(
                f"The selected lesson heading {title!r} is ambiguous "
                "within the lesson content."
            )
        return None

    page_h1 = page.get_by_role(
        "heading",
        name=title,
        exact=True,
        level=1,
    )
    resolved = resolve_unique_heading(page_h1)
    if resolved is not None:
        return resolved

    content_root_selectors = (
        "#main-container .rc-ReadingItem #cml-viewer",
        "#main-container .rc-ReadingItem",
        "#cml-viewer",
        "article",
        '[itemprop="articleBody"]',
        '[data-testid*="lesson-content" i]',
        '[data-testid*="course-content" i]',
        '[class*="lesson-content" i]',
        '[id*="lesson-content" i]',
        '[class*="course-content" i]',
        '[id*="course-content" i]',
        '[class*="learning-content" i]',
        '[id*="learning-content" i]',
        '[class*="lecture-content" i]',
        '[id*="lecture-content" i]',
        "main",
        '[role="main"]',
    )
    for selector in content_root_selectors:
        content_root = page.locator(selector)
        if not content_root.count():
            continue
        resolved = resolve_unique_heading(
            content_root.get_by_role(
                "heading",
                name=title,
                exact=True,
            )
        )
        if resolved is not None:
            return resolved

    verified_reading_root = page.locator(
        "#main-container .rc-ReadingItem #cml-viewer"
    )
    if verified_reading_root.count():
        return verified_reading_root.get_by_role(
            "heading",
            name=title,
            exact=True,
        )

    verified_reading_root = page.locator(
        "#main-container .rc-ReadingItem"
    )
    if verified_reading_root.count():
        return verified_reading_root.get_by_role(
            "heading",
            name=title,
            exact=True,
        )

    return page.get_by_role(
        "heading",
        name=title,
        exact=True,
        level=1,
    )


def _extract_selected_reading(
    page,
    manifest_path,
    manifest,
    module,
    item,
    browser_context,
):
    course_title = manifest.get("course_title")
    if not isinstance(course_title, str) or not course_title.strip():
        raise ReadingPilotError("Course manifest has no course title.")

    existing = find_saved_lesson_by_url(course_title, item["url"])
    if existing:
        saved_lesson = existing["lesson"]
        saved_path = Path(existing["path"])
        _verify_saved_lesson(saved_lesson, item)
        save_status = "already_saved"
        image_errors = []
    else:
        if _url_identity(item["url"]) is None:
            raise ReadingPilotError(
                "The selected Reading URL must be a secure Coursera lesson URL."
            )

        response = page.goto(
            item["url"],
            wait_until="domcontentloaded",
            timeout=60000,
        )
        if _is_authentication_expired(page) or (
            response is not None and response.status == 401
        ):
            raise AuthenticationExpiredError(
                "Coursera authentication expired. Sign in again in Edge, then "
                "resume the Reading extraction."
            )
        if response is not None and response.status >= 400:
            raise ReadingPilotError(
                f"Opening the selected Reading returned HTTP {response.status}."
            )
        if _url_identity(page.url) != _url_identity(item["url"]):
            raise ReadingPilotError(
                "The browser did not remain on the selected Reading URL. "
                "Confirm course access and retry."
            )

        try:
            _lesson_heading_locator(page, item["title"]).wait_for(
                state="visible",
                timeout=30000,
            )
        except PlaywrightTimeoutError as error:
            if _is_authentication_expired(page):
                raise AuthenticationExpiredError(
                    "Coursera authentication expired. Sign in again in Edge, then "
                    "resume the Reading extraction."
                ) from error
            raise ReadingPilotError(
                f"The selected lesson heading {item['title']!r} did not load."
            ) from error
        page.wait_for_timeout(250)

        try:
            lesson = extract_lesson(page)
        except (ValueError, PlaywrightError) as error:
            if _is_authentication_expired(page):
                raise AuthenticationExpiredError(
                    "Coursera authentication expired. Sign in again in Edge, then "
                    "resume the Reading extraction."
                ) from error
            raise
        _verify_saved_lesson(lesson, item)

        image_fetcher = None
        if browser_context is not None:
            referer = page.url

            def image_fetcher(source_url):
                return fetch_authenticated_image(
                    browser_context,
                    source_url,
                    referer,
                )

        result = save_lesson(
            course_title,
            lesson,
            image_fetcher=image_fetcher,
        )
        if result.get("status") not in ("saved", "duplicate"):
            raise ReadingPilotError("The lesson was not saved successfully.")
        saved_path = Path(result["path"])
        if not saved_path.is_file():
            raise ReadingPilotError(
                "The lesson saver returned a path that does not exist."
            )
        with saved_path.open("r", encoding="utf-8") as saved_file:
            saved_lesson = json.load(saved_file)
        _verify_saved_lesson(saved_lesson, item)
        save_status = result["status"]
        image_errors = result.get("image_errors", [])

    mark_course_manifest_reading_extracted(
        manifest_path,
        item["url"],
    )

    return {
        "module_title": module.get("module_title", ""),
        "module_order": module.get("module_order"),
        "lesson_title": item["title"],
        "lesson_url": item["url"],
        "item_order": item.get("item_order"),
        "saved_path": str(saved_path),
        "saved_lesson": saved_lesson,
        "save_status": save_status,
        "image_errors": image_errors,
    }


def extract_pending_reading_by_url(
    page,
    manifest_path,
    lesson_url,
    browser_context,
):
    """Extract one specified pending Reading without changing queue order."""

    manifest = _load_manifest(manifest_path)
    if not isinstance(manifest, dict) or not isinstance(
        manifest.get("modules"), list
    ):
        raise ReadingPilotError("Course manifest has an invalid modules list.")
    module, item = _find_pending_reading(manifest, lesson_url)
    return _extract_selected_reading(
        page,
        manifest_path,
        manifest,
        module,
        item,
        browser_context,
    )


def extract_first_pending_reading(page, manifest_path, browser_context):
    """Extract or reuse the first pending Reading and update its manifest status."""

    manifest = _load_manifest(manifest_path)
    module, item = select_first_pending_reading(manifest)
    return _extract_selected_reading(
        page,
        manifest_path,
        manifest,
        module,
        item,
        browser_context,
    )
