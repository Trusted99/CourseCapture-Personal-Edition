"""Discover and classify the visible outline of an accessible Coursera course."""

import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PlaywrightError


class CourseDiscoveryError(ValueError):
    """Raised when an accessible course outline cannot be discovered safely."""


COURSE_PATH_PATTERN = re.compile(
    r"^/(?:organizations/[^/]+/)?learn/([^/]+)/?$",
    re.IGNORECASE,
)
COURSE_ENTRY_PATH_PATTERN = re.compile(
    r"^(/(?:organizations/[^/]+/)?learn/[^/]+)"
    r"(?:/home(?:/module/[^/]+)?)?/?$",
    re.IGNORECASE,
)
MODULE_TITLE_PATTERN = re.compile(
    r"\b(?:module|week|section|unit|chapter)\s+"
    r"(?:\d+|[ivxlcdm]+)\b",
    re.IGNORECASE,
)
SAFE_ENTRYPOINT_PATTERN = re.compile(
    r"^\s*(?:resume(?:\s+course)?|go\s+to\s+course|"
    r"continue\s+learning|continue\s+course)\s*$",
    re.IGNORECASE,
)

ACCESS_SNAPSHOT_SCRIPT = r"""
() => {
  const visible = (element) => {
    if (!element) {
      return false;
    }
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.hidden || parent.getAttribute("aria-hidden") === "true") {
        return false;
      }
      const style = window.getComputedStyle(parent);
      if (style.display === "none" || style.visibility === "hidden") {
        return false;
      }
    }
    return element.getClientRects().length > 0;
  };
  const text = (element) => (element.innerText || element.textContent || "")
    .replace(/\s+/g, " ").trim();
  const modulePattern = /\b(?:module|week|section|unit|chapter)\s+(?:\d+|[ivxlcdm]+)\b/i;
  const courseNavigation = document.querySelector('nav[aria-label="Course navigation"]');
  const lessonsNavigation = document.querySelector('nav[aria-label="Lessons"]');
  const moduleLinks = courseNavigation
    ? Array.from(courseNavigation.querySelectorAll("a[href]"))
      .filter(visible)
      .filter((anchor) => {
        const url = new URL(anchor.href, location.href);
        return url.origin === location.origin &&
          /\/home\/module\/[^/]+\/?$/i.test(url.pathname);
      })
    : [];
  const outlineItems = lessonsNavigation
    ? Array.from(lessonsNavigation.querySelectorAll("a[href]")).filter(visible)
    : [];
  const headings = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6"))
    .filter(visible);
  const courseHeading = headings.find((heading) =>
    !heading.closest("main") && !modulePattern.test(text(heading)));
  const titleMeta = document.querySelector('meta[property="og:title"]');
  const pageTitle = (document.title || "").replace(/\s*\|\s*Coursera\s*$/i, "").trim();
  const title = (courseHeading && text(courseHeading)) ||
    (titleMeta && titleMeta.content) || pageTitle;
  const pathMatch = location.pathname.match(
    /(?:^|\/)learn\/([^/]+)(?:\/|$)/i
  );
  const safeEntryPattern = /^\s*(?:resume(?:\s+course)?|go\s+to\s+course|continue\s+learning|continue\s+course)\s*$/i;
  const controls = Array.from(document.querySelectorAll("a,button,[role='button']"))
    .filter(visible)
    .filter((element) => !element.closest(
      'nav[aria-label="Course navigation"],nav[aria-label="Lessons"]'
    ))
    .map((element) => ({
      role: element.tagName.toLowerCase() === "a" ? "link" : "button",
      label: element.getAttribute("aria-label") || text(element)
    }))
    .filter((control) => safeEntryPattern.test(control.label));
  const actionText = Array.from(document.querySelectorAll("button,a,[role='button']"))
    .filter(visible)
    .map(text)
    .join(" ");
  const visibleHeadingText = headings.map(text);
  const hasCompletionIndicators = outlineItems.some((anchor) =>
    /\b(?:completed|not started|in progress|incomplete)\b/i.test(
      (anchor.getAttribute("aria-label") || "") + " " + text(anchor)
    )) || Array.from(document.querySelectorAll('[role="progressbar"],progress'))
      .some(visible);
  return {
    title,
    pageCourseId: pathMatch ? pathMatch[1] : "",
    moduleHeadingCount: headings.filter((heading) =>
      modulePattern.test(text(heading))).length,
    moduleNavigationCount: moduleLinks.length,
    lessonNavigationExists: Boolean(lessonsNavigation),
    outlineItemCount: outlineItems.length,
    hasCompletionIndicators,
    entrypoints: controls,
    loginRequired: Array.from(document.querySelectorAll('input[type="password"]'))
      .some(visible) ||
      visibleHeadingText.some((value) => /^\s*(?:sign in|log in)\b/i.test(value)) ||
      /\b(?:sign in to continue|log in to continue)\b/i.test(actionText),
    enrollmentRequired: /\b(?:enroll now|enroll for free|purchase course|buy course)\b/i
      .test(actionText)
  };
}
"""

