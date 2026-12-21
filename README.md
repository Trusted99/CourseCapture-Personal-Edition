# Course Extractor

A Python-based terminal application for extracting,
organizing and converting online course learning
materials into printable study documents.

## Features

- Guided browser-based extraction
- Course and module organization
- Text and image extraction
- Duplicate content detection
- AI-assisted study notes
- PDF and Word document generation

## Technology Stack

- Python
- Playwright
- BeautifulSoup
- SQLite
- Tesseract OCR
- python-docx
- ReportLab

## Installation

1. Clone or download the project.
2. Create a Python virtual environment:

   ```sh
   python -m venv venv
   ```

3. Install project dependencies, including `python-docx`:

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

   On macOS or Linux, use:

   ```sh
   ./venv/bin/python -m pip install -r requirements.txt
   ```

4. Run the application:

   ```powershell
   .\venv\Scripts\python.exe main.py
   ```

   On macOS or Linux:

   ```sh
   ./venv/bin/python main.py
   ```