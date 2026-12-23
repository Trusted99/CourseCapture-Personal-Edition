# Course Extractor 
### Turn Online Course Content into Organized, Printable Study Notes.

## Do You Really Have to Screenshot Everything?

Have you ever taken an online course and found yourself doing this?

- Taking dozens or hundreds of screenshots just to save lesson content.
- Manually copying paragraphs, headings and explanations into Microsoft Word.
- Reformatting copied content to make it readable.
- Struggling to preserve tables, code snippets, diagrams and images.
- Spending more time organizing course materials than actually studying them.

**What if you could automate that entire process?**

What if you could extract your online course lessons, organize the content, and generate a professional, printable study document using a single tool?

That is the problem **Course Extractor** is designed to solve.

Course Extractor is a Python-based application that automates the extraction, organization and document generation process for online learning materials.

Instead of manually capturing and rewriting lesson content, users can extract accessible course content, save it in a structured format, and export it into professionally formatted Microsoft Word or PDF documents.

**Learn more. Screenshot less. Study smarter.**

---

##  What Is Course Extractor?

Course Extractor is an automated course-content extraction and document-generation application built with Python.

It provides two extraction methods:

1. **Authenticated Browser Extraction:** Connects to an authenticated Microsoft Edge browser session using Playwright and Chrome DevTools Protocol (CDP), allowing users to extract course content available within their signed-in browser session.
2. **Direct URL Extraction:** Retrieves and extracts content from publicly accessible web pages using Requests and BeautifulSoup.

Extracted lessons are cleaned, structured, organized into course-specific folders and stored as JSON files.

The application then processes these saved lessons and generates editable Word documents and printable PDF study notes.

---

## Key Features

### 1. Multiple Extraction Methods

- Authenticated Microsoft Edge browser integration.
- Direct URL extraction for publicly accessible pages.
- Support for extracting individual lesson content.
- Shared content-processing structure across extraction methods.

### 2. Intelligent Content Extraction

Course Extractor goes beyond extracting plain text.

It is designed to preserve important lesson elements, including:

- Lesson titles and headings.
- Paragraphs and explanations.
- Ordered and unordered lists.
- Tables and their structure.
- Code blocks and formatting.
- Images and diagrams.
- Source URLs and extraction metadata.

### 3. Content Cleaning and Organization

- Identifies and removes unnecessary page content.
- Normalizes extracted content into a shared lesson structure.
- Detects duplicate lessons.
- Uses content hashing to identify changes.
- Organizes lessons into course-specific directories.
- Preserves image assets locally.

### 4. Professional Document Generation

Convert extracted course content into:

- Microsoft Word documents (.docx).
- PDF documents (.pdf).
- Both formats through a single export workflow.

Generated documents support:

- Structured headings.
- Readable paragraphs.
- Lists.
- Tables.
- Formatted code blocks.
- Images and captions.
- Page numbers, headers and footers.
- A4 page layout.

### 5. Course and Lesson Management

- Export individual lessons.
- Export complete courses.
- Select the preferred output format.
- Organize generated files into dedicated export directories.
- Avoid silently overwriting existing documents.
- Receive export reports and error messages.

---

## The  Architecture

Course Extractor follows a modular architecture. Extraction, content processing, storage, document generation and user interaction are separated into dedicated components.

This makes the application easier to maintain, test and extend.

### High-Level Architecture

```mermaid
flowchart TD
    A["User"] --> B["Course Extractor CLI"]

    B --> C{"Choose Extraction Method"}

    C --> D["Authenticated Edge Browser"]
    C --> E["Direct URL Extraction"]

    D --> F["Content Extraction Engine"]
    E --> F

    F --> G["Content Cleaning and Normalization"]
    G --> H["Shared Lesson Schema"]

    H --> I["Duplicate Detection and Content Hashing"]
    I --> J["Course Manager"]

    J --> K[("Structured JSON Storage")]
    J --> L[("Local Image Assets")]

    K --> M["Document Processor"]
    L --> M

    M --> N["Export Manager"]

    N --> O["Word Exporter"]
    N --> P["PDF Exporter"]

    O --> Q["Microsoft Word Document"]
    P --> R["Printable PDF Document"]

    Q --> S["Organized Course Exports"]
    R --> S
```

### Extraction Architecture

The application supports two independent content acquisition paths that feed into a shared processing pipeline.

