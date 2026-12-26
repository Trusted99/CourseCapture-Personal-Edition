import json
import tempfile
import unittest
from pathlib import Path

from docx import Document

from app.exporter.document_processor import load_course_from_manifest
from app.exporter.export_manager import export_course

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class CourseReadingExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.course_directory = Path(self.temporary_directory.name) / "course"
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)
        self.course_url = "https://example.test/course"
        self.manifest = {
            "course_title": "Reading Course",
            "course_id": "reading-course",
            "course_url": self.course_url,
            "discovered_at": "2026-12-25T12:00:00+00:00",
            "modules": [],
        }

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write_lesson(self, title, url, text, filename=None, blocks=None):
        filename = filename or f"{title.lower().replace(' ', '-')}.json"
        path = self.lessons_directory / filename
        path.write_text(
            json.dumps(
                {
                    "title": title,
                    "url": url,
                    "blocks": blocks
                    or [{"type": "paragraph", "text": text}],
                }
            ),
            encoding="utf-8",
        )
        return path

    def add_module(self, title, order, items):
        self.manifest["modules"].append(
            {
                "module_title": title,
                "module_order": order,
                "items": items,
            }
        )

    def save_manifest(self):
        (self.course_directory / "manifest.json").write_text(
            json.dumps(self.manifest),
            encoding="utf-8",
        )

    def reading(self, title, url, order, status="extracted"):
        return {
            "title": title,
            "type": "reading",
            "url": url,
            "status": status,
            "item_order": order,
        }

    def test_exports_only_extracted_readings_in_manifest_order_and_hierarchy(self):
        first_url = "https://example.test/reading/first"
        earlier_url = "https://example.test/reading/earlier"
        later_url = "https://example.test/reading/later"
        self.write_lesson("First Reading", first_url, "First lesson text.")
        self.write_lesson("Earlier Reading", earlier_url, "Earlier lesson text.")
        self.write_lesson("Later Reading", later_url, "Later lesson text.")
        self.write_lesson(
            "Course Overview",
            self.course_url,
            "Overview must not appear in manifest-based notes.",
        )
        self.add_module(
            "Module 2",
            2,
            [
                self.reading("Later Reading", later_url, 2),
                self.reading("Earlier Reading", earlier_url, 1),
                {
                    "title": "A Video",
                    "type": "video",
                    "url": "https://example.test/video",
                    "status": "extracted",
                    "item_order": 3,
                },
                self.reading(
                    "Pending Reading",
                    "https://example.test/reading/pending",
                    4,
                    status="pending",
                ),
                {
                    "title": "An Assignment",
                    "type": "assignment",
                    "url": "https://example.test/assignment",
                    "status": "extracted",
                    "item_order": 5,
                },
            ],
        )
        self.add_module(
            "Module 1",
            1,
            [self.reading("First Reading", first_url, 1)],
        )
        self.save_manifest()

        course = load_course_from_manifest(self.course_directory)
        self.assertEqual(
            [module.title for module in course.modules],
            ["Module 1", "Module 2"],
        )
        self.assertEqual(
            [lesson.title for lesson in course.lessons],
            ["First Reading", "Earlier Reading", "Later Reading"],
        )

        result = export_course(self.course_directory, format="both")
        self.assertTrue(result.success, result.failed_formats)
        self.assertEqual(
            result.successful_paths["word"].name,
            "reading-course.docx",
        )
        self.assertEqual(
            result.successful_paths["pdf"].name,
            "reading-course.pdf",
        )

        document = Document(result.successful_paths["word"])
        heading_entries = [
            (paragraph.text, paragraph.style.name)
            for paragraph in document.paragraphs
            if paragraph.style.name.startswith("Heading")
        ]
        self.assertEqual(
            heading_entries,
            [
                ("Module 1", "Heading 1"),
                ("First Reading", "Heading 2"),
                ("Module 2", "Heading 1"),
                ("Earlier Reading", "Heading 2"),
                ("Later Reading", "Heading 2"),
            ],
        )
        word_text = "\n".join(
            paragraph.text for paragraph in document.paragraphs
        )
        self.assertIn("Course URL: " + self.course_url, word_text)
        self.assertIn("Course ID: reading-course", word_text)
        self.assertNotIn("Overview must not appear", word_text)
        self.assertNotIn("Pending Reading", word_text)
        self.assertNotIn("A Video", word_text)
        self.assertNotIn("An Assignment", word_text)

        pdf_path = result.successful_paths["pdf"]
        self.assertTrue(pdf_path.is_file())
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-"))
        if PdfReader is not None:
            pdf_text = "\n".join(
                page.extract_text() or ""
                for page in PdfReader(str(pdf_path)).pages
            )
            self.assertLess(
                pdf_text.index("Module 1"),
                pdf_text.index("Module 2"),
            )
            self.assertLess(
                pdf_text.index("Earlier Reading"),
                pdf_text.index("Later Reading"),
            )
            self.assertNotIn("Overview must not appear", pdf_text)

    def test_missing_lesson_and_image_are_reported_without_aborting_exports(self):
        available_url = "https://example.test/reading/available"
        self.write_lesson(
            "Available Reading",
            available_url,
            "Still exported.",
            blocks=[
                {
                    "type": "image",
                    "text": "Diagram",
                    "alt_text": "Missing diagram description",
                    "caption": "Diagram caption",
                    "local_path": "assets/missing.png",
                },
                {"type": "paragraph", "text": "Still exported."},
            ],
        )
        self.add_module(
            "Module 1",
            1,
            [
                self.reading("Missing Reading", "https://example.test/missing", 1),
                self.reading("Available Reading", available_url, 2),
            ],
        )
        self.save_manifest()

        result = export_course(self.course_directory, format="both")

        self.assertTrue(result.success, result.failed_formats)
        self.assertTrue(
            any("Missing Reading" in warning for warning in result.warnings)
        )
        self.assertTrue(
            any("local image file is missing" in warning for warning in result.warnings)
        )
        word_text = "\n".join(
            paragraph.text
            for paragraph in Document(result.successful_paths["word"]).paragraphs
        )
        self.assertIn("Image unavailable: Missing diagram description", word_text)
        self.assertIn("Diagram caption", word_text)
        self.assertIn("Still exported.", word_text)
        self.assertTrue(result.successful_paths["pdf"].is_file())

    def test_manifest_without_extracted_readings_does_not_export_other_items(self):
        self.add_module(
            "Module 1",
            1,
            [
                self.reading(
                    "Pending Reading",
                    "https://example.test/pending",
                    1,
                    status="pending",
                ),
                {
                    "title": "Video",
                    "type": "video",
                    "url": "https://example.test/video",
                    "status": "skipped",
                    "item_order": 2,
                },
            ],
        )
        self.write_lesson("Course Overview", self.course_url, "Overview.")
        self.save_manifest()

        result = export_course(self.course_directory, format="both")

        self.assertFalse(result.success)
        self.assertIn(
            "no successfully extracted Reading lessons",
            result.failed_formats["word"],
        )
        self.assertFalse((self.course_directory / "exports").exists())

    def test_additional_material_export_selection_preserves_manifest_order(self):
        reading_url = "https://example.test/reading/first"
        assignment_url = "https://example.test/assignment/one"
        quiz_url = "https://example.test/quiz/one"
        practice_url = "https://example.test/practice/one"
        other_url = "https://example.test/discussion/one"
        unknown_url = "https://example.test/unknown/one"
        self.write_lesson("Reading One", reading_url, "Reading text.")
        self.write_lesson("Assignment One", assignment_url, "Assignment prompt.")
        self.write_lesson("Quiz One", quiz_url, "Quiz instructions.")
        self.write_lesson("Practice One", practice_url, "Practice prompt.")
        self.write_lesson("Discussion One", other_url, "Discussion prompt.")
        self.write_lesson("Unknown One", unknown_url, "Unknown material.")
        self.add_module(
            "Module 1",
            1,
            [
                self.reading("Reading One", reading_url, 1),
                {
                    "title": "Assignment One",
                    "type": "assignment",
                    "url": assignment_url,
                    "status": "extracted",
                    "item_order": 2,
                },
                {
                    "title": "Quiz One",
                    "type": "quiz",
                    "url": quiz_url,
                    "status": "extracted",
                    "item_order": 3,
                },
                {
                    "title": "Practice One",
                    "type": "practice_exercise",
                    "url": practice_url,
                    "status": "extracted",
                    "item_order": 4,
                },
                {
                    "title": "Discussion One",
                    "type": "other",
                    "url": other_url,
                    "status": "extracted",
                    "item_order": 5,
                },
                {
                    "title": "Unknown One",
                    "type": "unknown",
                    "url": unknown_url,
                    "status": "extracted",
                    "item_order": 6,
                },
            ],
        )
        self.save_manifest()

        reading_only = load_course_from_manifest(self.course_directory)
        self.assertEqual(
            [lesson.title for lesson in reading_only.lessons],
            ["Reading One"],
        )

        selected = load_course_from_manifest(
            self.course_directory,
            include_types={"reading", "assignment", "quiz"},
        )
        self.assertEqual(
            [lesson.title for lesson in selected.lessons],
            [
                "Reading One",
                "Assignment: Assignment One",
                "Quiz: Quiz One",
            ],
        )

        result = export_course(
            self.course_directory,
            format="both",
            include_types={
                "reading",
                "assignment",
                "quiz",
                "practice_exercise",
            },
        )
        self.assertTrue(result.success, result.failed_formats)
        word_text = "\n".join(
            paragraph.text
            for paragraph in Document(result.successful_paths["word"]).paragraphs
        )
        self.assertLess(
            word_text.index("Assignment: Assignment One"),
            word_text.index("Quiz: Quiz One"),
        )
        self.assertIn("Practice Exercise: Practice One", word_text)
        self.assertNotIn("Discussion One", word_text)
        self.assertNotIn("Unknown One", word_text)


if __name__ == "__main__":
    unittest.main()
