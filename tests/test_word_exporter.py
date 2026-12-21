import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from docx import Document

from app.exporter.document_processor import (
    CourseDocument,
    load_lesson_file,
)
from app.exporter.word_exporter import (
    export_course_to_word,
    export_lesson_to_word,
    export_to_word,
)


def _png_chunk(chunk_type, data):
    content = chunk_type + data
    return (
        struct.pack(">I", len(data))
        + content
        + struct.pack(">I", zlib.crc32(content) & 0xFFFFFFFF)
    )


def _one_pixel_png():
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixel = zlib.compress(b"\x00\x20\x80\xC0")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", pixel)
        + _png_chunk(b"IEND", b"")
    )


class WordExporterTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.course_directory = self.root / "course"
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def make_lesson(self, blocks, filename="lesson.json"):
        lesson_path = self.lessons_directory / filename
        lesson_path.write_text(
            json.dumps(
                {
                    "title": "Optics Fundamentals",
                    "url": "https://example.test/optics",
                    "extracted_at": "2026-12-21T12:00:00+00:00",
                    "source_type": "direct_url",
                    "content_hash": "fixture-hash",
                    "word_count": 10,
                    "blocks": blocks,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return load_lesson_file(lesson_path, self.course_directory)

    def test_creates_reopenable_word_document_with_titles_and_metadata(self):
        lesson = self.make_lesson(
            [{"type": "paragraph", "text": "Study content."}]
        )
        output_path = self.root / "nested" / "lesson.docx"

        result = export_lesson_to_word(
            lesson,
            output_path,
            course_title="Physics",
        )
        document = Document(result)
        paragraph_text = [paragraph.text for paragraph in document.paragraphs]

        self.assertTrue(result.is_file())
        self.assertEqual(document.core_properties.title, "Optics Fundamentals")
        self.assertIn("Physics", paragraph_text)
        self.assertIn("Optics Fundamentals", paragraph_text)
        self.assertIn("Source: https://example.test/optics", paragraph_text)
        self.assertIn(
            "Extracted: 2026-12-21T12:00:00+00:00",
            paragraph_text,
        )
        self.assertIn("Study content.", paragraph_text)

    def test_heading_hierarchy_uses_word_heading_styles(self):
        lesson = self.make_lesson(
            [
                {"type": "h1", "text": "Main topic"},
                {"type": "h3", "text": "Subtopic"},
            ]
        )
        output_path = export_lesson_to_word(
            lesson,
            self.root / "headings.docx",
        )
        document = Document(output_path)

        headings = [
            (paragraph.text, paragraph.style.name)
            for paragraph in document.paragraphs
            if paragraph.style.name.startswith("Heading")
        ]
        self.assertEqual(headings, [("Main topic", "Heading 1"), ("Subtopic", "Heading 3")])

    def test_paragraphs_ordered_and_unordered_lists_and_blockquotes_render(self):
        lesson = self.make_lesson(
            [
                {"type": "paragraph", "text": "Introductory paragraph."},
                {
                    "type": "list_item",
                    "text": "Ordered step.",
                    "data": {"ordered": True},
                },
                {
                    "type": "list_item",
                    "text": "Unordered point.",
                    "data": {"ordered": False},
                },
                {"type": "blockquote", "text": "Quoted passage."},
            ]
        )
        document = Document(
            export_lesson_to_word(lesson, self.root / "lists.docx")
        )
        paragraphs_by_text = {
            paragraph.text: paragraph for paragraph in document.paragraphs
        }

        self.assertEqual(
            paragraphs_by_text["Introductory paragraph."].style.name,
            "Normal",
        )
        self.assertEqual(
            paragraphs_by_text["Ordered step."].style.name,
            "List Number",
        )
        self.assertEqual(
            paragraphs_by_text["Unordered point."].style.name,
            "List Bullet",
        )
        self.assertEqual(
            paragraphs_by_text["Quoted passage."].style.name,
            "Quote",
        )

    def test_table_preserves_headers_empty_cells_and_caption(self):
        lesson = self.make_lesson(
            [
                {
                    "type": "table",
                    "text": "",
                    "data": [["Material", "Index"], ["Glass", ""]],
                    "header_cells": [[True, True], [False, False]],
                    "caption": "Refractive indices",
                }
            ]
        )
        document = Document(
            export_lesson_to_word(lesson, self.root / "table.docx")
        )

        self.assertEqual(len(document.tables), 1)
        table = document.tables[0]
        self.assertEqual(len(table.rows), 2)
        self.assertEqual(len(table.columns), 2)
        self.assertEqual(table.cell(0, 0).text, "Material")
        self.assertEqual(table.cell(1, 0).text, "Glass")
        self.assertEqual(table.cell(1, 1).text, "")
        self.assertTrue(table.cell(0, 0).paragraphs[0].runs[0].bold)
        self.assertIn(
            "Refractive indices",
            [paragraph.text for paragraph in document.paragraphs],
        )

    def test_code_indentation_line_breaks_and_language_are_preserved(self):
        code = "    # comment\n\n\tprint('ready')\n"
        lesson = self.make_lesson(
            [
                {
                    "type": "code",
                    "text": code,
                    "language": "python",
                }
            ]
        )
        document = Document(
            export_lesson_to_word(lesson, self.root / "code.docx")
        )
        code_paragraph = next(
            paragraph
            for paragraph in document.paragraphs
            if any(run.font.name == "Consolas" for run in paragraph.runs)
        )

        self.assertEqual(code_paragraph.text, code)
        self.assertEqual(code_paragraph.runs[0].font.name, "Consolas")
        self.assertIn("python", [paragraph.text for paragraph in document.paragraphs])

    def test_valid_local_image_is_embedded_with_alt_text_and_caption(self):
        image_path = self.course_directory / "assets" / "diagram.png"
        image_path.parent.mkdir(parents=True)
        image_path.write_bytes(_one_pixel_png())
        lesson = self.make_lesson(
            [
                {
                    "type": "image",
                    "text": "Optics diagram",
                    "alt_text": "Light ray diagram",
                    "caption": "Refraction at an interface",
                    "local_path": "assets/diagram.png",
                }
            ]
        )

        document = Document(
            export_lesson_to_word(lesson, self.root / "image.docx")
        )

        self.assertEqual(len(document.inline_shapes), 1)
        image_description = document.inline_shapes[0]._inline.docPr.get("descr")
        self.assertEqual(image_description, "Light ray diagram")
        self.assertIn(
            "Refraction at an interface",
            [paragraph.text for paragraph in document.paragraphs],
        )

    def test_missing_image_keeps_description_and_does_not_abort_export(self):
        lesson = self.make_lesson(
            [
                {
                    "type": "image",
                    "text": "Unavailable diagram",
                    "alt_text": "Cell diagram",
                    "caption": "A labelled cell",
                    "local_path": "assets/missing.png",
                },
                {"type": "paragraph", "text": "Content after the image."},
            ]
        )

        document = Document(
            export_lesson_to_word(lesson, self.root / "missing-image.docx")
        )
        paragraph_text = [paragraph.text for paragraph in document.paragraphs]

        self.assertEqual(len(document.inline_shapes), 0)
        self.assertTrue(
            any("Image unavailable: Cell diagram" in text for text in paragraph_text)
        )
        self.assertIn("A labelled cell", paragraph_text)
        self.assertIn("Content after the image.", paragraph_text)

    def test_mixed_content_blocks_export_together(self):
        lesson = self.make_lesson(
            [
                {"type": "heading", "level": 2, "text": "Section"},
                {"type": "paragraph", "text": "Text."},
                {"type": "list_item", "text": "Point."},
                {"type": "blockquote", "text": "Quote."},
                {"type": "code", "text": "x = 1\n"},
                {
                    "type": "table",
                    "text": "",
                    "data": [["A"], ["B"]],
                },
                {"type": "image", "text": "Image", "alt_text": "Alt text"},
            ]
        )

        output_path = export_to_word(
            lesson,
            self.root / "mixed.docx",
            course_title="Science",
        )
        document = Document(output_path)
        styles = [paragraph.style.name for paragraph in document.paragraphs]

        self.assertTrue(output_path.is_file())
        self.assertIn("Heading 2", styles)
        self.assertIn("List Bullet", styles)
        self.assertIn("Quote", styles)
        self.assertIn("Consolas", [run.font.name for p in document.paragraphs for run in p.runs])
        self.assertEqual(len(document.tables), 1)
        self.assertTrue(
            any("Image unavailable: Alt text" in p.text for p in document.paragraphs)
        )

    def test_course_export_combines_lessons_with_title_and_page_number_field(self):
        first = self.make_lesson(
            [{"type": "paragraph", "text": "First lesson text."}],
            filename="first.json",
        )
        second = self.make_lesson(
            [{"type": "paragraph", "text": "Second lesson text."}],
            filename="second.json",
        )
        course = CourseDocument(
            title="Physics",
            course_directory=self.course_directory,
            lessons=(first, second),
        )

        output_path = export_course_to_word(
            course,
            self.root / "course.docx",
        )
        document = Document(output_path)
        paragraph_text = [paragraph.text for paragraph in document.paragraphs]

        self.assertIn("Physics", paragraph_text)
        self.assertEqual(
            paragraph_text.count("Optics Fundamentals"),
            2,
        )
        self.assertIn("First lesson text.", paragraph_text)
        self.assertIn("Second lesson text.", paragraph_text)
        self.assertIn(
            "PAGE",
            document.sections[0].footer._element.xml,
        )

    def test_rejects_non_docx_output_extension(self):
        lesson = self.make_lesson(
            [{"type": "paragraph", "text": "Text."}]
        )

        with self.assertRaisesRegex(ValueError, r"\.docx"):
            export_lesson_to_word(lesson, self.root / "notes.pdf")


if __name__ == "__main__":
    unittest.main()
