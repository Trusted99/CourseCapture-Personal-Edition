import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from app.extractor import reading_bulk, reading_pilot
from app.extractor.lesson_schema import build_lesson
from app.organizer import course_manager


READING_URLS = [
    "https://www.coursera.org/learn/course-example/supplement/one/reading-one",
    "https://www.coursera.org/learn/course-example/supplement/two/reading-two",
    "https://www.coursera.org/learn/course-example/supplement/three/reading-three",
]
READING_TITLES = ["Reading One", "Reading Two", "Reading Three"]


class FakeHeading:
    def __init__(self, title):
        self.title = title

    def count(self):
        return 1

    def all_inner_texts(self):
        return [self.title]

    def wait_for(self, state, timeout):
        if state != "visible" or timeout <= 0:
            raise AssertionError("Unexpected heading wait options")


class FakeLocator:
    def count(self):
        return 0


class FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.visited_urls = []

    def goto(self, url, **kwargs):
        self.url = url
        self.visited_urls.append(url)
        return None

    def get_by_role(self, role, name, exact, level=None):
        if role != "heading" or not exact:
            raise AssertionError("Expected an exact lesson heading lookup")
        return FakeHeading(name)

    def locator(self, selector):
        return FakeLocator()

    def wait_for_timeout(self, milliseconds):
        return None


