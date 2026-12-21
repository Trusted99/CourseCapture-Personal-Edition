import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document

from app.exporter.document_processor import load_course, load_lesson_file
from app.exporter.export_manager import export_course, export_lesson

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class ExportManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.course_directory = (
            self.root / "data" / "courses" / "physics-basics"
        )
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write_lesson(
        self,
        filename="optics-fundamentals_abc123.json",
        title="Optics Fundamentals",
        text="Study content.",
    ):
        path = self.lessons_directory / filename
        path.write_text(
            json.dumps(
                {
                    "title": title,
                    "url": "https://example.test/lesson",
                    "extracted_at": "2026-12-21T12:00:00+00:00",
                    "blocks": [{"type": "paragraph", "text": text}],
                }
            ),
            encoding="utf-8",
        )
        return path

    def assert_successful_pdf(self, path, expected_text=None):
        self.assertTrue(path.is_file())
        self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
        if PdfReader is not None and expected_text:
            text = "\n".join(
                page.extract_text() or ""
                for page in PdfReader(str(path)).pages
            )
            self.assertIn(expected_text, text)

    def test_individual_lesson_word_export(self):
        self.write_lesson()

        result = export_lesson(
            self.course_directory,
            "Optics Fundamentals",
            format="word",
        )

        output = result.successful_paths["word"]
        document = Document(output)
        self.assertTrue(result.success)
        self.assertEqual(result.target, "lesson")
        self.assertEqual(result.lesson_name, "Optics Fundamentals")
        self.assertEqual(output.parent, self.course_directory / "exports" / "lessons")
        self.assertTrue(any("Study content." in p.text for p in document.paragraphs))

    def test_individual_lesson_pdf_export(self):
        self.write_lesson()

        result = export_lesson(
            self.course_directory,
            "optics-fundamentals_abc123.json",
            format="pdf",
        )

        output = result.successful_paths["pdf"]
        self.assertTrue(result.success)
        self.assertEqual(output.name, "optics-fundamentals.pdf")
        self.assert_successful_pdf(output, "Study content.")

    def test_individual_lesson_exports_both_formats_with_matching_names(self):
        self.write_lesson()

        result = export_lesson(
            self.course_directory,
            "Optics Fundamentals",
            format="both",
        )

        self.assertTrue(result.success)
        self.assertEqual(set(result.successful_paths), {"word", "pdf"})
        self.assertEqual(
            result.successful_paths["word"].stem,
            result.successful_paths["pdf"].stem,
        )

    def test_course_word_export(self):
        self.write_lesson(
            "02-second.json",
            title="Second Lesson",
            text="Second course lesson.",
        )
        self.write_lesson(
            "01-first.json",
            title="First Lesson",
            text="First course lesson.",
        )

        result = export_course(self.course_directory, format="word")

        output = result.successful_paths["word"]
        paragraphs = [
            paragraph.text for paragraph in Document(output).paragraphs
        ]
        self.assertTrue(result.success)
        self.assertEqual(result.target, "course")
        self.assertEqual(output.parent, self.course_directory / "exports")
        self.assertLess(paragraphs.index("First Lesson"), paragraphs.index("Second Lesson"))

    def test_course_pdf_export(self):
        self.write_lesson(title="Only Lesson", text="Course PDF content.")

        result = export_course(self.course_directory, format="pdf")

        output = result.successful_paths["pdf"]
        self.assertTrue(result.success)
        self.assertEqual(output.name, "physics-basics.pdf")
        self.assert_successful_pdf(output, "Course PDF content.")

    def test_course_exports_both_formats(self):
        self.write_lesson()

        result = export_course(self.course_directory, format="both")

        self.assertTrue(result.success)
        self.assertEqual(set(result.successful_paths), {"word", "pdf"})
        self.assertEqual(
            result.successful_paths["word"].stem,
            result.successful_paths["pdf"].stem,
        )

    def test_identifier_uses_existing_course_slug_convention(self):
        self.write_lesson()
        courses_root = self.root / "data" / "courses"

        with patch(
            "app.exporter.export_manager.get_project_path",
            return_value=courses_root,
        ):
            result = export_course("Physics Basics", format="word")

        self.assertTrue(result.success)
        self.assertTrue(
            (self.course_directory / "exports" / "physics-basics.docx").is_file()
        )

    def test_collisions_get_incremented_names_without_overwriting(self):
        self.write_lesson()
        output_directory = self.course_directory / "exports" / "lessons"
        output_directory.mkdir(parents=True)
        existing_word = output_directory / "optics-fundamentals.docx"
        existing_pdf = output_directory / "optics-fundamentals.pdf"
        existing_word.write_bytes(b"keep existing Word export")
        existing_pdf.write_bytes(b"keep existing PDF export")

        result = export_lesson(
            self.course_directory,
            "Optics Fundamentals",
            format="both",
        )

        self.assertTrue(result.success)
        self.assertEqual(
            result.successful_paths["word"].name,
            "optics-fundamentals_2.docx",
        )
        self.assertEqual(
            result.successful_paths["pdf"].name,
            "optics-fundamentals_2.pdf",
        )
        self.assertEqual(existing_word.read_bytes(), b"keep existing Word export")
        self.assertEqual(existing_pdf.read_bytes(), b"keep existing PDF export")

    def test_unsupported_format_returns_clear_failure(self):
        result = export_course(self.course_directory, format="html")

        self.assertFalse(result.success)
        self.assertEqual(result.status, "failed")
        self.assertIn("html", result.failed_formats)
        self.assertIn("word", result.failed_formats["html"])
        self.assertIn("pdf", result.failed_formats["html"])

    def test_word_success_is_preserved_when_pdf_export_fails(self):
        self.write_lesson()

        with patch(
            "app.exporter.export_manager.export_course_to_pdf",
            side_effect=RuntimeError("PDF backend unavailable"),
        ):
            result = export_course(self.course_directory, format="both")

        self.assertFalse(result.success)
        self.assertEqual(result.status, "partial")
        self.assertIn("word", result.successful_paths)
        self.assertIn("pdf", result.failed_formats)
        self.assertIn(
            "PDF backend unavailable",
            result.failed_formats["pdf"],
        )
        self.assertTrue(result.successful_paths["word"].is_file())
        self.assertFalse(
            (self.course_directory / "exports" / "physics-basics.pdf").exists()
        )

    def test_pdf_success_is_preserved_when_word_export_fails(self):
        self.write_lesson()

        with patch(
            "app.exporter.export_manager.export_course_to_word",
            side_effect=RuntimeError("Word backend unavailable"),
        ):
            result = export_course(self.course_directory, format="both")

        self.assertFalse(result.success)
        self.assertEqual(result.status, "partial")
        self.assertIn("pdf", result.successful_paths)
        self.assertIn("word", result.failed_formats)
        self.assertIn(
            "Word backend unavailable",
            result.failed_formats["word"],
        )
        self.assertTrue(result.successful_paths["pdf"].is_file())
        self.assertFalse(
            (self.course_directory / "exports" / "physics-basics.docx").exists()
        )

    def test_malformed_course_lessons_are_skipped_with_warnings(self):
        self.write_lesson()
        (self.lessons_directory / "broken.json").write_text(
            "{not json",
            encoding="utf-8",
        )

        result = export_course(self.course_directory, format="word")

        self.assertTrue(result.success)
        self.assertTrue(result.warnings)
        self.assertIn("broken.json", result.warnings[0])

    def test_course_is_processed_once_for_both_formats(self):
        self.write_lesson()

        with patch(
            "app.exporter.export_manager.load_course",
            wraps=load_course,
        ) as processor:
            result = export_course(self.course_directory, format="both")

        self.assertTrue(result.success)
        processor.assert_called_once()

    def test_lesson_is_processed_once_for_both_formats(self):
        lesson_path = self.write_lesson()

        with patch(
            "app.exporter.export_manager.load_lesson_file",
            wraps=load_lesson_file,
        ) as processor:
            result = export_lesson(
                self.course_directory,
                lesson_path,
                format="both",
            )

        self.assertTrue(result.success)
        processor.assert_called_once()

    def test_invalid_course_and_lesson_return_structured_failures(self):
        invalid_course = self.root / "missing-course"
        course_result = export_course(invalid_course, format="word")
        self.write_lesson()
        lesson_result = export_lesson(
            self.course_directory,
            "missing-lesson",
            format="pdf",
        )

        self.assertFalse(course_result.success)
        self.assertIn("word", course_result.failed_formats)
        self.assertFalse(invalid_course.exists())
        self.assertFalse(lesson_result.success)
        self.assertIn("pdf", lesson_result.failed_formats)

    def test_lesson_path_outside_course_is_rejected(self):
        outside_lesson = self.root / "outside.json"
        outside_lesson.write_text(
            json.dumps(
                {
                    "title": "Outside Lesson",
                    "blocks": [{"type": "paragraph", "text": "Not exported."}],
                }
            ),
            encoding="utf-8",
        )

        result = export_lesson(
            self.course_directory,
            outside_lesson,
            format="word",
        )

        self.assertFalse(result.success)
        self.assertIn("inside the selected course", result.failed_formats["word"])

    def test_successful_output_paths_are_returned_as_paths(self):
        self.write_lesson()

        result = export_lesson(
            self.course_directory,
            "Optics Fundamentals",
            format="both",
        )

        self.assertEqual(
            set(result.successful_paths),
            {"word", "pdf"},
        )
        self.assertTrue(all(path.is_absolute() for path in result.successful_paths.values()))


if __name__ == "__main__":
    unittest.main()
