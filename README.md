# Course Extractor

Course Extractor is a Python application for discovering accessible Coursera course outlines, extracting Reading lessons from an authenticated Microsoft Edge session, and turning the saved material into organized Word and PDF study notes.

Manually copying, screenshotting, and organizing course materials takes time away from studying. Course Extractor automates the repeatable parts while preserving module order, lesson order, and the original course outline in a JSON manifest.

> **Quick summary:** Enter a Coursera course URL, discover its accessible outline, extract pending Readings sequentially, resume interrupted work, and export course notes as `.docx` and `.pdf`.

## Table of Contents

- [Features](#features)
- [Architecture](#architecture)
- [Reading extraction workflow](#reading-extraction-workflow)
- [Project structure](#project-structure)
- [Installation and setup](#installation-and-setup)
- [Usage](#usage)
- [Course data and generated files](#course-data-and-generated-files)
- [Technology stack](#technology-stack)
- [Limitations and responsible use](#limitations-and-responsible-use)
- [Project value](#project-value)

## Features

- Connects Playwright to Microsoft Edge over the local Chrome DevTools Protocol (CDP) endpoint.
- Accepts a Coursera course URL and discovers the accessible course outline, including modules and ordered learning items.
- Classifies visible learning items such as Readings, Videos, assignments, quizzes, practice exercises, and other or unknown items.
- Saves course structure, ordering, URLs, types, completion information when available, and extraction statuses in `manifest.json`.
- Extracts pending Reading lessons sequentially, verifying the selected lesson page before saving.
- Skips Videos and other non-Reading items during Reading extraction while retaining those items and their positions in the manifest.
- Resumes from the saved manifest; already saved lessons are reused rather than duplicated.
- Reports progress and individual failures. Ordinary lesson failures do not stop the batch; authentication expiry pauses extraction so the user can restore the Edge session and resume.
- Stores lessons as JSON and saves accessible image assets in the course directory.
- Processes extracted Reading lessons in manifest order and generates one course-level Word document and PDF.
- Exports previously saved course notes without repeating discovery or extraction.
- Provides a CLI end-to-end workflow, a separate resume workflow, Reading-first discovery and bulk extraction options, and the existing direct URL extraction path.
- Preserves supported headings, paragraphs, lists, blockquotes, tables, code blocks, images, and captions. Lesson pages may expose hyperlink text and metadata; clickable links are not guaranteed in the current document exporters.

## Architecture

The CLI coordinates existing discovery, extraction, storage, document-processing, and export components. The manifest retains all discovered items, while only pending Readings enter the extraction pipeline.

```mermaid
flowchart LR
    U[User] --> URL[Coursera course URL]
    URL --> EDGE[Authenticated Microsoft Edge session]
    EDGE --> DISC[Course and module discovery]
    DISC --> MAN[Course manifest]
    MAN --> CLASS[Learning item classification]
    CLASS -->|Reading: pending| READ[Sequential Reading extraction]
    CLASS -->|Video: skipped| RETAIN[Keep item and position in manifest]
    CLASS -->|Assignment, quiz, practice, other, unknown| RETAIN
    READ --> VERIFY[Verify lesson identity]
    VERIFY --> SAVE[Save lesson JSON and accessible assets]
    SAVE --> PROC[Course document processing]
    PROC --> EXP[Word and PDF exporters]
    EXP --> OUT[Course-level study materials]
```

## Reading extraction workflow

Bulk extraction reads the saved manifest and processes pending Readings sequentially. A successful lesson is marked `extracted` only after its saved JSON has been verified. Ordinary failures are recorded and processing continues; an authentication expiry pauses the run and leaves remaining items pending.

```mermaid
flowchart TD
    START[Start new or resume workflow] --> LOAD[Load saved course manifest]
    LOAD --> FILTER[Select pending Reading items in manifest order]
    FILTER --> NEXT{Another pending Reading?}
    NEXT -->|Yes| OPEN[Open the lesson URL in authenticated Edge]
    OPEN --> ID[Verify page matches the expected lesson]
    ID -->|Verified| CONTENT[Extract accessible lesson content]
    CONTENT --> SAVE[Save and verify lesson JSON and assets]
    SAVE --> STATUS[Mark this Reading extracted]
    STATUS --> NEXT
    ID -->|Mismatch or ordinary failure| FAIL[Record failure; keep item pending]
    CONTENT -->|Ordinary failure| FAIL
    SAVE -->|Save or verification failure| FAIL
    FAIL --> NEXT
    OPEN -->|Authentication expired| PAUSE[Pause; restore Edge authentication]
    PAUSE --> PENDING[Leave unfinished items pending]
    NEXT -->|No| EXPORT[Generate course Word and PDF notes]
    PENDING --> RESUME[Next run reloads pending Readings only]
    RESUME --> LOAD
```

The course manifest and lesson files make the workflow resumable. Videos and other non-Reading items remain represented in the manifest but are not opened or extracted by the Reading workflow.

## Project structure

```text
.
├── app/
│   ├── __init__.py
│   ├── browser/
│   │   ├── __init__.py
│   │   └── session.py
│   ├── cli/
│   │   ├── __init__.py
│   │   └── commands.py
│   ├── core/
│   │   ├── __init__.py
│   │   └── config.py
│   ├── database/
│   │   └── __init__.py
│   ├── exporter/
│   │   ├── __init__.py
│   │   ├── document_processor.py
│   │   ├── export_manager.py
│   │   ├── pdf_exporter.py
│   │   └── word_exporter.py
│   ├── extractor/
│   │   ├── __init__.py
│   │   ├── content.py
│   │   ├── course_discovery.py
│   │   ├── image_assets.py
│   │   ├── lesson_schema.py
│   │   ├── reading_bulk.py
│   │   ├── reading_pilot.py
│   │   ├── url_extractor.py
│   │   └── url_session.py
│   ├── organizer/
│   │   ├── __init__.py
│   │   └── course_manager.py
│   └── workflow/
│       ├── __init__.py
│       └── course_workflow.py
├── config/
│   └── settings.json
├── data/
│   └── courses/                 # Generated course data (created as needed)
├── tests/
│   ├── fixtures/
│   │   ├── coursera_collapsible_modules.html
│   │   ├── coursera_course_outline.html
│   │   └── coursera_learning_environment.html
│   ├── test_browser_session.py
│   ├── test_cli_export.py
│   ├── test_content_selection.py
│   ├── test_course_discovery.py
│   ├── test_course_manifest.py
│   ├── test_course_reading_export.py
│   ├── test_course_workflow.py
│   ├── test_document_processor.py
│   ├── test_export_manager.py
│   ├── test_image_assets.py
│   ├── test_lesson_schema.py
│   ├── test_pdf_exporter.py
│   ├── test_reading_bulk.py
│   ├── test_reading_pilot.py
│   ├── test_url_session.py
│   ├── test_word_exporter.py
│   └── __init__.py
├── .env.example
├── .gitignore
├── main.py
├── requirements.txt
└── test_url_extractor.py
```

| Area | Purpose |
|---|---|
| `app/browser/` | Connects to and reuses the Edge CDP session. |
| `app/cli/` | Main menu, user prompts, progress updates, and reports. |
| `app/core/` | Loads project configuration and resolves paths. |
| `app/database/` | Package placeholder; course and lesson persistence currently uses JSON files. |
| `app/extractor/` | Course discovery, item classification, lesson extraction, image handling, schema normalization, and sequential Reading processing. |
| `app/organizer/` | Creates course storage, saves lessons and manifests, and avoids duplicate lesson files. |
| `app/workflow/` | Coordinates discovery, extraction, and export for new and resumed courses. |
| `app/exporter/` | Loads saved lessons, processes shared document models, and creates Word/PDF output. |
| `config/` | Runtime application and browser settings. |
| `data/courses/` | Generated manifests, lesson JSON, local assets, and course exports. |
| `tests/` | Unit tests and representative Coursera DOM fixtures. |

## Installation and setup

### Requirements

- Python 3.10 or newer is recommended.
- Microsoft Edge is required for authenticated course discovery and Reading extraction.
- A Coursera account with access to the course is required for protected content.

### Create the environment

From the repository directory, run these commands in Windows PowerShell:

```powershell
git clone https://github.com/Trusted99/CourseCapture-Personal-Edition.git
Set-Location CourseCapture-Personal-Edition
py -3 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks script activation, allow it only for the current terminal session and activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

The requirements are listed in `requirements.txt` without version pins. A separate `playwright install` step is not required for the Edge CDP workflow; Playwright connects to the installed Edge browser.

Run the automated tests with:

```powershell
python -m unittest discover -s tests -v
```

### Edge CDP and Coursera authentication

The browser settings are in [`config/settings.json`](config/settings.json). The current defaults are:

| Setting | Default | Meaning |
|---|---:|---|
| `browser.cdp_port` | `9222` | Local Edge debugging port. |
| `browser.profile_directory` | `null` | Uses the application's dedicated profile directory by default. |
| `browser.startup_timeout_seconds` | `25` | How long startup waits for the CDP endpoint. |
| `browser.initial_url` | `https://www.coursera.org` | Page opened if the application launches Edge. |

On Windows, the application checks for an existing CDP endpoint and launches Edge if needed, using loopback debugging (`127.0.0.1`), the configured port, and a dedicated profile. With the default configuration, that profile is `%LOCALAPPDATA%\CourseExtractor\EdgeProfile`. Sign in to Coursera in that Edge window before starting a protected-course workflow. The profile retains the browser's authentication state between runs; keep it private and do not commit or share it.

To use a different dedicated Edge profile, set `browser.profile_directory` to its absolute path in `config/settings.json`. Do not point it at a profile currently being used by another Edge process.

After Edge is running, verify CDP from PowerShell:

```powershell
$edgeInfo = Invoke-RestMethod -Uri "http://127.0.0.1:9222/json/version"
$edgeInfo.Browser
$edgeInfo.webSocketDebuggerUrl
```

The endpoint must respond before Playwright can attach. If you change `cdp_port`, use the matching port in the verification URL. Automatic Edge discovery and launch are Windows-oriented; on another operating system, the application can attach only if a compatible Edge CDP endpoint is already running.

The current workflows read settings from `config/settings.json`; a `.env` file is not required. `.env.example` is present in the repository but is not the browser or course-storage configuration.

## Usage

Start the interactive application from the repository root:

```powershell
python main.py
```

There are no command-line flags for course selection; workflows are selected from the interactive menu.

### Process a new Coursera course

1. Choose **6 — New Course Workflow** from the main menu.
2. Paste a Coursera course URL, such as `https://www.coursera.org/learn/course-name`.
3. The application validates the URL, connects to authenticated Edge, discovers and saves the outline, extracts pending Readings, and attempts both Word and PDF exports.
4. Review the progress, extraction counts, warnings, and generated-file paths shown in the final report.

If extraction is interrupted or authentication expires, sign in again in the same Edge profile and use the resume workflow.

### Resume an interrupted course

1. Choose **7 — Resume Course Workflow**.
2. Select the saved course manifest.
3. The application processes only Readings still marked `pending`, then exports the extracted Readings. It does not rediscover the course outline.

The standalone Reading extraction option is also available through **1 — New Course → 4 — Bulk Reading Extraction**. It extracts from a saved manifest without automatically exporting documents.

### Export an existing course without extraction

1. Choose **3 — Export Notes**.
2. Select a course, then **2 — Export existing course notes (no extraction)**.
3. Choose Word, PDF, or both.

For a course with a manifest, course-level export includes successfully extracted Reading lessons in manifest order. It does not run course discovery or lesson extraction. Courses without a manifest retain the legacy export behavior for valid saved lesson JSON files.

### Direct single-lesson URL extraction

Choose **1 — New Course → 1 — Direct URL Extraction**, enter a course name and a publicly accessible lesson URL, review the preview, and confirm whether to save. Coursera course overview URLs are routed to course discovery rather than saved as individual lessons. Protected pages may require the authenticated course workflow instead.

The other **New Course** options include authenticated Edge browser setup and Reading-first course discovery without starting the full end-to-end workflow.

## Course data and generated files

Course data is stored under `data/courses/` using a slug derived from the course title:

```text
data/courses/<course-slug>/
├── manifest.json
├── lessons/
│   └── <lesson-slug>_<content-hash>.json
├── assets/
│   └── <lesson-slug>_<content-hash>/
└── exports/
    ├── <course-slug>.docx
    ├── <course-slug>.pdf
    └── lessons/
```

The manifest records module and item order, lesson URLs, classifications, and statuses. Lesson JSON files contain the extracted content blocks and metadata. Accessible image assets are saved locally when available. Course documents are written to the course's `exports/` directory; individual lesson exports go under `exports/lessons/`. Existing export files are not silently overwritten; a numeric suffix is used when a filename already exists.

## Technology stack

| Technology | Use |
|---|---|
| Python | Application and workflow implementation. |
| Playwright | Browser automation and connection to the existing browser. |
| Microsoft Edge and CDP | Authenticated browser session and course access. |
| Requests | Retrieval of publicly accessible pages and images. |
| BeautifulSoup | Parsing publicly accessible HTML for direct URL extraction. |
| `python-docx` | Word document creation. |
| ReportLab | PDF generation. |
| Rich | Interactive terminal menus, progress, and reports. |
| JSON | Course manifests and saved lesson content. |
| `unittest` | Automated tests, including DOM fixtures and export tests. |
| `python-dotenv` | Listed in requirements; current workflow configuration is read from JSON, not `.env`. |

## Limitations and responsible use

- Protected course content requires valid Coursera access and an authenticated Edge session.
- Discovery and extraction depend on the outline and lesson content being accessible in the browser and exposed in a structure the application can identify. Course-page changes can affect discovery or extraction.
- Videos are intentionally skipped. The application does not transcribe or extract video content.
- Assignments, quizzes, practice activities, and unknown items are retained in the manifest but are not submitted, completed, or extracted by the Reading workflow.
- Lesson code is preserved as content where accessible, but it is never executed. Interactive editors may not expose their source in accessible page content, so their code is not guaranteed to be captured.
- Access controls are respected. The application does not enroll in courses, purchase access, bypass authentication, or circumvent DRM or browser security restrictions.
- Missing or inaccessible images may be reported and omitted from output. Hyperlink information may be available in saved lesson data, but current Word/PDF exporters do not guarantee clickable hyperlink rendering.
- Direct URL extraction is intended for publicly accessible pages; use the authenticated workflow for protected Coursera lessons.

## Project value

Course Extractor helps students and independent learners spend less time screenshotting and reformatting and more time studying. Its ordered manifests, reusable lesson JSON, local assets, and course-level Word/PDF notes provide a practical foundation for organized, durable study materials from accessible online courses.