class ReadingBulkTests(unittest.TestCase):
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
                            "title": "Video",
                            "type": "video",
                            "url": "https://www.coursera.org/learn/course-example/lecture/video",
                            "status": "skipped",
                            "item_order": 1,
                        },
                        self._reading_item(0, 2),
                        {
                            "title": "Quiz",
                            "type": "quiz",
                            "url": "https://www.coursera.org/learn/course-example/quiz/one",
                            "status": "not_extracted",
                            "item_order": 3,
                        },
                        self._reading_item(1, 4),
                    ],
                },
                {
                    "module_title": "Module 2",
                    "module_order": 2,
                    "items": [
                        {
                            **self._reading_item(2, 1),
                            "status": "pending",
                        }
                    ],
                },
            ],
        }
        self.manifest_path = course_manager.save_course_manifest(self.manifest)

    @staticmethod
    def _reading_item(index, item_order):
        return {
            "title": READING_TITLES[index],
            "type": "reading",
            "url": READING_URLS[index],
            "status": "pending",
            "item_order": item_order,
        }

    def _read_manifest(self):
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def _mark_extracted(self, page, manifest_path, url, browser_context):
        course_manager.mark_course_manifest_reading_extracted(
            manifest_path,
            url,
        )
        item = next(
            item
            for module in self._read_manifest()["modules"]
            for item in module["items"]
            if item.get("url") == url
        )
        return {
            "save_status": "saved",
            "saved_path": f"{item['title']}.json",
        }

    def test_pending_readings_process_sequentially_and_report_skipped_statuses(self):
        page = FakePage()
        events = []
        with patch.object(
            reading_bulk,
            "extract_pending_reading_by_url",
            side_effect=self._mark_extracted,
        ) as extract:
            report = reading_bulk.extract_pending_readings(
                page,
                self.manifest_path,
                object(),
                progress_callback=events.append,
            )

        self.assertEqual(
            [call.args[2] for call in extract.call_args_list],
            READING_URLS,
        )
        self.assertEqual(
            [item["lesson_title"] for item in report["successful_extractions"]],
            READING_TITLES,
        )
        self.assertEqual(report["pending"], [])
        self.assertEqual(report["failures"], [])
        self.assertEqual(
            report["non_reading_statuses"],
            [
                {"type": "quiz", "status": "not_extracted", "count": 1},
                {"type": "video", "status": "skipped", "count": 1},
            ],
        )
        self.assertEqual(
            [
                event["position"]
                for event in events
                if event["event"] == "processing"
            ],
            [1, 2, 3],
        )

    def test_bulk_workflow_verifies_live_failure_titles_with_duplicate_dom_headings(self):
        titles = [
            "Default User Accounts",
            "Services",
            "Processes",
            "The Process Table",
        ]
        readings = []
        title_by_url = {}
        for index, title in enumerate(titles, start=1):
            url = (
                "https://www.coursera.org/learn/course-example/"
                f"supplement/heading-{index}"
            )
            title_by_url[url] = title
            readings.append(
                {
                    "title": title,
                    "type": "reading",
                    "url": url,
                    "status": "pending",
                    "item_order": index,
                }
            )
        self.manifest_path.write_text(
            json.dumps(
                {
                    "course_title": "Course Example",
                    "course_id": "course-example",
                    "course_url": (
                        "https://www.coursera.org/learn/course-example"
                    ),
                    "modules": [
                        {
                            "module_title": "Module 1",
                            "module_order": 1,
                            "items": readings,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context()

            def serve_duplicate_heading(route):
                title = title_by_url[route.request.url]
                route.fulfill(
                    status=200,
                    content_type="text/html",
                    body=f"""
                    <main id="main-container">
                      <h1>{title}</h1>
                      <section class="rc-ReadingItem">
                        <div id="cml-viewer">
                          <h2>{title}</h2>
                          <p>Lesson page for {title}.</p>
                        </div>
                      </section>
                    </main>
                    """,
                )

            context.route(
                "https://www.coursera.org/**",
                serve_duplicate_heading,
            )
            page = context.new_page()

            def extract_lesson(current_page):
                url = current_page.url
                title = title_by_url[url]
                return build_lesson(
                    title,
                    url,
                    [
                        {"type": "h1", "text": title},
                        {"type": "p", "text": f"Content for {title}."},
                    ],
                    "edge_browser",
                )

            try:
                with patch.object(
                    reading_pilot,
                    "extract_lesson",
                    side_effect=extract_lesson,
                ):
                    report = reading_bulk.extract_pending_readings(
                        page,
                        self.manifest_path,
                        context,
                    )
            finally:
                browser.close()

        self.assertEqual(len(report["successful_extractions"]), 4)
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["pending"], [])
        self.assertEqual(
            [
                item["lesson_title"]
                for item in report["successful_extractions"]
            ],
            titles,
        )

    def test_individual_failure_does_not_stop_later_readings(self):
        def fail_first_then_save(page, manifest_path, url, browser_context):
            if url == READING_URLS[0]:
                raise reading_pilot.ReadingPilotError("fixture extraction failure")
            return self._mark_extracted(page, manifest_path, url, browser_context)

        with patch.object(
            reading_bulk,
            "extract_pending_reading_by_url",
            side_effect=fail_first_then_save,
        ) as extract:
            report = reading_bulk.extract_pending_readings(
                FakePage(),
                self.manifest_path,
                object(),
            )

        self.assertEqual(extract.call_count, 3)
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(report["failures"][0]["lesson_url"], READING_URLS[0])
        self.assertEqual(
            [item["lesson_url"] for item in report["successful_extractions"]],
            READING_URLS[1:],
        )
        self.assertEqual(
            [item["lesson_url"] for item in report["pending"]],
            [READING_URLS[0]],
        )

    def test_resume_processes_only_items_still_pending(self):
        def fail_first_then_save(page, manifest_path, url, browser_context):
            if url == READING_URLS[0]:
                raise reading_pilot.ReadingPilotError("retry later")
            return self._mark_extracted(page, manifest_path, url, browser_context)

        with patch.object(
            reading_bulk,
            "extract_pending_reading_by_url",
            side_effect=fail_first_then_save,
        ):
            first_run = reading_bulk.extract_pending_readings(
                FakePage(),
                self.manifest_path,
                object(),
            )
        self.assertEqual(len(first_run["pending"]), 1)
        self.assertEqual(len(first_run["successful_extractions"]), 2)

        with patch.object(
            reading_bulk,
            "extract_pending_reading_by_url",
            side_effect=self._mark_extracted,
        ) as extract:
            resumed = reading_bulk.extract_pending_readings(
                FakePage(),
                self.manifest_path,
                object(),
            )

        self.assertEqual(resumed["pending_at_start"], 1)
        self.assertEqual(
            [call.args[2] for call in extract.call_args_list],
            [READING_URLS[0]],
        )
        self.assertEqual(len(resumed["already_extracted"]), 2)
        self.assertEqual(len(resumed["successful_extractions"]), 1)
        self.assertEqual(resumed["pending"], [])

    def test_existing_lesson_is_reused_without_duplicate_extraction(self):
        existing = build_lesson(
            READING_TITLES[0],
            READING_URLS[0],
            [{"type": "p", "text": "Already saved reading."}],
            "edge_browser",
        )
        saved = course_manager.save_lesson("Course Example", existing)
        page = FakePage()

        def extract_lesson(current_page):
            index = READING_URLS.index(current_page.url)
            title = READING_TITLES[index]
            return build_lesson(
                title,
                current_page.url,
                [{"type": "p", "text": f"{title} content."}],
                "edge_browser",
            )

        with patch.object(
            reading_pilot,
            "extract_lesson",
            side_effect=extract_lesson,
        ) as extract:
            report = reading_bulk.extract_pending_readings(
                page,
                self.manifest_path,
                object(),
            )

        self.assertEqual(len(report["reused_saved_lessons"]), 1)
        self.assertEqual(
            report["reused_saved_lessons"][0]["saved_path"],
            saved["path"],
        )
        self.assertEqual(extract.call_count, 2)
        self.assertEqual(page.visited_urls, READING_URLS[1:])
        self.assertEqual(
            len(
                list(
                    (self.manifest_path.parent / "lessons").glob("*.json")
                )
            ),
            3,
        )

    def test_authentication_expiry_pauses_and_leaves_remaining_items_pending(self):
        events = []
        with patch.object(
            reading_bulk,
            "extract_pending_reading_by_url",
            side_effect=reading_pilot.AuthenticationExpiredError(
                "Sign in again in Edge."
            ),
        ) as extract:
            report = reading_bulk.extract_pending_readings(
                FakePage(),
                self.manifest_path,
                object(),
                progress_callback=events.append,
            )

        self.assertTrue(report["paused_for_authentication"])
        self.assertEqual(extract.call_count, 1)
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(
            [item["lesson_url"] for item in report["pending"]],
            READING_URLS,
        )
        self.assertIn(
            "authentication_expired",
            [event["event"] for event in events],
        )


if __name__ == "__main__":
    unittest.main()
