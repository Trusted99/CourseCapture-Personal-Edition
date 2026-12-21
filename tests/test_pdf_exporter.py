import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from app.exporter.document_processor import (
    CourseDocument,
    load_lesson_file,
)
from app.exporter.pdf_exporter import (
    export_course_to_pdf,
    export_lesson_to_pdf,
    export_to_pdf,
)

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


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


class PDFExporterTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.course_directory = self.root / "course"
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def make_lesson(self, blocks, title="Optics Fundamentals", filename="lesson.json"):
        lesson_path = self.lessons_directory / filename
        lesson_path.write_text(
            json.dumps(
                {
                    "title": title,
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

    def read_pdf(self, path):
        if PdfReader is not None:
            reader = PdfReader(str(path))
            return reader, "\n".join(
                page.extract_text() or "" for page in reader.pages
            )

        data = path.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", data[-1024:])
        self.skipTest("Install pypdf to inspect generated PDF content.")

    def test_creates_readable_pdf_with_course_lesson_titles_and_metadata(self):
        lesson = self.make_lesson(
            [{"type": "paragraph", "text": "Study content."}]
        )
        output = export_lesson_to_pdf(
            lesson,
            self.root / "nested" / "lesson.pdf",
            course_title="Physics",
        )

        reader, text = self.read_pdf(output)

        self.assertTrue(output.is_file())
        self.assertGreater(output.stat().st_size, 0)
        self.assertIn("Physics", text)
        self.assertIn("Optics Fundamentals", text)
        self.assertIn("https://example.test/optics", text)
        self.assertIn("2026-12-21T12:00:00+00:00", text)
        self.assertIn("Study content.", text)
        if reader is not None:
            self.assertEqual(len(reader.pages), 1)

    def test_renders_headings_paragraphs_and_escaped_special_characters(self):
        lesson = self.make_lesson(
            [
                {"type": "h2", "text": "Energy & <matter>"},
                {"type": "paragraph", "text": "Use x < y and A & B."},
            ]
        )
        _, text = self.read_pdf(
            export_to_pdf(lesson, self.root / "headings.pdf")
        )

        self.assertIn("Energy & <matter>", text)
        self.assertIn("Use x < y and A & B.", text)

    def test_renders_ordered_and_unordered_lists(self):
        lesson = self.make_lesson(
            [
                {
                    "type": "list_item",
                    "text": "First numbered step",
                    "data": {"ordered": True},
                },
                {
                    "type": "list_item",
                    "text": "Second numbered step",
                    "data": {"ordered": True},
                },
                {
                    "type": "list_item",
                    "text": "An unordered point",
                    "data": {"ordered": False},
                },
            ]
        )
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "lists.pdf")
        )

        self.assertIn("First numbered step", text)
        self.assertIn("Second numbered step", text)
        self.assertIn("An unordered point", text)
        self.assertIn("1.", text)
        self.assertIn("2.", text)

    def test_renders_blockquotes_distinctly_and_preserves_quote_text(self):
        lesson = self.make_lesson(
            [{"type": "blockquote", "text": "A quoted passage."}]
        )
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "quote.pdf")
        )

        self.assertIn("A quoted passage.", text)

    def test_renders_table_headers_captions_and_empty_cells(self):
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
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "table.pdf")
        )

        self.assertIn("Material", text)
        self.assertIn("Index", text)
        self.assertIn("Glass", text)
        self.assertIn("Refractive indices", text)

    def test_long_table_spans_pages_and_repeats_header(self):
        rows = [["Column heading"]] + [
            [f"Table row {index:03d} with enough explanatory text"]
            for index in range(100)
        ]
        lesson = self.make_lesson(
            [
                {
                    "type": "table",
                    "text": "",
                    "data": rows,
                    "header_cells": [[True]] + [[False] for _ in rows[1:]],
                }
            ]
        )
        output = export_lesson_to_pdf(lesson, self.root / "long-table.pdf")
        reader, text = self.read_pdf(output)

        self.assertIn("Table row 000", text)
        self.assertIn("Table row 099", text)
        if reader is not None:
            self.assertGreater(len(reader.pages), 1)
            header_page_count = sum(
                "Column heading" in (page.extract_text() or "")
                for page in reader.pages
            )
            self.assertGreater(header_page_count, 1)

    def test_oversized_table_row_splits_across_pages(self):
        long_cell = " ".join(
            f"cellword{index:04d}"
            for index in range(3000)
        )
        lesson = self.make_lesson(
            [
                {
                    "type": "table",
                    "text": "",
                    "data": [["Column heading"], [long_cell]],
                    "header_cells": [[True], [False]],
                }
            ]
        )
        reader, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "oversized-row.pdf")
        )

        self.assertIn("cellword0000", text)
        self.assertIn("cellword2999", text)
        if reader is not None:
            self.assertGreater(len(reader.pages), 1)

    def test_code_symbols_indentation_and_line_breaks_are_retained(self):
        code = "    # comment: <tag> & value\n\n\tprint('ready!')\n"
        lesson = self.make_lesson(
            [{"type": "code", "text": code, "language": "python"}]
        )
        reader, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "code.pdf")
        )

        self.assertIn("Language: python", text)
        self.assertIn("    # comment:", text)
        self.assertIn("print('ready!')", text)
        self.assertIn("<tag>", text)
        self.assertIn("& value", text)
        self.assertLess(text.index("# comment:"), text.index("print('ready!')"))
        if reader is not None:
            code_line_positions = []

            def capture_code_lines(fragment, _, text_matrix, __, ___):
                if "# comment:" in fragment or "print('ready!')" in fragment:
                    code_line_positions.append(text_matrix[5])

            reader.pages[0].extract_text(visitor_text=capture_code_lines)
            self.assertEqual(len(code_line_positions), 2)
            self.assertGreater(
                abs(code_line_positions[0] - code_line_positions[1]),
                15,
            )

    def test_unsupported_unicode_characters_do_not_abort_export(self):
        lesson = self.make_lesson(
            [{"type": "paragraph", "text": "Greek Ω and unsupported emoji 😀."}]
        )
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "unicode.pdf")
        )

        self.assertIn("Greek Ω", text)
        self.assertIn("unsupported emoji", text)

    def test_long_code_line_is_wrapped_and_remains_readable(self):
        code_line = "result = '" + ("x" * 400) + "'"
        lesson = self.make_lesson(
            [{"type": "code", "text": code_line, "language": "python"}]
        )
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "long-code.pdf")
        )

        self.assertIn("result =", text)
        self.assertIn("x" * 100, text.replace("\n", "").replace(" ", ""))

    def test_long_code_block_spans_pages_without_losing_lines(self):
        code = "\n".join(
            f"line_{index:03d} = {index}"
            for index in range(500)
        )
        lesson = self.make_lesson(
            [{"type": "code", "text": code, "language": "python"}]
        )
        reader, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "long-code-block.pdf")
        )

        self.assertIn("line_000", text)
        self.assertIn("line_499", text)
        if reader is not None:
            self.assertGreater(len(reader.pages), 1)

    def test_embeds_valid_local_image_and_renders_alt_text_and_caption(self):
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
        output = export_lesson_to_pdf(lesson, self.root / "image.pdf")
        _, text = self.read_pdf(output)

        self.assertIn("Light ray diagram", text)
        self.assertIn("Refraction at an interface", text)

    def test_missing_and_unreadable_images_use_placeholders(self):
        unreadable_path = self.course_directory / "assets" / "broken.png"
        unreadable_path.parent.mkdir(parents=True)
        unreadable_path.write_bytes(b"not an image")
        lesson = self.make_lesson(
            [
                {
                    "type": "image",
                    "text": "Missing",
                    "alt_text": "Missing diagram",
                    "caption": "Missing caption",
                    "local_path": "assets/missing.png",
                },
                {
                    "type": "image",
                    "text": "Broken",
                    "alt_text": "Unreadable diagram",
                    "local_path": "assets/broken.png",
                },
                {"type": "paragraph", "text": "After both images."},
            ]
        )
        _, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "missing.pdf")
        )

        self.assertIn("Image unavailable: Missing diagram", text)
        self.assertIn("Image unavailable: Unreadable diagram", text)
        self.assertIn("Missing caption", text)
        self.assertIn("After both images.", text)

    def test_long_document_spans_multiple_pages(self):
        lesson = self.make_lesson(
            [
                {
                    "type": "paragraph",
                    "text": f"Paragraph {index:03d}: " + ("study material " * 22),
                }
                for index in range(90)
            ]
        )
        reader, text = self.read_pdf(
            export_lesson_to_pdf(lesson, self.root / "long-document.pdf")
        )

        self.assertIn("Paragraph 000", text)
        self.assertIn("Paragraph 089", text)
        if reader is not None:
            self.assertGreater(len(reader.pages), 1)
            self.assertIn("Page 2", reader.pages[1].extract_text())

    def test_course_export_preserves_lesson_order(self):
        first = self.make_lesson(
            [{"type": "paragraph", "text": "First lesson content."}],
            title="First Lesson",
            filename="01-first.json",
        )
        second = self.make_lesson(
            [{"type": "paragraph", "text": "Second lesson content."}],
            title="Second Lesson",
            filename="02-second.json",
        )
        course = CourseDocument(
            title="Physics",
            course_directory=self.course_directory,
            lessons=(first, second),
        )
        output = export_course_to_pdf(course, self.root / "course.pdf")
        _, text = self.read_pdf(output)

        self.assertIn("Physics", text)
        self.assertIn("First Lesson", text)
        self.assertIn("Second Lesson", text)
        self.assertLess(text.index("First Lesson"), text.index("Second Lesson"))

    def test_rejects_non_pdf_output_extension(self):
        lesson = self.make_lesson(
            [{"type": "paragraph", "text": "Text."}]
        )

        with self.assertRaisesRegex(ValueError, r"\.pdf"):
            export_lesson_to_pdf(lesson, self.root / "notes.docx")


if __name__ == "__main__":
    unittest.main()