OUTLINE_STATE_SCRIPT = r"""
() => {
  const visible = (element) => {
    if (!element) {
      return false;
    }
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.hidden || parent.getAttribute("aria-hidden") === "true") {
        return false;
      }
      const style = window.getComputedStyle(parent);
      if (style.display === "none" || style.visibility === "hidden") {
        return false;
      }
    }
    return element.getClientRects().length > 0;
  };
  const modulePattern = /\b(?:module|week|section|unit|chapter)\s+(?:\d+|[ivxlcdm]+)\b/i;
  const courseNavigation = document.querySelector('nav[aria-label="Course navigation"]');
  const lessonsNavigation = document.querySelector('nav[aria-label="Lessons"]');
  const moduleLinkCount = courseNavigation
    ? Array.from(courseNavigation.querySelectorAll("a[href]"))
      .filter(visible)
      .filter((anchor) => {
        const url = new URL(anchor.href, location.href);
        return url.origin === location.origin &&
          /\/home\/module\/[^/]+\/?$/i.test(url.pathname);
      }).length
    : 0;
  const moduleHeadingCount = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6"))
    .filter(visible)
    .filter((heading) => modulePattern.test(heading.innerText || heading.textContent || ""))
    .length;
  const collapsedModuleCount = Array.from(document.querySelectorAll('[aria-expanded="false"]'))
    .filter(visible)
    .filter((control) => modulePattern.test(
      (control.innerText || "") + " " + (control.getAttribute("aria-label") || "")
    )).length + Array.from(document.querySelectorAll("details:not([open]) > summary"))
      .filter(visible)
      .filter((summary) => modulePattern.test(
        (summary.innerText || "") + " " + (summary.getAttribute("aria-label") || "")
      )).length;
  const itemCount = lessonsNavigation
    ? Array.from(lessonsNavigation.querySelectorAll("a[href]")).filter(visible).length
    : 0;
  const heights = [courseNavigation, lessonsNavigation]
    .filter(Boolean)
    .flatMap((root) => [root, ...root.querySelectorAll("*")])
    .filter((element) => visible(element) && element.scrollHeight > element.clientHeight + 8)
    .map((element) => element.scrollHeight);
  return {
    moduleCount: moduleLinkCount + moduleHeadingCount,
    collapsedModuleCount,
    itemCount,
    heights
  };
}
"""

EXPAND_AND_SCROLL_SCRIPT = r"""
async () => {
  const visible = (element) => {
    if (!element) {
      return false;
    }
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.hidden || parent.getAttribute("aria-hidden") === "true") {
        return false;
      }
      const style = window.getComputedStyle(parent);
      if (style.display === "none" || style.visibility === "hidden") {
        return false;
      }
    }
    return element.getClientRects().length > 0;
  };
  const modulePattern = /\b(?:module|week|section|unit|chapter)\s+(?:\d+|[ivxlcdm]+)\b/i;
  const courseMaterialPattern = /^\s*course material\s*$/i;
  const candidates = Array.from(document.querySelectorAll(
    "button,[role='button'],summary,[aria-expanded='false']"
  )).filter(visible).filter((control) => {
    const label = (control.getAttribute("aria-label") || "") + " " +
      (control.innerText || control.textContent || "");
    return modulePattern.test(label) || courseMaterialPattern.test(label.trim());
  });
  let expanded = 0;
  for (const control of candidates.slice(0, 100)) {
    if (control.tagName.toLowerCase() === "summary") {
      const details = control.closest("details");
      if (!details || details.open) {
        continue;
      }
    } else if (control.getAttribute("aria-expanded") !== "false") {
      continue;
    }
    control.scrollIntoView({ block: "center" });
    control.click();
    expanded += 1;
    await new Promise((resolve) => window.setTimeout(resolve, 200));
  }
  return { expanded };
}
"""

