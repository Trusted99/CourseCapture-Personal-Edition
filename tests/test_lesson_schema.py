import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.extractor.lesson_schema import build_lesson
from app.organizer.course_manager import save_lesson


class LessonSchemaTests(unittest.TestCase):
    def test_build_lesson_normalizes_types_and_preserves_structured_data(self):
        lesson = build_lesson(
            title="Course",
            url="https://example.com/lesson",
            source_type="edge_browser",
            blocks=[
                {"type": "h2", "text": "Section", "data": None},
                {"type": "pre", "text": "  print('hi')\n", "data": None},
                {
                    "type": "table",
                    "text": "Name | Score",
                    "data": [["Name", "Score"]],
                },
            ],
        )

        self.assertEqual(
            [block["type"] for block in lesson["blocks"]],
            ["heading", "code", "table"],
        )
        self.assertEqual(lesson["blocks"][0]["level"], 2)
        self.assertEqual(lesson["blocks"][1]["text"], "  print('hi')\n")
        self.assertEqual(lesson["blocks"][2]["data"], [["Name", "Score"]])
        self.assertEqual(lesson["source_type"], "edge_browser")
        self.assertTrue(
            {
                "title",
                "url",
                "extracted_at",
                "content_hash",
                "word_count",
                "blocks",
            }.issubset(lesson)
        )

    def test_metadata_is_complete_iso8601_and_excluded_from_hash(self):
        blocks = [{"type": "h2", "text": "Stable content", "data": None}]
        timestamps = [
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 2, tzinfo=timezone.utc),
        ]
        with patch("app.extractor.lesson_schema.datetime") as clock:
            clock.now.side_effect = timestamps
            direct = build_lesson(
                "Direct title",
                "https://example.com/direct",
                blocks,
                "direct_url",
            )
            edge = build_lesson(
                "Edge title",
                "https://example.com/edge",
                blocks,
                "edge_browser",
            )

        required_fields = {
            "title",
            "url",
            "extracted_at",
            "source_type",
            "content_hash",
            "word_count",
            "blocks",
        }
        self.assertEqual(set(direct), required_fields)
        self.assertEqual(set(edge), required_fields)
        self.assertNotEqual(direct["extracted_at"], edge["extracted_at"])
        self.assertIsNotNone(datetime.fromisoformat(direct["extracted_at"]).tzinfo)
        self.assertEqual(direct["source_type"], "direct_url")
        self.assertEqual(edge["source_type"], "edge_browser")
        self.assertEqual(direct["content_hash"], edge["content_hash"])

    def test_hash_distinguishes_block_types_and_text_changes(self):
        heading = build_lesson(
            "Course",
            "https://example.com/lesson",
            [{"type": "h2", "text": "Same words", "data": None}],
            "direct_url",
        )
        paragraph = build_lesson(
            "Course",
            "https://example.com/lesson",
            [{"type": "p", "text": "Same words", "data": None}],
            "direct_url",
        )
        changed_paragraph = build_lesson(
            "Course",
            "https://example.com/lesson",
            [{"type": "p", "text": "Different words", "data": None}],
            "direct_url",
        )

        self.assertNotEqual(heading["content_hash"], paragraph["content_hash"])
        self.assertNotEqual(
            paragraph["content_hash"],
            changed_paragraph["content_hash"],
        )

    def test_link_destinations_are_preserved_and_included_in_content_identity(self):
        first = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    "type": "p",
                    "text": "Read the guide.",
                    "data": {
                        "links": [
                            {
                                "text": "guide",
                                "url": "https://example.com/guide",
                            }
                        ]
                    },
                }
            ],
            "edge_browser",
        )
        changed_link = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    "type": "p",
                    "text": "Read the guide.",
                    "data": {
                        "links": [
                            {
                                "text": "guide",
                                "url": "https://example.com/updated-guide",
                            }
                        ]
                    },
                }
            ],
            "edge_browser",
        )
        both_links = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    "type": "p",
                    "text": "Read the guide.",
                    "data": {
                        "links": [
                            {
                                "text": "guide",
                                "url": "https://example.com/guide",
                            }
                        ]
                    },
                },
                {
                    "type": "p",
                    "text": "Read the guide.",
                    "data": {
                        "links": [
                            {
                                "text": "guide",
                                "url": "https://example.com/updated-guide",
                            }
                        ]
                    },
                },
            ],
            "edge_browser",
        )

        self.assertEqual(
            first["blocks"][0]["data"]["links"][0]["url"],
            "https://example.com/guide",
        )
        self.assertNotEqual(
            first["content_hash"],
            changed_link["content_hash"],
        )
        self.assertEqual(len(both_links["blocks"]), 2)

    def test_image_block_has_future_asset_fields(self):
        lesson = build_lesson(
            title="Course",
            url="https://example.com/lesson",
            source_type="direct_url",
            blocks=[
                {
                    "type": "image",
                    "text": "",
                    "alt": "Diagram",
                    "caption": "Course overview",
                    "local_path": "images/overview.png",
                }
            ],
        )

        self.assertEqual(
            lesson["blocks"][0],
            {
                "type": "image",
                "text": "Course overview",
                "data": None,
                "source_url": None,
                "alt_text": "Diagram",
                "alt": "Diagram",
                "caption": "Course overview",
                "local_path": "images/overview.png",
                "dimensions": None,
            },
        )
        self.assertEqual(lesson["source_type"], "direct_url")

    def test_exact_duplicates_and_empty_blocks_are_removed(self):
        lesson = build_lesson(
            title="Course",
            url="https://example.com/lesson",
            source_type="direct_url",
            blocks=[
                {"type": "h2", "text": "  Section\n heading ", "data": None},
                {"type": "h2", "text": "Section heading", "data": None},
                {"type": "h3", "text": "Section heading", "data": None},
                {"type": "p", "text": "  A   paragraph. ", "data": None},
                {"type": "paragraph", "text": "A paragraph.", "data": None},
                {"type": "p", "text": " \t\n ", "data": None},
                {"type": "pre", "text": " \r\n ", "data": None},
            ],
        )

        self.assertEqual(
            [(block["type"], block.get("level")) for block in lesson["blocks"]],
            [("heading", 2), ("heading", 3), ("paragraph", None)],
        )
        self.assertEqual(lesson["blocks"][-1]["text"], "A paragraph.")

    def test_repeated_phrases_are_preserved_but_duplicate_paragraphs_are_removed(self):
        repeated_phrase = "An important phrase. An important phrase."
        lesson = build_lesson(
            title="Course",
            url="https://example.com/lesson",
            source_type="direct_url",
            blocks=[
                {"type": "p", "text": repeated_phrase, "data": None},
                {"type": "p", "text": repeated_phrase, "data": None},
                {
                    "type": "p",
                    "text": "An important phrase. An important phrase remains.",
                    "data": None,
                },
            ],
        )

        self.assertEqual(len(lesson["blocks"]), 2)
        self.assertEqual(lesson["blocks"][0]["text"], repeated_phrase)
        self.assertEqual(
            lesson["blocks"][1]["text"],
            "An important phrase. An important phrase remains.",
        )

    def test_cleaned_content_drives_word_count_and_deterministic_hash(self):
        blocks = [
            {"type": "p", "text": "  alpha   beta ", "data": None},
            {"type": "p", "text": "alpha beta", "data": None},
            {"type": "p", "text": " \n ", "data": None},
            {"type": "pre", "text": "    x = 1\r\n    print(x)", "data": None},
            {
                "type": "table",
                "text": "ignored input text",
                "data": [[" A ", " B  C "]],
            },
        ]
        first = build_lesson(
            "Course",
            "https://example.com/lesson",
            blocks,
            "direct_url",
        )
        second = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {"type": "paragraph", "text": "alpha beta", "data": None},
                {"type": "code", "text": "    x = 1\n    print(x)", "data": None},
                {
                    "type": "table",
                    "text": "A | B C",
                    "data": [["A", "B C"]],
                },
            ],
            "edge_browser",
        )

        expected_word_count = sum(
            sum(len(cell.split()) for row in block["data"] for cell in row)
            if block["type"] == "table"
            else len(block["text"].split())
            for block in first["blocks"]
        )
        self.assertEqual(first["word_count"], expected_word_count)
        self.assertEqual(first["content_hash"], second["content_hash"])
        self.assertEqual(first["blocks"], second["blocks"])
        self.assertEqual(
            first["blocks"][1]["text"],
            "    x = 1\n    print(x)",
        )
        self.assertEqual(first["blocks"][2]["data"], [["A", "B C"]])
        self.assertEqual(
            first["content_hash"],
            build_lesson(
                "Course",
                "https://example.com/lesson",
                blocks,
                "direct_url",
            )["content_hash"],
        )

    def test_table_headers_caption_empty_cells_and_structured_hash(self):
        table = {
            "type": "table",
            "text": "ignored",
            "data": [
                ["Name", "Score", ""],
                ["Ada", "", "passed"],
            ],
            "header_cells": [
                [True, True, True],
                [False, False, False],
            ],
            "caption": "Assessment results summary",
        }
        lesson = build_lesson(
            "Course",
            "https://example.com/lesson",
            [table],
            "direct_url",
        )
        changed_header = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    **table,
                    "header_cells": [
                        [True, False, True],
                        [False, False, False],
                    ],
                }
            ],
            "direct_url",
        )
        changed_caption = build_lesson(
            "Course",
            "https://example.com/lesson",
            [{**table, "caption": "Final results"}],
            "direct_url",
        )
        changed_cells = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    **table,
                    "data": [
                        ["Name", "Score", ""],
                        ["Ada", "100", "passed"],
                    ],
                }
            ],
            "direct_url",
        )

        self.assertEqual(
            lesson["blocks"][0]["data"],
            [["Name", "Score", ""], ["Ada", "", "passed"]],
        )
        self.assertEqual(lesson["blocks"][0]["header_cells"], table["header_cells"])
        self.assertEqual(
            lesson["blocks"][0]["caption"],
            "Assessment results summary",
        )
        self.assertEqual(lesson["word_count"], 7)
        self.assertNotEqual(
            lesson["content_hash"],
            changed_header["content_hash"],
        )
        self.assertNotEqual(
            lesson["content_hash"],
            changed_caption["content_hash"],
        )
        self.assertNotEqual(
            lesson["content_hash"],
            changed_cells["content_hash"],
        )

    def test_code_language_and_exact_whitespace_are_preserved(self):
        code = "  # comment\n\n\tprint({\"answer\": 42})\n"
        lesson = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    "type": "pre",
                    "text": code,
                    "language": "  Python ",
                }
            ],
            "direct_url",
        )

        self.assertEqual(lesson["blocks"][0]["type"], "code")
        self.assertEqual(lesson["blocks"][0]["text"], code)
        self.assertEqual(lesson["blocks"][0]["language"], "python")
        self.assertEqual(lesson["word_count"], 4)
        changed_code = build_lesson(
            "Course",
            "https://example.com/lesson",
            [
                {
                    "type": "code",
                    "text": code.replace("42", "43"),
                    "language": "python",
                }
            ],
            "direct_url",
        )
        self.assertNotEqual(
            lesson["content_hash"],
            changed_code["content_hash"],
        )

    def test_image_metadata_affects_hash_but_local_path_does_not(self):
        base_block = {
            "type": "image",
            "text": "Course overview",
            "source_url": "https://cdn.example.test/overview.png",
            "alt_text": "Course overview",
            "caption": "Overview diagram",
        }
        first = build_lesson(
            "Lesson",
            "https://example.test/lesson",
            [base_block],
            "direct_url",
        )
        with_local_path = build_lesson(
            "Lesson",
            "https://example.test/lesson",
            [
                {
                    **base_block,
                    "local_path": "assets/lesson/overview.png",
                }
            ],
            "edge_browser",
        )
        different_image = build_lesson(
            "Lesson",
            "https://example.test/lesson",
            [
                {
                    **base_block,
                    "source_url": "https://cdn.example.test/another.png",
                }
            ],
            "direct_url",
        )

        self.assertEqual(first["content_hash"], with_local_path["content_hash"])
        self.assertNotEqual(first["content_hash"], different_image["content_hash"])

    def test_legacy_saved_json_remains_a_duplicate_after_normalization(self):
        legacy_blocks = [
            {
                "type": "h1",
                "text": "  Legacy lesson\n title ",
                "data": None,
            },
            {
                "type": "p",
                "text": "  Saved   paragraph. ",
                "data": None,
            },
        ]
        legacy_text = "\n".join(
            block["text"] for block in legacy_blocks
        )
        legacy_hash = hashlib.sha256(
            legacy_text.encode("utf-8")
        ).hexdigest()
        incoming = build_lesson(
            title="Legacy lesson title",
            url="https://example.com/lesson",
            source_type="direct_url",
            blocks=[
                {"type": "h1", "text": "Legacy lesson title", "data": None},
                {"type": "p", "text": "Saved paragraph.", "data": None},
            ],
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            legacy_file = lessons_directory / "legacy.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "title": "Legacy lesson title",
                        "content_hash": legacy_hash,
                        "blocks": legacy_blocks,
                    }
                ),
                encoding="utf-8",
            )

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", incoming)

        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["path"], str(legacy_file))

    def test_legacy_json_without_new_metadata_is_read_as_a_duplicate(self):
        legacy_blocks = [
            {"type": "h2", "text": "Stored section", "data": None},
            {"type": "p", "text": "Stored paragraph.", "data": None},
        ]
        incoming = build_lesson(
            "Lesson",
            "https://example.com/lesson",
            legacy_blocks,
            "edge_browser",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            legacy_file = lessons_directory / "minimal-legacy.json"
            legacy_file.write_text(
                json.dumps({"blocks": legacy_blocks}),
                encoding="utf-8",
            )

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", incoming)

        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["path"], str(legacy_file))

    def test_duplicate_detection_is_consistent_across_source_types(self):
        blocks = [
            {"type": "h2", "text": "Same lesson", "data": None},
            {"type": "p", "text": "Same content.", "data": None},
        ]
        direct = build_lesson(
            "Lesson",
            "https://example.com/lesson",
            blocks,
            "direct_url",
        )
        edge = build_lesson(
            "Lesson",
            "https://example.com/lesson",
            blocks,
            "edge_browser",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                first = save_lesson("Course", direct)
                duplicate = save_lesson("Course", edge)

            saved_files = list(
                (course_directory / "lessons").glob("*.json")
            )

        self.assertEqual(first["change_status"], "new")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(duplicate["change_status"], "duplicate")
        self.assertEqual(len(saved_files), 1)

    def test_changed_same_url_content_is_saved_as_a_new_version(self):
        original = build_lesson(
            "Lesson",
            "https://Example.com/lesson#overview",
            [{"type": "p", "text": "Original content.", "data": None}],
            "direct_url",
        )
        updated = build_lesson(
            "Lesson",
            "https://example.com/lesson#updated",
            [{"type": "p", "text": "Revised content.", "data": None}],
            "edge_browser",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                first = save_lesson("Course", original)
                original_json = Path(first["path"]).read_text(
                    encoding="utf-8"
                )
                second = save_lesson("Course", updated)
                original_unchanged = (
                    Path(first["path"]).read_text(encoding="utf-8")
                    == original_json
                )

            saved_files = list(
                (course_directory / "lessons").glob("*.json")
            )

        self.assertEqual(first["change_status"], "new")
        self.assertEqual(second["status"], "saved")
        self.assertEqual(second["change_status"], "updated")
        self.assertEqual(second["previous_path"], first["path"])
        self.assertNotEqual(second["path"], first["path"])
        self.assertTrue(original_unchanged)
        self.assertEqual(len(saved_files), 2)

    def test_existing_filename_collision_is_not_overwritten(self):
        lesson = build_lesson(
            "Lesson",
            "https://example.com/lesson",
            [{"type": "p", "text": "Stable content.", "data": None}],
            "direct_url",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            collision_path = lessons_directory / (
                f"lesson_{lesson['content_hash'][:10]}.json"
            )
            collision_path.write_text("preserve this file", encoding="utf-8")

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", lesson)

            collision_preserved = collision_path.read_text(
                encoding="utf-8"
            )

        self.assertEqual(result["status"], "saved")
        self.assertNotEqual(result["path"], str(collision_path))
        self.assertEqual(collision_preserved, "preserve this file")

    def test_legacy_image_json_remains_a_duplicate_after_hash_upgrade(self):
        lesson_blocks = [
            {
                "type": "image",
                "text": "Course overview",
                "data": None,
                "alt": "Course overview",
                "caption": "Overview diagram",
                "local_path": None,
            },
            {"type": "p", "text": "Lesson text.", "data": None},
        ]
        legacy_text = "\n".join(
            block["text"] for block in lesson_blocks
        )
        legacy_hash = hashlib.sha256(
            legacy_text.encode("utf-8")
        ).hexdigest()
        incoming = build_lesson(
            "Lesson",
            "https://example.com/lesson",
            [
                {
                    "type": "image",
                    "text": "Course overview",
                    "source_url": "https://cdn.example.com/overview.png",
                    "alt_text": "Course overview",
                    "caption": "Overview diagram",
                },
                {"type": "p", "text": "Lesson text.", "data": None},
            ],
            "direct_url",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            legacy_file = lessons_directory / "legacy-image.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "title": "Lesson",
                        "content_hash": legacy_hash,
                        "blocks": lesson_blocks,
                    }
                ),
                encoding="utf-8",
            )

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", incoming)

        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["path"], str(legacy_file))

    def test_legacy_table_json_remains_a_duplicate_with_new_metadata(self):
        legacy_blocks = [
            {
                "type": "table",
                "text": "Name | Score\nAda | 100",
                "data": [["Name", "Score"], ["Ada", "100"]],
            },
            {"type": "p", "text": "Results overview.", "data": None},
        ]
        legacy_text = "\n".join(
            block["text"] for block in legacy_blocks
        )
        legacy_hash = hashlib.sha256(
            legacy_text.encode("utf-8")
        ).hexdigest()
        incoming = build_lesson(
            "Results",
            "https://example.com/results",
            [
                {
                    **legacy_blocks[0],
                    "header_cells": [
                        [True, True],
                        [False, False],
                    ],
                    "caption": "Assessment results",
                },
                legacy_blocks[1],
            ],
            "direct_url",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            legacy_file = lessons_directory / "legacy-table.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "title": "Results",
                        "content_hash": legacy_hash,
                        "blocks": legacy_blocks,
                    }
                ),
                encoding="utf-8",
            )

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", incoming)

        self.assertEqual(result["status"], "duplicate")
        self.assertEqual(result["path"], str(legacy_file))

    def test_legacy_hash_does_not_merge_tables_with_different_cell_shapes(self):
        legacy_blocks = [
            {
                "type": "table",
                "text": "A | B",
                "data": [["A | B"]],
            }
        ]
        legacy_hash = hashlib.sha256(
            legacy_blocks[0]["text"].encode("utf-8")
        ).hexdigest()
        incoming = build_lesson(
            "Table",
            "https://example.com/table",
            [
                {
                    "type": "table",
                    "text": "A | B",
                    "data": [["A", "B"]],
                    "header_cells": [[True, True]],
                }
            ],
            "direct_url",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            lessons_directory = course_directory / "lessons"
            lessons_directory.mkdir()
            legacy_file = lessons_directory / "legacy-table.json"
            legacy_file.write_text(
                json.dumps(
                    {
                        "title": "Table",
                        "content_hash": legacy_hash,
                        "blocks": legacy_blocks,
                    }
                ),
                encoding="utf-8",
            )

            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson("Course", incoming)

        self.assertEqual(result["status"], "saved")


if __name__ == "__main__":
    unittest.main()
