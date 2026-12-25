import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from app.extractor import reading_pilot
from app.extractor.lesson_schema import build_lesson
from app.organizer import course_manager


LESSON_URL = (
    "https://www.coursera.org/learn/course-example/"
    "supplement/reading-id/readme"
)


class FakeHeading:
    def __init__(self, title):
        self.title = title

    def wait_for(self, state, timeout):
        if state != "visible" or timeout <= 0:
            raise AssertionError("Unexpected heading wait options")

    def count(self):
        return 1

    def all_inner_texts(self):
        return [self.title]


class FakeLocator:
    def count(self):
        return 0

    def get_by_role(self, role, name, exact):
        if role != "heading" or not exact:
            raise AssertionError("Expected an exact lesson heading lookup")
        return FakeHeading(name)


class FakePage:
    def __init__(self, redirected_url=None):
        self.url = "about:blank"
        self.redirected_url = redirected_url
        self.navigation_options = None
        self.waits = []

    def goto(self, url, **kwargs):
        self.navigation_options = kwargs
        self.url = self.redirected_url or url
        return None

    def get_by_role(self, role, name, exact, level=None):
        if role != "heading" or not exact:
            raise AssertionError("Expected an exact lesson heading lookup")
        return FakeHeading(name)

    def locator(self, selector):
        return FakeLocator()

    def wait_for_timeout(self, milliseconds):
        self.waits.append(milliseconds)


class ReadingPilotTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.project_path_patch = patch.object(
            course_manager,
            "get_project_path",
            side_effect=lambda *parts: self.root.joinpath(*parts),
        )
        self.project_path_patch.start()
        self.addCleanup(self.project_path_patch.stop)
        self.addCleanup(self.temporary_directory.cleanup)
        self.manifest = {
            "course_title": "Course Example",
            "course_id": "course-example",
            "course_url": "https://www.coursera.org/learn/course-example",
            "modules": [
                {
                    "module_title": "Module 1",
                    "module_order": 1,
                    "items": [
                        {
                            "title": "Video before reading",
                            "type": "video",
                            "url": "https://www.coursera.org/learn/course-example/lecture/video",
                            "status": "skipped",
                            "item_order": 1,
                        },
                        {
                            "title": "Completed Reading",
                            "type": "reading",
                            "url": "https://www.coursera.org/learn/course-example/readings/done",
                            "status": "extracted",
                            "item_order": 2,
                        },
                        {
                            "title": "First Reading",
                            "type": "reading",
                            "url": LESSON_URL,
                            "status": "pending",
                            "item_order": 3,
                        },
                        {
                            "title": "Later Reading",
                            "type": "reading",
                            "url": "https://www.coursera.org/learn/course-example/readings/later",
                            "status": "pending",
                            "item_order": 4,
                        },
                    ],
                },
                {
                    "module_title": "Module 2",
                    "module_order": 2,
                    "items": [
                        {
                            "title": "Assignment",
                            "type": "assignment",
                            "url": "https://www.coursera.org/learn/course-example/assignment/one",
                            "status": "not_extracted",
                            "item_order": 1,
                        }
                    ],
                },
            ],
        }
        self.manifest_path = course_manager.save_course_manifest(self.manifest)

    def _saved_manifest(self):
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def _lesson(self):
        return build_lesson(
            "First Reading",
            LESSON_URL,
            [
                {"type": "h1", "text": "First Reading"},
                {"type": "p", "text": "Actual educational content."},
            ],
            "edge_browser",
        )

    def test_duplicate_page_and_content_headings_prefer_matching_page_h1(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                for title in (
                    "Default User Accounts",
                    "Services",
                    "Processes",
                    "The Process Table",
                ):
                    with self.subTest(title=title):
                        page.set_content(
                            f"""
                            <main id="main-container">
                              <section class="rc-ReadingItem">
                                <h1>{title}</h1>
                                <div id="cml-viewer">
                                  <h2>{title}</h2>
                                  <p>Lesson content.</p>
                                </div>
                              </section>
                            </main>
                            """
                        )
                        self.assertEqual(
                            page.get_by_role(
                                "heading",
                                name=title,
                                exact=True,
                            ).count(),
                            2,
                        )
                        locator = reading_pilot._lesson_heading_locator(
                            page,
                            title,
                        )
                        self.assertEqual(locator.count(), 1)
                        locator.wait_for(state="visible", timeout=1000)
                        self.assertEqual(
                            locator.evaluate("element => element.tagName"),
                            "H1",
                        )
            finally:
                browser.close()

    def test_multiple_matching_headings_inside_verified_root_are_rejected(self):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content(
                    """
                    <main id="main-container">
                      <section class="rc-ReadingItem">
                        <div id="cml-viewer">
                          <h2>Process States</h2>
                          <h3>Process States</h3>
                        </div>
                      </section>
                    </main>
                    """
                )
                with self.assertRaisesRegex(
                    reading_pilot.ReadingPilotError,
                    "ambiguous within the lesson content",
                ):
                    reading_pilot._lesson_heading_locator(
                        page,
                        "Process States",
                    )
            finally:
                browser.close()

    def test_selects_first_pending_reading_and_ignores_other_item_types(self):
        module, item = reading_pilot.select_first_pending_reading(self.manifest)

        self.assertEqual(module["module_title"], "Module 1")
        self.assertEqual(item["title"], "First Reading")
        self.assertEqual(item["item_order"], 3)

    def test_success_saves_and_verifies_before_updating_only_selected_status(self):
        page = FakePage()
        original_manifest = self._saved_manifest()
        with patch.object(
            reading_pilot,
            "extract_lesson",
            return_value=self._lesson(),
        ) as extract:
            result = reading_pilot.extract_first_pending_reading(
                page,
                self.manifest_path,
                object(),
            )

        self.assertEqual(extract.call_count, 1)
        self.assertEqual(
            page.navigation_options,
            {"wait_until": "domcontentloaded", "timeout": 60000},
        )
        self.assertEqual(page.waits, [250])
        self.assertEqual(result["save_status"], "saved")
        self.assertTrue(Path(result["saved_path"]).is_file())
        saved_lesson = json.loads(
            Path(result["saved_path"]).read_text(encoding="utf-8")
        )
        self.assertEqual(saved_lesson["title"], "First Reading")
        self.assertEqual(saved_lesson["url"], LESSON_URL)
        self.assertEqual(
            saved_lesson["blocks"][1]["text"],
            "Actual educational content.",
        )

        updated_manifest = self._saved_manifest()
        original_items = [
            item
            for module in original_manifest["modules"]
            for item in module["items"]
        ]
        updated_items = [
            item
            for module in updated_manifest["modules"]
            for item in module["items"]
        ]
        for original, updated in zip(original_items, updated_items):
            self.assertEqual(
                updated["status"],
                "extracted" if original["url"] == LESSON_URL else original["status"],
            )
        self.assertEqual(
            [module["module_order"] for module in updated_manifest["modules"]],
            [1, 2],
        )

    def test_extraction_failure_leaves_manifest_and_lesson_directory_unchanged(self):
        before = self.manifest_path.read_bytes()
        page = FakePage()
        with patch.object(
            reading_pilot,
            "extract_lesson",
            side_effect=ValueError("No readable lesson content was found."),
        ):
            with self.assertRaisesRegex(ValueError, "No readable lesson content"):
                reading_pilot.extract_first_pending_reading(
                    page,
                    self.manifest_path,
                    object(),
                )

        self.assertEqual(self.manifest_path.read_bytes(), before)
        lessons_directory = self.manifest_path.parent / "lessons"
        self.assertFalse(
            lessons_directory.exists()
            and any(lessons_directory.glob("*.json"))
        )

    def test_empty_extraction_leaves_manifest_pending(self):
        before = self.manifest_path.read_bytes()
        page = FakePage()
        with patch.object(
            reading_pilot,
            "extract_lesson",
            return_value=build_lesson(
                "First Reading",
                LESSON_URL,
                [],
                "edge_browser",
            ),
        ):
            with self.assertRaisesRegex(ValueError, "no meaningful"):
                reading_pilot.extract_first_pending_reading(
                    page,
                    self.manifest_path,
                    object(),
                )

        self.assertEqual(self.manifest_path.read_bytes(), before)
        lessons_directory = self.manifest_path.parent / "lessons"
        self.assertFalse(
            lessons_directory.exists()
            and any(lessons_directory.glob("*.json"))
        )

    def test_existing_same_url_lesson_is_reused_without_reextraction(self):
        saved = course_manager.save_lesson(
            "Course Example",
            self._lesson(),
        )
        page = FakePage()
        with patch.object(
            reading_pilot,
            "extract_lesson",
            side_effect=AssertionError("Existing lesson was re-extracted"),
        ):
            result = reading_pilot.extract_first_pending_reading(
                page,
                self.manifest_path,
                object(),
            )

        self.assertEqual(result["save_status"], "already_saved")
        self.assertEqual(result["saved_path"], saved["path"])
        self.assertEqual(page.navigation_options, None)
        self.assertEqual(
            self._saved_manifest()["modules"][0]["items"][2]["status"],
            "extracted",
        )
        lessons_directory = self.manifest_path.parent / "lessons"
        self.assertEqual(len(list(lessons_directory.glob("*.json"))), 1)

    def test_redirect_to_another_lesson_does_not_extract_or_update_manifest(self):
        before = self.manifest_path.read_bytes()
        page = FakePage(
            redirected_url="https://www.coursera.org/learn/another-course/lecture/x"
        )
        with patch.object(
            reading_pilot,
            "extract_lesson",
            side_effect=AssertionError("Mismatched page was extracted"),
        ):
            with self.assertRaisesRegex(ValueError, "did not remain"):
                reading_pilot.extract_first_pending_reading(
                    page,
                    self.manifest_path,
                    object(),
                )

        self.assertEqual(self.manifest_path.read_bytes(), before)

    def test_login_redirect_is_reported_as_authentication_expiry(self):
        page = FakePage(
            redirected_url="https://www.coursera.org/login?returnTo=%2Flearn"
        )
        with self.assertRaises(reading_pilot.AuthenticationExpiredError):
            reading_pilot.extract_first_pending_reading(
                page,
                self.manifest_path,
                object(),
            )

        self.assertEqual(
            self._saved_manifest()["modules"][0]["items"][2]["status"],
            "pending",
        )


if __name__ == "__main__":
    unittest.main()