OUTLINE_SNAPSHOT_SCRIPT = r"""
async () => {
  const visible = (element) => {
    if (!element) {
      return false;
    }
    for (let parent = element; parent; parent = parent.parentElement) {
      if (parent.hidden || parent.getAttribute("aria-hidden") === "true") {
        return false;
      }
      const style = window.getComputedStyle(parent);
      if (style.display === "none" || style.visibility === "hidden") {
        return false;
      }
    }
    return element.getClientRects().length > 0;
  };
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const cleanLines = (value) => (value || "").split(/\r?\n/)
    .map((line) => line.replace(/\s+/g, " ").trim()).filter(Boolean).join("\n");
  const modulePattern = /\b(?:module|week|section|unit|chapter)\s+(?:\d+|[ivxlcdm]+)\b/i;
  const itemPattern = /\b(reading|video|assignment|quiz|exercise|discussion|lab)\b/i;
  const courseNavigation = document.querySelector('nav[aria-label="Course navigation"]');
  const lessonsNavigation = document.querySelector('nav[aria-label="Lessons"]');
  const titleMeta = document.querySelector('meta[property="og:title"]');
  const headings = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6"))
    .filter(visible);
  const titleHeading = headings.find((heading) =>
    !heading.closest("main") &&
    !modulePattern.test(clean(heading.innerText || heading.textContent)));
  const courseTitle = clean(titleHeading && (titleHeading.innerText || titleHeading.textContent)) ||
    (titleMeta && titleMeta.content) ||
    (document.title || "").replace(/\s*\|\s*Coursera\s*$/i, "").trim();
  const moduleLinks = new Map();
  const lessonItems = new Map();
  const directModules = new Map();
  const moduleTitlePattern = /(?:^|\/)learn\/([^/]+)(?:\/|$)/i;
  const itemFromAnchor = (anchor, row) => {
    row = row || anchor.closest("li,[role='listitem']") || anchor.parentElement || anchor;
    const labels = [
      anchor.getAttribute("aria-label"),
      row.getAttribute("aria-label"),
      ...Array.from(row.querySelectorAll(
        "[aria-label],[title],img[alt],[role='img'],svg title"
      ))
        .map((element) => element.getAttribute("aria-label") ||
          element.getAttribute("title") || element.getAttribute("alt") ||
          element.textContent)
    ].map(clean).filter(Boolean);
    const label = labels.join("\n");
    const text = cleanLines(anchor.innerText || anchor.textContent);
    if (!text && !label) {
      return null;
    }
    if (!label && !itemPattern.test(text) && !row.matches("li,[role='listitem']")) {
      return null;
    }
    return {
      href: anchor.href,
      label,
      text,
      completion_text: cleanLines(row.innerText || text)
    };
  };
  const addDirectModule = (candidate) => {
    const title = clean(candidate.innerText || candidate.textContent) ||
      clean(candidate.getAttribute("aria-label"));
    let root = null;
    const controlsId = candidate.getAttribute("aria-controls");
    if (controlsId) {
      root = document.getElementById(controlsId);
    }
    if (!root) {
      const semanticAncestors = [];
      for (let parent = candidate.parentElement;
          parent && parent !== document.body;
          parent = parent.parentElement) {
        if (parent.matches("section,article,li,details,[role='group'],[role='region']")) {
          semanticAncestors.push(parent);
        }
        const moduleSignals = Array.from(parent.querySelectorAll(
          "h1,h2,h3,h4,h5,h6,button,[role='button'],summary,[aria-expanded]"
        )).filter((element) => modulePattern.test(
          (element.getAttribute("aria-label") || "") + " " +
          (element.innerText || element.textContent || "")
        ));
        if (moduleSignals.length === 1 && parent.querySelector("a[href]")) {
          root = semanticAncestors[0] || parent;
          break;
        }
      }
    }
    if (!root) {
      return;
    }
    const key = title.toLowerCase();
    if (!directModules.has(key)) {
      directModules.set(key, { title, items: [] });
    }
    const module = directModules.get(key);
    const seen = new Set(module.items.map((item) => item.href));
    for (const anchor of root.querySelectorAll("a[href]")) {
      if (!visible(anchor) || anchor.closest("nav") || seen.has(anchor.href)) {
        continue;
      }
      const item = itemFromAnchor(anchor);
      if (item) {
        seen.add(item.href);
        module.items.push(item);
      }
    }
  };
  const collectVisibleLinks = () => {
    if (courseNavigation) {
      for (const anchor of courseNavigation.querySelectorAll("a[href]")) {
        if (!visible(anchor)) {
          continue;
        }
        const title = clean(anchor.innerText || anchor.textContent) ||
          clean(anchor.getAttribute("aria-label"));
        const url = new URL(anchor.href, location.href);
        if (url.origin !== location.origin ||
            !/\/home\/module\/[^/]+\/?$/i.test(url.pathname)) {
          continue;
        }
        const linkCourse = url.pathname.match(moduleTitlePattern);
        const currentCourse = location.pathname.match(moduleTitlePattern);
        if (!linkCourse || !currentCourse ||
            linkCourse[1].toLowerCase() !== currentCourse[1].toLowerCase()) {
          continue;
        }
        if (!moduleLinks.has(url.href)) {
          moduleLinks.set(url.href, {
            title,
            url: url.href,
            current: anchor.getAttribute("aria-current") === "page"
          });
        }
      }
    }
    if (lessonsNavigation) {
      for (const anchor of lessonsNavigation.querySelectorAll("a[href]")) {
        if (!visible(anchor)) {
          continue;
        }
        const item = itemFromAnchor(anchor);
        if (item && !lessonItems.has(item.href)) {
          lessonItems.set(item.href, item);
        }
      }
    }
    const candidates = Array.from(document.querySelectorAll(
      "h1,h2,h3,h4,h5,h6,button,[role='button'],summary,[aria-expanded]"
    )).filter(visible).filter((element) =>
      !element.closest("nav") &&
      modulePattern.test(
        (element.getAttribute("aria-label") || "") + " " +
        (element.innerText || element.textContent || "")
      ));
    for (const candidate of candidates) {
      addDirectModule(candidate);
    }
  };
  const scrollableContainers = () => {
    const roots = [
      courseNavigation,
      lessonsNavigation,
      ...Array.from(document.querySelectorAll(
        "main section,main article,main [role='group'],main [role='region']"
      ))
    ].filter(Boolean);
    const containers = new Set();
    for (const root of roots) {
      for (const element of [root, ...root.querySelectorAll("*")]) {
        if (!visible(element) || element.scrollHeight <= element.clientHeight + 8) {
          continue;
        }
        const style = window.getComputedStyle(element);
        if (/auto|scroll/.test(style.overflowY)) {
          containers.add(element);
        }
      }
    }
    return Array.from(containers);
  };
  collectVisibleLinks();
  for (const container of scrollableContainers()) {
    const originalTop = container.scrollTop;
    container.scrollTop = 0;
    await new Promise((resolve) => window.setTimeout(resolve, 80));
    collectVisibleLinks();
    let stableAtBottom = 0;
    for (let step = 0; step < 100; step += 1) {
      const maximum = Math.max(0, container.scrollHeight - container.clientHeight);
      const nextTop = Math.min(maximum, container.scrollTop +
        Math.max(40, Math.floor(container.clientHeight * 0.8)));
      if (nextTop === container.scrollTop) {
        await new Promise((resolve) => window.setTimeout(resolve, 120));
        collectVisibleLinks();
        stableAtBottom += 1;
        if (stableAtBottom >= 2) {
          break;
        }
      } else {
        container.scrollTop = nextTop;
        await new Promise((resolve) => window.setTimeout(resolve, 120));
        collectVisibleLinks();
        stableAtBottom = 0;
      }
    }
    container.scrollTop = originalTop;
  }
  collectVisibleLinks();
  const orderedModuleLinks = Array.from(moduleLinks.values());
  const currentModuleLink = orderedModuleLinks.find((module) => module.current) ||
    orderedModuleLinks.find((module) =>
      new URL(module.url).pathname === location.pathname);
  return {
    courseTitle,
    pageCourseId: (location.pathname.match(moduleTitlePattern) || [])[1] || "",
    moduleLinks: orderedModuleLinks,
    currentModule: lessonsNavigation
      ? {
        title: currentModuleLink ? currentModuleLink.title : "",
        url: location.href,
        items: Array.from(lessonItems.values())
      }
      : null,
    modules: Array.from(directModules.values())
      .filter((module) => module.items.length)
  };
}
"""


