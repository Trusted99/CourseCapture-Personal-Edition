import json
import tempfile
import unittest
from pathlib import Path

from app.exporter.document_processor import (
    DocumentProcessingError,
    load_course,
    load_lesson_file,
)


class DocumentProcessorTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.course_directory = Path(self.temporary_directory.name) / "course"
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write_lesson(self, filename, lesson):
        path = self.lessons_directory / filename
        path.write_text(
            json.dumps(lesson, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path

    def test_loads_valid_lesson_metadata_and_content(self):
        lesson_path = self.write_lesson(
            "valid.json",
            {
                "title": "Valid lesson",
                "url": "https://example.test/lesson",
                "extracted_at": "2026-12-21T12:00:00+00:00",
                "source_type": "direct_url",
                "content_hash": "abc123",
                "word_count": 2,
                "blocks": [
                    {"type": "paragraph", "text": "Valid lesson."}
                ],
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.title, "Valid lesson")
        self.assertEqual(lesson.url, "https://example.test/lesson")
        self.assertEqual(lesson.source_type, "direct_url")
        self.assertEqual(lesson.content_hash, "abc123")
        self.assertEqual(lesson.word_count, 2)
        self.assertEqual(lesson.blocks[0].type, "paragraph")
        self.assertEqual(lesson.blocks[0].text, "Valid lesson.")

    def test_legacy_source_type_and_block_aliases_are_normalized(self):
        lesson_path = self.write_lesson(
            "legacy.json",
            {
                "title": "Legacy lesson",
                "url": "https://example.test/legacy",
                "blocks": [
                    {"type": "h1", "text": "Legacy title"},
                    {"type": "p", "text": "Legacy paragraph."},
                    {"type": "li", "text": "First item."},
                    {"type": "pre", "text": "  print('legacy')\n"},
                ],
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.source_type, "unknown")
        self.assertEqual(
            [block.type for block in lesson.blocks],
            ["heading", "paragraph", "list_item", "code"],
        )
        self.assertEqual(lesson.blocks[0].level, 1)
        self.assertEqual(lesson.blocks[2].text, "First item.")
        self.assertEqual(lesson.blocks[3].text, "  print('legacy')\n")
        self.assertTrue(lesson.content_hash)
        self.assertEqual(lesson.word_count, 7)

    def test_preserves_heading_levels_and_blockquote(self):
        lesson_path = self.write_lesson(
            "headings.json",
            {
                "blocks": [
                    {"type": "h2", "text": "Section"},
                    {"type": "heading", "level": 4, "text": "Subsection"},
                    {"type": "blockquote", "text": "Quoted material."},
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.blocks[0].level, 2)
        self.assertEqual(lesson.blocks[1].level, 4)
        self.assertEqual(lesson.blocks[2].type, "blockquote")
        self.assertEqual(lesson.title, "headings")

    def test_preserves_code_indentation_newlines_and_language(self):
        code = "    # comment\n\n\tprint('ready')\n"
        lesson_path = self.write_lesson(
            "code.json",
            {
                "blocks": [
                    {
                        "type": "pre",
                        "text": code,
                        "language": " Python ",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.blocks[0].type, "code")
        self.assertEqual(lesson.blocks[0].text, code)
        self.assertEqual(lesson.blocks[0].language, "python")

    def test_preserves_table_rows_empty_cells_headers_and_caption(self):
        rows = [["Name", "Score"], ["Ada", ""]]
        headers = [[True, True], [False, False]]
        lesson_path = self.write_lesson(
            "table.json",
            {
                "blocks": [
                    {
                        "type": "table",
                        "text": "ignored display text",
                        "data": rows,
                        "header_cells": headers,
                        "caption": "Exam results",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.blocks[0].rows, tuple(map(tuple, rows)))
        self.assertEqual(
            lesson.blocks[0].header_cells,
            tuple(map(tuple, headers)),
        )
        self.assertEqual(lesson.blocks[0].caption, "Exam results")

    def test_valid_local_image_path_is_resolved_and_metadata_retained(self):
        image_path = self.course_directory / "assets" / "diagram.jpg"
        image_path.parent.mkdir(parents=True)
        image_path.write_bytes(b"fixture image")
        lesson_path = self.write_lesson(
            "image.json",
            {
                "blocks": [
                    {
                        "type": "image",
                        "text": "Diagram caption",
                        "data": {"src": "https://example.test/diagram.jpg"},
                        "alt": "Diagram alt",
                        "caption": "Diagram caption",
                        "local_path": "assets/diagram.jpg",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)
        image = lesson.blocks[0]

        self.assertEqual(image.type, "image")
        self.assertEqual(image.alt_text, "Diagram alt")
        self.assertEqual(image.caption, "Diagram caption")
        self.assertEqual(image.source_url, "https://example.test/diagram.jpg")
        self.assertEqual(image.local_path, "assets/diagram.jpg")
        self.assertEqual(image.resolved_image_path, image_path.resolve())
        self.assertTrue(image.image_available)
        self.assertEqual(lesson.warnings, ())

    def test_image_path_outside_course_is_rejected(self):
        outside_path = Path(self.temporary_directory.name) / "outside.png"
        outside_path.write_bytes(b"outside")
        lesson_path = self.write_lesson(
            "outside-image.json",
            {
                "blocks": [
                    {
                        "type": "image",
                        "text": "",
                        "alt_text": "Safe description",
                        "caption": "Safe caption",
                        "local_path": "../outside.png",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)
        image = lesson.blocks[0]

        self.assertIsNone(image.resolved_image_path)
        self.assertFalse(image.image_available)
        self.assertEqual(image.alt_text, "Safe description")
        self.assertEqual(image.caption, "Safe caption")
        self.assertIn("outside the course directory", lesson.warnings[0].message)

    def test_missing_image_is_warning_and_keeps_description(self):
        lesson_path = self.write_lesson(
            "missing-image.json",
            {
                "blocks": [
                    {
                        "type": "image",
                        "text": "Flow chart",
                        "alt_text": "Process diagram",
                        "caption": "Steps in the process",
                        "local_path": "assets/not-found.png",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)
        image = lesson.blocks[0]

        self.assertIsNone(image.resolved_image_path)
        self.assertFalse(image.image_available)
        self.assertEqual(image.alt_text, "Process diagram")
        self.assertEqual(image.caption, "Steps in the process")
        self.assertIn("file is missing", lesson.warnings[0].message)

    def test_malformed_image_path_is_omitted_with_warning(self):
        lesson_path = self.write_lesson(
            "malformed-image-path.json",
            {
                "blocks": [
                    {
                        "type": "image",
                        "text": "Malformed path",
                        "alt_text": "Description is preserved",
                        "local_path": "\u0000invalid",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)
        image = lesson.blocks[0]

        self.assertIsNone(image.resolved_image_path)
        self.assertFalse(image.image_available)
        self.assertEqual(image.alt_text, "Description is preserved")
        self.assertIn("could not be resolved", lesson.warnings[0].message)

    def test_remote_image_is_not_fetched_during_processing(self):
        lesson_path = self.write_lesson(
            "remote-image.json",
            {
                "blocks": [
                    {
                        "type": "image",
                        "text": "Remote image",
                        "source_url": "https://example.test/image.png",
                        "local_path": "https://example.test/image.png",
                    }
                ]
            },
        )

        lesson = load_lesson_file(lesson_path, self.course_directory)
        image = lesson.blocks[0]

        self.assertEqual(image.source_url, "https://example.test/image.png")
        self.assertIsNone(image.resolved_image_path)
        self.assertFalse(image.image_available)
        self.assertIn("remote image paths are not loaded", lesson.warnings[0].message)

    def test_malformed_lesson_json_raises_actionable_processing_error(self):
        path = self.lessons_directory / "broken.json"
        path.write_text("{ broken json", encoding="utf-8")

        with self.assertRaisesRegex(
            DocumentProcessingError,
            "Unable to read broken.json",
        ):
            load_lesson_file(path, self.course_directory)

    def test_course_skips_malformed_files_and_reports_warnings(self):
        self.write_lesson(
            "good.json",
            {
                "title": "Good",
                "blocks": [{"type": "p", "text": "Valid."}],
            },
        )
        malformed = self.lessons_directory / "malformed.json"
        malformed.write_text("{broken", encoding="utf-8")
        invalid_shape = self.write_lesson(
            "invalid-shape.json",
            {"title": "No blocks list", "blocks": {}},
        )

        course = load_course(self.course_directory)

        self.assertEqual([lesson.title for lesson in course.lessons], ["Good"])
        self.assertEqual(len(course.warnings), 2)
        warning_paths = {warning.source_path.name for warning in course.warnings}
        self.assertEqual(
            warning_paths,
            {malformed.name, invalid_shape.name},
        )

    def test_course_lessons_have_deterministic_filename_order(self):
        self.write_lesson(
            "zeta.json",
            {"title": "Zeta", "blocks": [{"type": "p", "text": "Z."}]},
        )
        self.write_lesson(
            "Alpha.json",
            {"title": "Alpha", "blocks": [{"type": "p", "text": "A."}]},
        )
        self.write_lesson(
            "beta.json",
            {"title": "Beta", "blocks": [{"type": "p", "text": "B."}]},
        )

        first = load_course(self.course_directory)
        second = load_course(self.course_directory)

        self.assertEqual(
            [lesson.source_path.name for lesson in first.lessons],
            ["Alpha.json", "beta.json", "zeta.json"],
        )
        self.assertEqual(
            [lesson.source_path.name for lesson in first.lessons],
            [lesson.source_path.name for lesson in second.lessons],
        )

    def test_original_lesson_file_is_not_modified(self):
        lesson_path = self.write_lesson(
            "untouched.json",
            {
                "title": "Untouched",
                "blocks": [
                    {"type": "h2", "text": " Heading  "},
                    {"type": "p", "text": "  paragraph  "},
                ],
            },
        )
        original_bytes = lesson_path.read_bytes()

        lesson = load_lesson_file(lesson_path, self.course_directory)

        self.assertEqual(lesson.blocks[0].text, "Heading")
        self.assertEqual(lesson_path.read_bytes(), original_bytes)

    def test_invalid_table_structure_skips_lesson(self):
        lesson_path = self.write_lesson(
            "bad-table.json",
            {
                "blocks": [
                    {
                        "type": "table",
                        "text": "Bad table",
                        "data": ["not a row"],
                    }
                ]
            },
        )

        with self.assertRaisesRegex(
            DocumentProcessingError,
            "invalid rows",
        ):
            load_lesson_file(lesson_path, self.course_directory)


if __name__ == "__main__":
    unittest.main()