```mermaid
flowchart TD
    A["User selects extraction method"]

    A --> B["Authenticated Browser Extraction"]
    A --> C["Direct URL Extraction"]

    B --> D["Playwright"]
    D --> E["Microsoft Edge CDP Session"]
    E --> F["Extract accessible lesson content"]

    C --> G["Requests"]
    G --> H["BeautifulSoup"]
    H --> I["Extract public HTML content"]

    F --> J["Shared Content Processing"]
    I --> J

    J --> K["Clean and Normalize Content"]
    K --> L["Extract headings, text, tables, code and images"]
    L --> M["Validate Lesson Structure"]
    M --> N["Save Structured Lesson JSON"]
```

### Document Generation Architecture

Once lessons have been saved, the export system takes over.

```mermaid
flowchart TD
    A["Saved Course Lessons"] --> B["Document Processor"]

    B --> C["Load and Validate Lesson Data"]
    C --> D["Normalize Content Blocks"]
    D --> E["Resolve Local Image Assets"]
    E --> F["LessonDocument / CourseDocument"]

    F --> G["Export Manager"]

    G --> H{"Requested Format"}

    H --> I["Word Exporter"]
    H --> J["PDF Exporter"]
    H --> K["Both Exporters"]

    I --> L[".docx"]
    J --> M[".pdf"]
    K --> L
    K --> M

    L --> N["Organized Export Directory"]
    M --> N

    N --> O["Export Report"]
```

---

## 🔄 How It Works

The complete workflow is designed to be straightforward.

| Stage | Process | Description |
|---|---|---|
| 1 | Course selection | Start a course extraction session. |
| 2 | Content extraction | Extract content using Edge or a public URL. |
| 3 | Content processing | Clean and normalize the extracted material. |
| 4 | Asset extraction | Preserve supported images and other local assets. |
| 5 | Storage | Save lesson data in structured JSON format. |
| 6 | Document processing | Prepare lessons for document generation. |
| 7 | Export | Generate Word, PDF or both. |
| 8 | Organization | Save documents in the relevant course export directory. |

---



## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| Python | Core application development |
| Playwright | Browser automation and authenticated session integration |
| Microsoft Edge | Authenticated browser environment |
| Chrome DevTools Protocol (CDP) | Connection to the running Edge session |
| Requests | Retrieving publicly accessible web pages |
| BeautifulSoup | HTML parsing and content extraction |
| python-docx | Microsoft Word document generation |
| ReportLab | PDF document generation |
| Rich | Interactive terminal interface |
| JSON | Structured lesson storage |
| unittest | Automated testing |
| Git and GitHub | Version control and project management |

---

## 🚀 Getting Started

### Prerequisites

Before installing the application, ensure you have:

- Python 3.10 or later.
- Git.
- Microsoft Edge for authenticated browser extraction.
- A computer running Windows, macOS or Linux, subject to the browser and dependency configuration.

### 1. Clone the Repository

```bash
git clone https://github.com/YOUR_USERNAME/course-extractor.git
cd course-extractor
```

Replace `YOUR_USERNAME` with your GitHub username.

### 2. Create a Virtual Environment

```bash
python -m venv venv
```

### 3. Activate the Virtual Environment

**Windows PowerShell:**

```powershell
.\venv\Scripts\Activate.ps1
```

**macOS/Linux:**

```bash
source venv/bin/activate
```

### 4. Install Dependencies

```bash
python -m pip install -r requirements.txt
```

### 5. Install the Playwright Browser Dependency

```bash
python -m playwright install chromium
```

### 6. Configure Environment Variables

If the application requires environment-specific settings, create your local `.env` file using `.env.example` as a reference.

Do not commit `.env` or sensitive credentials to GitHub.

### 7. Start the Application

```bash
python main.py
```

Follow the terminal menu to access the available extraction and export workflows.

---

## 📂 Where Are My Files Stored?

Course Extractor organizes content by course.

For example:

```text
data/
└── courses/
    └── python-programming/
        ├── lessons/
        │   ├── introduction.json
        │   ├── variables.json
        │   └── functions.json
        │
        ├── assets/
        │   └── lesson-images/
        │
        └── exports/
            ├── lessons/
            │   ├── introduction.docx
            │   ├── introduction.pdf
            │   ├── variables.docx
            │   └── variables.pdf
            │
            ├── python-programming.docx
            └── python-programming.pdf
```


## 💡 Why This Project Matters

It's a tool built for you, worry less, screenshot less, copy less and learn better!!!