def validate_course_url(url):
    """Return whether a URL is a Coursera course entry point, not a lesson URL."""

    if not isinstance(url, str) or not url.strip() or any(char.isspace() for char in url):
        return False
    try:
        parsed = urlsplit(url.strip())
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.lower() == "https"
        and hostname in {"coursera.org", "www.coursera.org"}
        and port in (None, 443)
        and parsed.username is None
        and parsed.password is None
        and COURSE_PATH_PATTERN.fullmatch(parsed.path) is not None
    )


def course_url_from_entry_url(url):
    """Return a canonical course URL for a course or module overview page."""

    if not isinstance(url, str) or not url.strip() or any(char.isspace() for char in url):
        return None
    try:
        parsed = urlsplit(url.strip())
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return None
    match = COURSE_ENTRY_PATH_PATTERN.fullmatch(parsed.path)
    if (
        parsed.scheme.lower() != "https"
        or hostname not in {"coursera.org", "www.coursera.org"}
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or not match
    ):
        return None
    return f"https://{parsed.netloc}{match.group(1)}"


def course_identifier_from_url(url):
    parsed = urlsplit(url.strip())
    match = COURSE_PATH_PATTERN.fullmatch(parsed.path)
    if not match:
        raise CourseDiscoveryError(
            "Enter a Coursera course URL such as https://www.coursera.org/learn/course-name."
        )
    return match.group(1)


