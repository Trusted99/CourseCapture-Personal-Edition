import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.extractor import additional_materials
from app.extractor.reading_pilot import ReadingPilotError
from app.organizer import course_manager


COURSE_URL = "https://www.coursera.org/learn/course-example"


class AdditionalMaterialsTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.course_directory = Path(self.temporary_directory.name) / "course"
        self.lessons_directory = self.course_directory / "lessons"
        self.lessons_directory.mkdir(parents=True)
        self.manifest_path = self.course_directory / "manifest.json"
        self.manifest = {
            "course_title": "Course Example",
            "course_url": COURSE_URL,
            "modules": [
                {
                    "module_title": "Module 1",
                    "module_order": 1,
                    "items": [
                        self.item("Assignment One", "assignment", 1),
                        self.item("Quiz One", "quiz", 2),
                        self.item("Discussion", "other", 3),
                        self.item("Unknown Item", "unknown", 4, "needs_review"),
                        self.item("Reading One", "reading", 5, "pending"),
                    ],
                },
                {
                    "module_title": "Module 2",
                    "module_order": 2,
                    "items": [
                        self.item("Assignment Two", "assignment", 1),
                        self.item("Practice One", "practice_exercise", 2),
                    ],
                },
            ],
        }
        self.write_manifest()

    def tearDown(self):
        self.temporary_directory.cleanup()

    @staticmethod
    def item(title, item_type, order, status="not_extracted"):
        slug = title.lower().replace(" ", "-")
        return {
            "title": title,
            "type": item_type,
            "url": f"{COURSE_URL}/item/{slug}",
            "status": status,
            "item_order": order,
        }

    def write_manifest(self):
        self.manifest_path.write_text(
            json.dumps(self.manifest),
            encoding="utf-8",
        )

    def read_manifest(self):
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    @staticmethod
    def mark_and_summarize(
        _page,
        manifest_path,
        _manifest,
        module,
        item,
        _context,
    ):
        course_manager.mark_course_manifest_item_extracted(
            manifest_path,
            item["url"],
            item["type"],
        )
        return {
            "module_title": module["module_title"],
            "lesson_title": item["title"],
            "lesson_type": item["type"],
            "saved_path": f"{item['title']}.json",
            "save_status": "saved",
        }

    def test_type_counts_and_pending_filter_only_selected_supported_types(self):
        counts = additional_materials.additional_type_counts(self.manifest)
        self.assertEqual(counts["assignment"], 2)
        self.assertEqual(counts["quiz"], 1)
        self.assertEqual(counts["practice_exercise"], 1)
        self.assertEqual(counts["other"], 1)
        self.assertEqual(counts["unknown"], 1)

        pending = additional_materials.pending_additional_items(
            self.manifest,
            {"assignment", "quiz"},
        )
        self.assertEqual(
            [item["title"] for _, item in pending],
            ["Assignment One", "Quiz One", "Assignment Two"],
        )

    def test_sequential_extraction_updates_statuses_and_resume_skips_completed(self):
        events = []
        with patch.object(
            additional_materials,
            "_extract_selected_item",
            side_effect=self.mark_and_summarize,
        ) as extract:
            first_run = additional_materials.extract_additional_materials(
                None,
                self.manifest_path,
                None,
                {"assignment", "quiz"},
                progress_callback=events.append,
            )

        self.assertEqual(
            [call.args[4]["title"] for call in extract.call_args_list],
            ["Assignment One", "Quiz One", "Assignment Two"],
        )
        self.assertEqual(len(first_run["successful_extractions"]), 3)
        self.assertEqual(first_run["pending"], [])
        self.assertEqual(
            [event["event"] for event in events if event["event"] == "processing"],
            ["processing", "processing", "processing"],
        )
        current = self.read_manifest()
        self.assertEqual(
            [
                item["status"]
                for module in current["modules"]
                for item in module["items"]
                if item["type"] in {"assignment", "quiz"}
            ],
            ["extracted", "extracted", "extracted"],
        )

        with patch.object(
            additional_materials,
            "_extract_selected_item",
        ) as extract_again:
            resumed = additional_materials.extract_additional_materials(
                None,
                self.manifest_path,
                None,
                {"assignment", "quiz"},
            )

        extract_again.assert_not_called()
        self.assertEqual(len(resumed["already_extracted"]), 3)
        self.assertEqual(resumed["pending"], [])

    def test_individual_failure_does_not_stop_queue_and_is_retryable(self):
        calls = []

        def fail_first_then_save(
            _page,
            manifest_path,
            manifest,
            module,
            item,
            browser_context,
        ):
            calls.append(item["title"])
            if item["title"] == "Assignment One" and calls.count(item["title"]) == 1:
                raise RuntimeError("temporary page error")
            return self.mark_and_summarize(
                None,
                manifest_path,
                manifest,
                module,
                item,
                browser_context,
            )

        with patch.object(
            additional_materials,
            "_extract_selected_item",
            side_effect=fail_first_then_save,
        ):
            first_run = additional_materials.extract_additional_materials(
                None,
                self.manifest_path,
                None,
                {"assignment", "quiz"},
            )

        self.assertEqual(calls, ["Assignment One", "Quiz One", "Assignment Two"])
        self.assertEqual(len(first_run["failures"]), 1)
        self.assertEqual(first_run["pending"][0]["lesson_title"], "Assignment One")
        self.assertEqual(
            self.read_manifest()["modules"][0]["items"][0]["status"],
            "not_extracted",
        )

        with patch.object(
            additional_materials,
            "_extract_selected_item",
            side_effect=self.mark_and_summarize,
        ) as retry:
            resumed = additional_materials.extract_additional_materials(
                None,
                self.manifest_path,
                None,
                {"assignment", "quiz"},
            )

        self.assertEqual(retry.call_count, 1)
        self.assertEqual(retry.call_args.args[4]["title"], "Assignment One")
        self.assertEqual(len(resumed["successful_extractions"]), 1)
        self.assertEqual(resumed["pending"], [])

    def test_authentication_expiry_pauses_remaining_items(self):
        with patch.object(
            additional_materials,
            "_extract_selected_item",
            side_effect=additional_materials.AuthenticationExpiredError(
                "Sign in again"
            ),
        ) as extract:
            report = additional_materials.extract_additional_materials(
                None,
                self.manifest_path,
                None,
                {"assignment", "quiz"},
            )

        self.assertEqual(extract.call_count, 1)
        self.assertTrue(report["paused_for_authentication"])
        self.assertEqual(report["authentication_message"], "Sign in again")
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(len(report["pending"]), 3)

    def test_unsupported_types_are_rejected_by_extractor(self):
        with self.assertRaisesRegex(
            additional_materials.AdditionalMaterialError,
            "Unsupported",
        ):
            additional_materials.pending_additional_items(
                self.manifest,
                {"unknown"},
            )

    def test_lesson_is_verified_and_saved_before_manifest_status_changes(self):
        item = self.manifest["modules"][0]["items"][0]
        module = self.manifest["modules"][0]
        lesson = {
            "title": item["title"],
            "url": item["url"],
            "blocks": [
                {"type": "paragraph", "text": "Assignment instructions"}
            ],
        }

        class FakePage:
            url = item["url"]

            def goto(self, _url, **_kwargs):
                return SimpleNamespace(status=200)

            def wait_for_timeout(self, _milliseconds):
                return None

        page = FakePage()
        saved_path = self.lessons_directory / "assignment-one.json"

        def save_lesson(_course_title, saved_lesson, image_fetcher=None):
            saved_path.write_text(
                json.dumps(saved_lesson),
                encoding="utf-8",
            )
            return {"status": "saved", "path": str(saved_path)}

        with (
            patch.object(
                additional_materials,
                "find_saved_lesson_by_url",
                return_value=None,
            ),
            patch.object(
                additional_materials,
                "_lesson_heading_locator",
                return_value=MagicMock(),
            ),
            patch.object(
                additional_materials,
                "_is_authentication_expired",
                return_value=False,
            ),
            patch.object(
                additional_materials,
                "extract_lesson",
                return_value=lesson,
            ),
            patch.object(
                additional_materials,
                "save_lesson",
                side_effect=save_lesson,
            ) as save,
        ):
            result = additional_materials._extract_selected_item(
                page,
                self.manifest_path,
                self.manifest,
                module,
                item,
                None,
            )

        self.assertTrue(saved_path.is_file())
        save.assert_called_once()
        self.assertEqual(result["save_status"], "saved")
        self.assertEqual(
            self.read_manifest()["modules"][0]["items"][0]["status"],
            "extracted",
        )

    def test_invalid_saved_content_leaves_manifest_item_unextracted(self):
        item = self.manifest["modules"][0]["items"][0]
        module = self.manifest["modules"][0]
        invalid_lesson = {
            "title": "Different title",
            "url": item["url"],
            "blocks": [
                {"type": "paragraph", "text": "Not the selected item"}
            ],
        }

        class FakePage:
            url = item["url"]

            def goto(self, _url, **_kwargs):
                return SimpleNamespace(status=200)

            def wait_for_timeout(self, _milliseconds):
                return None

        saved_path = self.lessons_directory / "wrong-title.json"

        def save_lesson(_course_title, saved_lesson, image_fetcher=None):
            saved_path.write_text(
                json.dumps(saved_lesson),
                encoding="utf-8",
            )
            return {"status": "saved", "path": str(saved_path)}

        with (
            patch.object(
                additional_materials,
                "find_saved_lesson_by_url",
                return_value=None,
            ),
            patch.object(
                additional_materials,
                "_lesson_heading_locator",
                return_value=MagicMock(),
            ),
            patch.object(
                additional_materials,
                "_is_authentication_expired",
                return_value=False,
            ),
            patch.object(
                additional_materials,
                "extract_lesson",
                return_value=invalid_lesson,
            ),
            patch.object(
                additional_materials,
                "save_lesson",
                side_effect=save_lesson,
            ),
        ):
            with self.assertRaisesRegex(
                ReadingPilotError,
                "title does not match",
            ):
                additional_materials._extract_selected_item(
                    FakePage(),
                    self.manifest_path,
                    self.manifest,
                    module,
                    item,
                    None,
                )

        self.assertEqual(
            self.read_manifest()["modules"][0]["items"][0]["status"],
            "not_extracted",
        )

    def test_existing_valid_saved_lesson_is_reused_without_overwriting(self):
        item = self.manifest["modules"][0]["items"][0]
        module = self.manifest["modules"][0]
        saved_path = self.lessons_directory / "existing-assignment.json"
        saved_lesson = {
            "title": item["title"],
            "url": item["url"],
            "blocks": [
                {"type": "paragraph", "text": "Existing instructions"}
            ],
        }
        saved_path.write_text(
            json.dumps(saved_lesson),
            encoding="utf-8",
        )
        before = saved_path.read_bytes()
        with (
            patch.object(
                additional_materials,
                "find_saved_lesson_by_url",
                return_value={
                    "path": str(saved_path),
                    "lesson": saved_lesson,
                },
            ),
            patch.object(additional_materials, "extract_lesson") as extract,
            patch.object(additional_materials, "save_lesson") as save,
        ):
            result = additional_materials._extract_selected_item(
                None,
                self.manifest_path,
                self.manifest,
                module,
                item,
                None,
            )

        extract.assert_not_called()
        save.assert_not_called()
        self.assertEqual(result["save_status"], "already_saved")
        self.assertEqual(saved_path.read_bytes(), before)
        self.assertEqual(
            self.read_manifest()["modules"][0]["items"][0]["status"],
            "extracted",
        )


if __name__ == "__main__":
    unittest.main()