def _type_from_label(value):
    normalized = re.sub(r"\s+", " ", value).strip(" .:-").lower()
    if re.match(
        r"^(?:practice\s+(?:assignment|quiz|exercise|assessment)|practice)(?:$|[,|:])",
        normalized,
    ):
        return "practice_exercise"
    if re.match(r"^(?:quiz|exam)(?:\s+(?:lesson|activity))?(?:$|[,|:])", normalized):
        return "quiz"
    if re.match(
        r"^(?:(?:graded|peer-graded|ungraded)\s+)?assignment(?:$|[,|:])",
        normalized,
    ):
        return "assignment"
    if re.match(r"^video(?:\s+(?:lesson|lecture))?(?:$|[,|:])", normalized):
        return "video"
    if re.match(r"^reading(?:\s+lesson)?(?:$|[,|:])", normalized):
        return "reading"
    if re.match(
        r"^(?:discussion(?:\s+prompt)?|survey|peer review)(?:$|[,|:])",
        normalized,
    ):
        return "other"
    return None


def classify_learning_item(label, visible_text=""):
    """Classify from explicit accessible or visible type labels, never the URL."""

    for source_index, value in enumerate((label, visible_text)):
        parts = [
            part.strip()
            for part in re.split(r"[,|\n\r\u2022\u00b7]+", str(value or ""))
            if part.strip()
        ]
        if source_index == 1 and len(parts) > 1:
            parts = parts[1:] + parts[:1]
        for part in parts:
            item_type = _type_from_label(part)
            if item_type:
                return item_type
    return "unknown"


def _completion_status(label, visible_text):
    value = f"{label} {visible_text}".lower()
    if re.search(r"\b(?:not started|incomplete|not completed)\b", value):
        return "not_started"
    if re.search(r"\b(?:in progress|started)\b", value):
        return "in_progress"
    if re.search(r"\b(?:completed|graded|submitted)\b", value):
        return "completed"
    return "unknown"


def _item_title(label, visible_text):
    for candidate in (label, visible_text):
        value = str(candidate or "").replace("\r\n", "\n").replace("\r", "\n")
        for raw_line in value.split("\n"):
            line = re.sub(r"[ \t]+", " ", raw_line).strip()
            if not line:
                continue
            line = re.sub(
                r"^(?:practice\s+(?:assignment|quiz|exercise|assessment)|"
                r"graded\s+assignment|peer-graded\s+assignment|ungraded\s+assignment|"
                r"assignment|video(?:\s+(?:lesson|lecture))?|reading(?:\s+lesson)?|"
                r"quiz|exam|discussion(?:\s+prompt)?|survey|peer review)"
                r"\s*[,|:]\s*",
                "",
                line,
                flags=re.IGNORECASE,
            )
            line = re.split(
                r"\s*(?:,|\|)\s*(?:completed|in progress|started|not started|"
                r"incomplete|not completed|grade\b|\d+\s*(?:min(?:ute)?s?|hours?))\b",
                line,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" ,|:-")
            if not line or classify_learning_item(line) != "unknown":
                continue
            if re.fullmatch(
                r"(?:completed|in progress|started|not started|incomplete|"
                r"not completed|\d+\s*(?:min(?:ute)?s?|hours?))",
                line,
                re.IGNORECASE,
            ):
                continue
            return line
    return "Untitled learning item"


def _course_url_identity(url):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return (
        parsed.netloc.lower(),
        parsed.path.rstrip("/").lower(),
        parsed.query,
    )


def build_course_manifest(course_url, course_title, raw_modules):
    """Convert a browser outline snapshot into the persisted manifest shape."""

    if not validate_course_url(course_url):
        raise CourseDiscoveryError(
            "Enter a secure Coursera course URL ending in /learn/<course-slug>."
        )
    course_id = course_identifier_from_url(course_url)
    title = re.sub(r"\s+", " ", str(course_title or "")).strip()
    warnings = []
    if title.lower().endswith(" | coursera"):
        title = title[:-len(" | Coursera")].strip()
    elif title.lower().endswith(" - coursera"):
        title = title[:-len(" - Coursera")].strip()
    if not title:
        title = course_id.replace("-", " ").title()
        warnings.append("The course title was unavailable; the URL slug is used.")

    if not isinstance(raw_modules, list) or not raw_modules:
        raise CourseDiscoveryError(
            "No course modules were visible. Confirm course access in Edge and retry."
        )

    modules = []
    seen_urls = set()
    for module_order, raw_module in enumerate(raw_modules, start=1):
        if not isinstance(raw_module, dict):
            continue
        module_title = re.sub(
            r"\s+", " ", str(raw_module.get("title") or "")
        ).strip()
        if not module_title:
            module_title = f"Module {module_order}"
            warnings.append(
                f"Module {module_order} did not expose a title; a placeholder is shown."
            )

        module_items = []
        raw_items = raw_module.get("items")
        for raw_order, raw_item in enumerate(
            raw_items if isinstance(raw_items, list) else [],
            start=1,
        ):
            if not isinstance(raw_item, dict):
                continue
            raw_url = raw_item.get("href") or raw_item.get("url")
            if not isinstance(raw_url, str) or not raw_url.strip():
                warnings.append(
                    f"A learning item in {module_title} had no accessible URL and was omitted."
                )
                continue
            item_url = urljoin(course_url.strip(), raw_url.strip())
            identity = _course_url_identity(item_url)
            if identity is None:
                warnings.append(
                    f"A learning item in {module_title} had an invalid URL and was omitted."
                )
                continue
            if identity in seen_urls:
                continue
            seen_urls.add(identity)

            label = str(raw_item.get("label") or "")
            visible_text = str(raw_item.get("text") or "")
            item_type = classify_learning_item(label, visible_text)
            status = {
                "reading": "pending",
                "video": "skipped",
                "unknown": "needs_review",
            }.get(item_type, "not_extracted")
            module_items.append(
                {
                    "title": _item_title(label, visible_text),
                    "type": item_type,
                    "url": item_url,
                    "status": status,
                    "completion_status": _completion_status(
                        label,
                        " ".join(
                            (
                                visible_text,
                                str(raw_item.get("completion_text") or ""),
                            )
                        ),
                    ),
                    "item_order": raw_item.get(
                        "item_order",
                        raw_order,
                    ),
                }
            )

        if not module_items:
            warnings.append(f"No learning items were visible in {module_title}.")
        modules.append(
            {
                "module_title": module_title,
                "module_order": module_order,
                "items": module_items,
            }
        )

    if not modules:
        raise CourseDiscoveryError(
            "No course modules were visible. Confirm course access in Edge and retry."
        )
    if not any(module["items"] for module in modules):
        raise CourseDiscoveryError(
            "Course modules were visible, but no learning items were discovered. "
            "The outline may be collapsed or still loading."
        )

    return {
        "manifest_version": 1,
        "course_title": title,
        "course_id": course_id,
        "course_url": course_url.strip(),
        "discovered_at": datetime.now(timezone.utc).isoformat(),
        "modules": modules,
        "warnings": warnings,
    }


def _read_access_snapshot(page):
    snapshot = page.evaluate(ACCESS_SNAPSHOT_SCRIPT)
    if not isinstance(snapshot, dict):
        raise CourseDiscoveryError("Coursera did not expose a readable course page.")
    return snapshot


def _page_course_identifier(page_url):
    try:
        parsed = urlsplit(page_url)
        hostname = (parsed.hostname or "").lower()
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.lower() != "https"
        or hostname not in {"coursera.org", "www.coursera.org"}
    ):
        return None
    match = re.search(r"(?:^|/)learn/([^/]+)(?:/|$)", parsed.path, re.IGNORECASE)
    return match.group(1) if match else None


def _verify_course_identity(page, expected_course_id):
    actual_course_id = _page_course_identifier(getattr(page, "url", ""))
    if actual_course_id is None:
        raise CourseDiscoveryError(
            "Coursera did not open a verifiable page for the requested course."
        )
    if actual_course_id.casefold() != expected_course_id.casefold():
        raise CourseDiscoveryError(
            "The authenticated course entry led to a different course. "
            "No lesson content was extracted."
        )


def _is_learning_environment(snapshot):
    has_semantic_course_navigation = (
        snapshot.get("moduleNavigationCount", 0) > 0
        or snapshot.get("lessonNavigationExists", False)
    )
    return (
        has_semantic_course_navigation
        and not snapshot.get("entrypoints")
        and not snapshot.get("loginRequired")
        and not snapshot.get("enrollmentRequired")
    )


def _wait_for_learning_environment(page, attempts=16):
    snapshot = {}
    for attempt in range(attempts):
        try:
            snapshot = _read_access_snapshot(page)
        except PlaywrightError as error:
            if not any(
                phrase in str(error).lower()
                for phrase in (
                    "execution context was destroyed",
                    "cannot find context with specified id",
                )
            ):
                raise
            snapshot = {}
        if (
            snapshot.get("loginRequired")
            or snapshot.get("enrollmentRequired")
            or _is_learning_environment(snapshot)
        ):
            return snapshot
        if attempt + 1 < attempts:
            page.wait_for_timeout(300)
    return snapshot


def _wait_for_course_entry_page(page, attempts=30):
    snapshot = {}
    for attempt in range(attempts):
        snapshot = _read_access_snapshot(page)
        if (
            snapshot.get("loginRequired")
            or snapshot.get("enrollmentRequired")
            or snapshot.get("entrypoints")
            or _is_learning_environment(snapshot)
        ):
            return snapshot
        if attempt + 1 < attempts:
            page.wait_for_timeout(300)
    return snapshot


def _click_existing_course_entry(page):
    for role in ("button", "link"):
        locator = page.get_by_role(role, name=SAFE_ENTRYPOINT_PATTERN)
        for index in range(locator.count()):
            candidate = locator.nth(index)
            if candidate.is_visible():
                if hasattr(candidate, "evaluate") and not candidate.evaluate(
                    "element => !element.closest("
                    "'nav[aria-label=\"Course navigation\"],"
                    "nav[aria-label=\"Lessons\"]')"
                ):
                    continue
                candidate.click(timeout=10000, no_wait_after=True)
                return True
    return False


def _prepare_course_outline(page):
    state = {}
    for _ in range(8):
        before = page.evaluate(OUTLINE_STATE_SCRIPT)
        page.evaluate(EXPAND_AND_SCROLL_SCRIPT)
        page.wait_for_timeout(350)
        state = page.evaluate(OUTLINE_STATE_SCRIPT)
        if state == before and not state.get("collapsedModuleCount", 0):
            break
    if state.get("collapsedModuleCount", 0):
        raise CourseDiscoveryError(
            "Some course modules could not be expanded. Scroll the course outline "
            "in Edge and retry."
        )


def _wait_for_module_outline(page, course_id, attempts=24):
    for attempt in range(attempts):
        _verify_course_identity(page, course_id)
        snapshot = _read_access_snapshot(page)
        if snapshot.get("loginRequired"):
            raise CourseDiscoveryError(
                "Coursera requires you to sign in using the connected Edge session."
            )
        if snapshot.get("enrollmentRequired"):
            raise CourseDiscoveryError(
                "This course is not available in the connected account. "
                "No enrollment or purchase was attempted."
            )
        if (
            snapshot.get("moduleNavigationCount", 0) > 0
            and snapshot.get("lessonNavigationExists")
        ):
            return
        if attempt + 1 < attempts:
            page.wait_for_timeout(300)
    raise CourseDiscoveryError(
        "A course module opened without its lesson list. The outline may still be "
        "loading or require additional access."
    )


def _collect_linked_modules(page, course_id, module_links):
    return_url = page.url
    modules = []
    seen_module_urls = set()
    try:
        for module_order, module_link in enumerate(module_links, start=1):
            if not isinstance(module_link, dict):
                raise CourseDiscoveryError(
                    "The course navigation exposed an invalid module link."
                )
            module_url = module_link.get("url")
            module_title = str(module_link.get("title") or "").strip()
            if (
                not isinstance(module_url, str)
                or _page_course_identifier(module_url) is None
                or _page_course_identifier(module_url).casefold() != course_id.casefold()
                or not re.search(
                    r"/home/module/[^/]+/?$",
                    urlsplit(module_url).path,
                    re.IGNORECASE,
                )
            ):
                raise CourseDiscoveryError(
                    "A course module link could not be verified as belonging to "
                    "the requested course."
                )
            module_identity = _course_url_identity(module_url)
            if module_identity in seen_module_urls:
                continue
            seen_module_urls.add(module_identity)

            if urlsplit(page.url).path.rstrip("/").casefold() != (
                urlsplit(module_url).path.rstrip("/").casefold()
            ):
                response = page.goto(
                    module_url,
                    wait_until="domcontentloaded",
                    timeout=60000,
                )
                if response is not None and response.status >= 400:
                    raise CourseDiscoveryError(
                        f"Coursera returned HTTP {response.status} for "
                        f"{module_title or f'module {module_order}'}."
                    )

            page.evaluate(EXPAND_AND_SCROLL_SCRIPT)
            _wait_for_module_outline(page, course_id)
            _prepare_course_outline(page)
            snapshot = page.evaluate(OUTLINE_SNAPSHOT_SCRIPT)
            if not isinstance(snapshot, dict):
                raise CourseDiscoveryError(
                    f"Coursera did not expose the lesson list for "
                    f"{module_title or f'module {module_order}'}."
                )
            current_module = snapshot.get("currentModule")
            if not isinstance(current_module, dict):
                current_module = next(
                    (
                        module
                        for module in snapshot.get("modules", [])
                        if isinstance(module, dict)
                        and str(module.get("title", "")).casefold()
                        == module_title.casefold()
                    ),
                    None,
                )
            if not isinstance(current_module, dict):
                raise CourseDiscoveryError(
                    f"Coursera did not expose a lesson list for "
                    f"{module_title or f'module {module_order}'}."
                )
            modules.append(
                {
                    "title": module_title or current_module.get("title"),
                    "items": current_module.get("items", []),
                }
            )
    finally:
        if page.url != return_url:
            page.goto(
                return_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )
    return modules


def discover_course_outline(page, course_url):
    """Navigate through legitimate course entry controls and inspect its outline."""

    if not validate_course_url(course_url):
        raise CourseDiscoveryError(
            "Enter a secure Coursera course URL ending in /learn/<course-slug>."
        )

    response = page.goto(
        course_url.strip(),
        wait_until="domcontentloaded",
        timeout=60000,
    )
    if response is not None and response.status >= 400:
        raise CourseDiscoveryError(
            f"Coursera returned HTTP {response.status} for the course URL."
        )
    course_id = course_identifier_from_url(course_url)
    initial = _wait_for_course_entry_page(page)
    access_state = initial
    learning_environment = _is_learning_environment(access_state)
    if not learning_environment:
        clicked = _click_existing_course_entry(page)
        if clicked:
            access_state = _wait_for_learning_environment(page)
        learning_environment = _is_learning_environment(access_state)

    if not learning_environment:
        if access_state.get("loginRequired"):
            raise CourseDiscoveryError(
                "Coursera requires you to sign in using the connected Edge session."
            )
        if access_state.get("enrollmentRequired"):
            raise CourseDiscoveryError(
                "This course is not available in the connected account. "
                "No enrollment or purchase was attempted."
            )
        raise CourseDiscoveryError(
            "Could not verify an accessible course outline. Sign in to the course "
            "in Edge or confirm that this account has course access, then retry."
        )

    _verify_course_identity(page, course_id)
    return_url = page.url
    _prepare_course_outline(page)
    snapshot = page.evaluate(OUTLINE_SNAPSHOT_SCRIPT)
    if not isinstance(snapshot, dict):
        raise CourseDiscoveryError("Coursera did not expose a readable course outline.")
    title = snapshot.get("courseTitle") or access_state.get("title")
    module_links = snapshot.get("moduleLinks")
    if isinstance(module_links, list) and module_links:
        raw_modules = _collect_linked_modules(
            page,
            course_id,
            module_links,
        )
    else:
        raw_modules = snapshot.get("modules")
    return build_course_manifest(
        course_url,
        title,
        raw_modules,
    )
