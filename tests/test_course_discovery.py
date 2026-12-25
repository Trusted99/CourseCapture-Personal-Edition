from pathlib import Path
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from app.extractor import course_discovery


COURSE_URL = "https://www.coursera.org/learn/automate-cybersecurity-tasks-with-python"
FIXTURE_PATH = Path(__file__).parent / "fixtures" / "coursera_course_outline.html"
COLLAPSIBLE_FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "coursera_collapsible_modules.html"
)
LEARNING_FIXTURE_PATH = (
    Path(__file__).parent / "fixtures" / "coursera_learning_environment.html"
)


class FakeLocator:
    def __init__(self, label="", on_click=None):
        self.label = label
        self.on_click = on_click
        self.click_options = {}

    def count(self):
        return 1 if self.label else 0

    def nth(self, index):
        if index != 0:
            raise IndexError(index)
        return self

    def is_visible(self):
        return bool(self.label)

    def click(self, **kwargs):
        self.click_options = kwargs
        if self.on_click:
            self.on_click()


class FakePage:
    def __init__(self, access_snapshots, outline_snapshot, outline_states=None):
        self.access_snapshots = list(access_snapshots)
        self.outline_snapshot = outline_snapshot
        self.outline_states = list(outline_states or [])
        self.url = ""
        self.clicked_entrypoint = False
        self.last_access_snapshot = {}
        self.evaluate_calls = []
        self.waits = []
        self.navigation_options = {}
        self.entrypoint_url = None
        self.entrypoint_locator = None

    def goto(self, url, **kwargs):
        self.url = url
        self.navigation_options = kwargs
        return None

    def wait_for_timeout(self, milliseconds):
        self.waits.append(milliseconds)

    def evaluate(self, script):
        self.evaluate_calls.append(script)
        if script == course_discovery.ACCESS_SNAPSHOT_SCRIPT:
            if len(self.access_snapshots) > 1:
                snapshot = self.access_snapshots.pop(0)
            else:
                snapshot = self.access_snapshots[0]
            self.last_access_snapshot = snapshot
            return snapshot
        if script == course_discovery.OUTLINE_STATE_SCRIPT:
            if len(self.outline_states) > 1:
                return self.outline_states.pop(0)
            return self.outline_states[0]
        if script == course_discovery.OUTLINE_SNAPSHOT_SCRIPT:
            return self.outline_snapshot
        if script == course_discovery.EXPAND_AND_SCROLL_SCRIPT:
            return {"expanded": 1}
        raise AssertionError("Unexpected browser script")

    def get_by_role(self, role, name):
        for entrypoint in self.last_access_snapshot.get("entrypoints", []):
            if (
                entrypoint.get("role") == role
                and name.search(entrypoint.get("label", ""))
            ):
                self.entrypoint_locator = FakeLocator(
                    entrypoint["label"],
                    self._click_entrypoint,
                )
                return self.entrypoint_locator
        return FakeLocator()

    def _click_entrypoint(self):
        self.clicked_entrypoint = True
        if self.entrypoint_url:
            self.url = self.entrypoint_url
            return
        parsed = urlsplit(self.url)
        self.url = (
            f"{parsed.scheme}://{parsed.netloc}"
            f"{parsed.path.rstrip('/')}/home/module/1"
        )


class BrowserFixturePage:
    def __init__(self, page, pages):
        self.page = page
        self.pages = pages
        page.route("**/*", self._serve_fixture)

    @property
    def url(self):
        return self.page.url

    def _serve_fixture(self, route):
        path = urlsplit(route.request.url).path
        content = self.pages.get(path)
        if content is None:
            route.fulfill(status=404, body="Not found")
            return
        route.fulfill(status=200, content_type="text/html", body=content)

    def goto(self, url, **kwargs):
        return self.page.goto(url, **kwargs)

    def wait_for_timeout(self, milliseconds):
        self.page.wait_for_timeout(milliseconds)

    def evaluate(self, script):
        return self.page.evaluate(script)

    def get_by_role(self, role, name):
        return self.page.get_by_role(role, name=name)


class CourseDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page()

    def tearDown(self):
        self.page.close()

    def load_fixture(self, path, url):
        html = path.read_text(encoding="utf-8")
        self.page.route(
            "**/*",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body=html,
            ),
        )
        self.page.goto(url, wait_until="domcontentloaded")

    def read_fixture_modules(self):
        self.load_fixture(FIXTURE_PATH, COURSE_URL + "/home/module/1")
        return self.page.evaluate(
            course_discovery.OUTLINE_SNAPSHOT_SCRIPT
        )["modules"]

    def test_course_url_validation_accepts_course_entry_points_only(self):
        self.assertTrue(course_discovery.validate_course_url(COURSE_URL))
        self.assertTrue(
            course_discovery.validate_course_url(
                "https://www.coursera.org/organizations/example/learn/course-id/"
            )
        )
        self.assertFalse(
            course_discovery.validate_course_url(
                "https://www.coursera.org/learn/course-id/lecture/lesson"
            )
        )
        self.assertFalse(
            course_discovery.validate_course_url(
                "http://www.coursera.org/learn/course-id"
            )
        )
        self.assertFalse(
            course_discovery.validate_course_url(
                "https://www.coursera.org:8443/learn/course-id"
            )
        )
        self.assertFalse(
            course_discovery.validate_course_url(
                "https://coursera.example/learn/course-id"
            )
        )

    def test_course_identifier_is_taken_from_learn_path(self):
        self.assertEqual(
            course_discovery.course_identifier_from_url(COURSE_URL),
            "automate-cybersecurity-tasks-with-python",
        )

    def test_course_module_overview_urls_route_to_the_course_root(self):
        self.assertEqual(
            course_discovery.course_url_from_entry_url(
                "https://www.coursera.org/learn/course-id/home/module/9"
            ),
            "https://www.coursera.org/learn/course-id",
        )
        self.assertIsNone(
            course_discovery.course_url_from_entry_url(
                "https://www.coursera.org/learn/course-id/lecture/lesson"
            )
        )

    def test_visible_type_labels_classify_supported_items(self):
        cases = (
            ("Reading, Intro, Completed", "Introduction\nReading", "reading"),
            ("Video, Intro, Not Started", "Introduction\nVideo", "video"),
            ("Graded Assignment, Checkpoint", "Checkpoint\nAssignment", "assignment"),
            ("Quiz, Knowledge Check", "Knowledge Check\nQuiz", "quiz"),
            ("Practice Exercise, Editor", "Editor\nPractice Exercise", "practice_exercise"),
            ("Discussion Prompt, Forum", "Forum\nDiscussion", "other"),
            ("Editor activity", "Python workspace", "unknown"),
        )
        for label, text, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(
                    course_discovery.classify_learning_item(label, text),
                    expected,
                )
        self.assertEqual(
            course_discovery.classify_learning_item(
                "",
                "Introduction\nVideo\n4 min",
            ),
            "video",
        )
        self.assertEqual(
            course_discovery.classify_learning_item(
                "",
                "Introduction\nVideo \u2022 5 min",
            ),
            "video",
        )
        self.assertEqual(
            course_discovery._item_title("", "Introduction\nVideo\n4 min"),
            "Introduction",
        )
        self.assertEqual(
            course_discovery._completion_status("", "Not Completed"),
            "not_started",
        )

    def test_html_fixture_manifest_preserves_order_classifies_and_deduplicates(self):
        fixture = FIXTURE_PATH.read_text(encoding="utf-8")
        self.assertIn('aria-label="Course outline"', fixture)
        self.assertIn("Course progress: 20%", fixture)
        self.assertIn("Send feedback", fixture)
        manifest = course_discovery.build_course_manifest(
            COURSE_URL,
            "Automate Cybersecurity Tasks with Python | Coursera",
            self.read_fixture_modules(),
        )

        self.assertEqual(
            manifest["course_title"],
            "Automate Cybersecurity Tasks with Python",
        )
        self.assertEqual(manifest["course_id"], "automate-cybersecurity-tasks-with-python")
        self.assertEqual(
            [module["module_order"] for module in manifest["modules"]],
            [1, 2],
        )
        self.assertEqual(
            [module["module_title"] for module in manifest["modules"]],
            ["Module 1: Introduction", "Module 2: Working with Python"],
        )
        items = [
            item for module in manifest["modules"] for item in module["items"]
        ]
        self.assertEqual(
            [item["type"] for item in items],
            [
                "video",
                "reading",
                "practice_exercise",
                "quiz",
                "assignment",
                "unknown",
            ],
        )
        self.assertEqual(
            [item["item_order"] for item in manifest["modules"][0]["items"]],
            [1, 2, 3],
        )
        self.assertEqual(items[0]["status"], "skipped")
        self.assertEqual(items[1]["status"], "pending")
        self.assertEqual(items[-1]["status"], "needs_review")
        self.assertEqual(items[0]["completion_status"], "completed")
        self.assertEqual(items[1]["title"], "Getting Basic Information")

    def test_dom_scripts_read_semantic_course_and_lesson_navigation(self):
        self.load_fixture(
            LEARNING_FIXTURE_PATH,
            COURSE_URL + "/home/module/1",
        )
        access = self.page.evaluate(course_discovery.ACCESS_SNAPSHOT_SCRIPT)
        snapshot = self.page.evaluate(course_discovery.OUTLINE_SNAPSHOT_SCRIPT)

        self.assertEqual(
            access["title"],
            "Automate Cybersecurity Tasks with Python",
        )
        self.assertEqual(access["pageCourseId"], "automate-cybersecurity-tasks-with-python")
        self.assertEqual(access["moduleNavigationCount"], 9)
        self.assertTrue(access["lessonNavigationExists"])
        self.assertEqual(access["entrypoints"], [])
        self.assertEqual(len(snapshot["moduleLinks"]), 9)
        self.assertEqual(snapshot["moduleLinks"][0]["title"], "Module 1")
        self.assertEqual(snapshot["currentModule"]["title"], "Module 1")
        self.assertEqual(len(snapshot["currentModule"]["items"]), 5)
        self.assertFalse(snapshot["modules"])

        manifest = course_discovery.build_course_manifest(
            COURSE_URL,
            snapshot["courseTitle"],
            [
                {
                    "title": snapshot["currentModule"]["title"],
                    "items": snapshot["currentModule"]["items"],
                }
            ],
        )
        items = manifest["modules"][0]["items"]
        self.assertEqual(
            [item["type"] for item in items],
            ["video", "reading", "practice_exercise", "quiz", "unknown"],
        )
        self.assertEqual(
            [item["status"] for item in items],
            ["skipped", "pending", "not_extracted", "not_extracted", "needs_review"],
        )
        self.assertEqual(items[1]["title"], "Getting Basic Information Reference")
        self.assertEqual(items[-1]["title"], "Review Your Peers")

    def test_dom_script_expands_nine_controls_without_aria_controls(self):
        html = COLLAPSIBLE_FIXTURE_PATH.read_text(encoding="utf-8")
        self.assertNotIn("aria-controls", html)
        self.load_fixture(
            COLLAPSIBLE_FIXTURE_PATH,
            "https://www.coursera.org/learn/course-id/home/module/1",
        )

        before = self.page.evaluate(course_discovery.OUTLINE_STATE_SCRIPT)
        self.page.evaluate(course_discovery.EXPAND_AND_SCROLL_SCRIPT)
        after = self.page.evaluate(course_discovery.OUTLINE_STATE_SCRIPT)
        snapshot = self.page.evaluate(course_discovery.OUTLINE_SNAPSHOT_SCRIPT)

        self.assertEqual(before["collapsedModuleCount"], 9)
        self.assertEqual(after["collapsedModuleCount"], 0)
        self.assertEqual(len(snapshot["modules"]), 9)
        self.assertEqual(
            [module["module_title"] for module in course_discovery.build_course_manifest(
                "https://www.coursera.org/learn/course-id",
                "Course",
                snapshot["modules"],
            )["modules"]],
            [
                "Module 1: Introduction",
                "Module 2: Python",
                "Module 3: Files",
                "Module 4: Processes",
                "Module 5: Memory",
                "Module 6: Storage",
                "Module 7: Security",
                "Module 8: Networks",
                "Module 9: Capstone",
            ],
        )

    def test_dom_scroll_scan_keeps_items_from_virtualized_dynamic_rows(self):
        html = """
        <!doctype html><html><body>
          <header><h2>Course Example</h2></header>
          <nav aria-label="Course navigation">
            <a href="/learn/course-id/home/module/1" aria-current="page">Module 1</a>
          </nav>
          <nav aria-label="Lessons">
            <div id="viewport" style="height:48px; overflow-y:auto">
              <ul id="items">
                <li style="height:32px"><a href="/learn/course-id/reading/1">Reading 1<br>Reading</a></li>
                <li style="height:32px"><a href="/learn/course-id/reading/2">Reading 2<br>Reading</a></li>
                <li style="height:32px"><a href="/learn/course-id/reading/3">Reading 3<br>Reading</a></li>
              </ul>
            </div>
          </nav>
          <script>
            let loaded = false;
            const viewport = document.querySelector("#viewport");
            viewport.addEventListener("scroll", () => {
              if (!loaded && viewport.scrollTop > 0) {
                loaded = true;
                document.querySelector("#items").innerHTML = `
                  <li style="height:32px"><a href="/learn/course-id/reading/3">Reading 3<br>Reading</a></li>
                  <li style="height:32px"><a href="/learn/course-id/reading/4">Reading 4<br>Reading</a></li>
                  <li style="height:32px"><a href="/learn/course-id/reading/5">Reading 5<br>Reading</a></li>`;
              }
            });
          </script>
        </body></html>
        """
        self.page.route(
            "**/*",
            lambda route: route.fulfill(
                status=200,
                content_type="text/html",
                body=html,
            ),
        )
        self.page.goto(
            "https://www.coursera.org/learn/course-id/home/module/1"
        )

        snapshot = self.page.evaluate(course_discovery.OUTLINE_SNAPSHOT_SCRIPT)

        self.assertEqual(
            [item["title"] for item in course_discovery.build_course_manifest(
                "https://www.coursera.org/learn/course-id",
                snapshot["courseTitle"],
                [{"title": "Module 1", "items": snapshot["currentModule"]["items"]}],
            )["modules"][0]["items"]],
            ["Reading 1", "Reading 2", "Reading 3", "Reading 4", "Reading 5"],
        )

    def test_live_dom_workflow_enters_course_and_visits_each_module_only(self):
        course_id = "automate-cybersecurity-tasks-with-python"
        overview_html = f"""
        <!doctype html><html><head><title>Course Overview</title></head><body>
          <h1>Course Overview</h1>
          <button onclick="location.href='/learn/{course_id}/home/module/1'">
            Go To Course
          </button>
        </body></html>
        """

        def module_html(current_module, items):
            module_links = ""
            for order in (1, 2):
                current = ' aria-current="page"' if order == current_module else ""
                module_links += (
                    f'<li><a href="/learn/{course_id}/home/module/{order}"'
                    f'{current}>Module {order}</a></li>'
                )
            lesson_links = "".join(
                f'<li><a href="/learn/{course_id}/{path}">{text}</a></li>'
                for path, text in items
            )
            return f"""
            <!doctype html><html><head><title>Course page | Coursera</title></head><body>
              <header><h2>Automate Cybersecurity Tasks with Python</h2></header>
              <nav aria-label="Course navigation"><ul>{module_links}</ul></nav>
              <nav aria-label="Lessons"><ul>{lesson_links}</ul></nav>
            </body></html>
            """

        module_one = module_html(
            1,
            [
                ("lecture/intro", "Introduction<br>Video &bull; 5 min"),
                ("reading/basic", "Basic Information<br>Reading &bull; 6 min"),
            ],
        )
        module_two = module_html(
            2,
            [
                ("quiz/checkpoint", "Checkpoint<br>Quiz &bull; 10 min"),
                ("assignment/project", "Project<br>Graded Assignment &bull; 1h"),
            ],
        )
        fixture_page = BrowserFixturePage(
            self.page,
            {
                f"/learn/{course_id}": overview_html,
                f"/learn/{course_id}/home/module/1": module_one,
                f"/learn/{course_id}/home/module/2": module_two,
            },
        )
        navigated_urls = []
        self.page.on(
            "framenavigated",
            lambda frame: navigated_urls.append(frame.url)
            if frame == self.page.main_frame
            else None,
        )

        manifest = course_discovery.discover_course_outline(
            fixture_page,
            COURSE_URL,
        )

        self.assertEqual(manifest["course_title"], "Automate Cybersecurity Tasks with Python")
        self.assertEqual(len(manifest["modules"]), 2)
        self.assertEqual(
            [module["module_title"] for module in manifest["modules"]],
            ["Module 1", "Module 2"],
        )
        self.assertEqual(
            [len(module["items"]) for module in manifest["modules"]],
            [2, 2],
        )
        self.assertEqual(
            [
                item["type"]
                for module in manifest["modules"]
                for item in module["items"]
            ],
            ["video", "reading", "quiz", "assignment"],
        )
        self.assertTrue(fixture_page.url.endswith("/home/module/1"))
        self.assertTrue(any("/home/module/2" in url for url in navigated_urls))
        self.assertFalse(any("/lecture/" in url or "/reading/" in url for url in navigated_urls))

    def test_public_overview_uses_existing_resume_entrypoint(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course Overview",
                    "moduleHeadingCount": 0,
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "outlineItemCount": 0,
                    "entrypoints": [{"role": "button", "label": "Resume"}],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Course Learning",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "outlineItemCount": 4,
                    "entrypoints": [],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
            ],
            outline_snapshot={
                "courseTitle": "Course Learning",
                "modules": self.read_fixture_modules(),
            },
            outline_states=[{"ready": True}],
        )
        manifest = course_discovery.discover_course_outline(page, COURSE_URL)

        self.assertTrue(page.clicked_entrypoint)
        self.assertEqual(manifest["course_title"], "Course Learning")
        self.assertEqual(len(manifest["modules"]), 2)

    def test_initial_page_waits_for_delayed_course_entry_control(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "",
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "entrypoints": [],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Course Overview",
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "entrypoints": [{"role": "button", "label": "Go To Course"}],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Course Learning",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "entrypoints": [],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
            ],
            outline_snapshot={
                "courseTitle": "Course Learning",
                "modules": self.read_fixture_modules(),
            },
            outline_states=[{"ready": True}],
        )

        manifest = course_discovery.discover_course_outline(page, COURSE_URL)

        self.assertTrue(page.clicked_entrypoint)
        self.assertTrue(page.entrypoint_locator.click_options["no_wait_after"])
        self.assertIn(300, page.waits)
        self.assertEqual(manifest["course_title"], "Course Learning")

    def test_course_entry_that_opens_a_different_course_is_rejected(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course Overview",
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "entrypoints": [{"role": "button", "label": "Go To Course"}],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Different Course",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "entrypoints": [],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
            ],
            outline_snapshot={"modules": []},
        )
        page.entrypoint_url = "https://www.coursera.org/learn/other-course/home/module/1"

        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "different course",
        ):
            course_discovery.discover_course_outline(page, COURSE_URL)

        self.assertNotIn(course_discovery.OUTLINE_SNAPSHOT_SCRIPT, page.evaluate_calls)

    def test_public_outline_preview_uses_resume_before_discovery(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course Overview",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "outlineItemCount": 4,
                    "entrypoints": [{"role": "button", "label": "Resume"}],
                    "hasCompletionIndicators": False,
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Course Learning",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "outlineItemCount": 4,
                    "entrypoints": [],
                    "hasCompletionIndicators": True,
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
            ],
            outline_snapshot={
                "courseTitle": "Course Learning",
                "modules": self.read_fixture_modules(),
            },
            outline_states=[{"ready": True}],
        )
        manifest = course_discovery.discover_course_outline(page, COURSE_URL)

        self.assertTrue(page.clicked_entrypoint)
        self.assertEqual(manifest["course_title"], "Course Learning")

    def test_collapsed_outline_without_entrypoint_is_an_accessible_course_page(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course title",
                    "moduleNavigationCount": 2,
                    "lessonNavigationExists": True,
                    "outlineItemCount": 0,
                    "entrypoints": [],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                }
            ],
            outline_snapshot={
                "courseTitle": "Course title",
                "modules": self.read_fixture_modules(),
            },
            outline_states=[{"ready": True}],
        )
        manifest = course_discovery.discover_course_outline(page, COURSE_URL)

        self.assertFalse(page.clicked_entrypoint)
        self.assertEqual(len(manifest["modules"]), 2)

    def test_inaccessible_course_stops_without_opening_lessons(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Sign in",
                    "moduleHeadingCount": 0,
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "outlineItemCount": 0,
                    "loginRequired": True,
                    "enrollmentRequired": False,
                }
            ],
            outline_snapshot={"modules": []},
        )
        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "sign in",
        ):
            course_discovery.discover_course_outline(page, COURSE_URL)
        self.assertNotIn(course_discovery.OUTLINE_SNAPSHOT_SCRIPT, page.evaluate_calls)

    def test_enrollment_prompt_is_never_treated_as_access(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course Overview",
                    "moduleHeadingCount": 0,
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "outlineItemCount": 0,
                    "loginRequired": False,
                    "enrollmentRequired": True,
                }
            ],
            outline_snapshot={"modules": []},
        )
        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "No enrollment or purchase was attempted",
        ):
            course_discovery.discover_course_outline(page, COURSE_URL)

    def test_post_resume_login_gate_is_reported_instead_of_using_stale_overview(self):
        page = FakePage(
            access_snapshots=[
                {
                    "title": "Course Overview",
                    "moduleHeadingCount": 0,
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "outlineItemCount": 0,
                    "entrypoints": [{"role": "button", "label": "Resume"}],
                    "loginRequired": False,
                    "enrollmentRequired": False,
                },
                {
                    "title": "Sign in",
                    "moduleHeadingCount": 0,
                    "moduleNavigationCount": 0,
                    "lessonNavigationExists": False,
                    "outlineItemCount": 0,
                    "loginRequired": True,
                    "enrollmentRequired": False,
                },
            ],
            outline_snapshot={"modules": []},
        )
        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "sign in",
        ):
            course_discovery.discover_course_outline(page, COURSE_URL)
        self.assertTrue(page.clicked_entrypoint)

    def test_outline_preparation_repeats_after_dynamic_loading_changes_state(self):
        page = FakePage(
            access_snapshots=[],
            outline_snapshot={"modules": []},
            outline_states=[
                {"moduleCount": 1, "collapsedModuleCount": 1, "itemCount": 0, "heights": [100]},
                {"moduleCount": 2, "collapsedModuleCount": 0, "itemCount": 3, "heights": [200]},
                {"moduleCount": 2, "collapsedModuleCount": 0, "itemCount": 3, "heights": [200]},
            ],
        )
        course_discovery._prepare_course_outline(page)

        self.assertEqual(
            page.evaluate_calls.count(course_discovery.EXPAND_AND_SCROLL_SCRIPT),
            2,
        )

    def test_unexpanded_modules_produce_a_clear_discovery_error(self):
        page = FakePage(
            access_snapshots=[],
            outline_snapshot={"modules": []},
            outline_states=[
                {"collapsedModuleCount": 1},
                {"collapsedModuleCount": 1},
            ],
        )
        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "could not be expanded",
        ):
            course_discovery._prepare_course_outline(page)

    def test_empty_module_snapshot_is_actionable(self):
        with self.assertRaisesRegex(course_discovery.CourseDiscoveryError, "No course modules"):
            course_discovery.build_course_manifest(COURSE_URL, "Course", [])
        with self.assertRaisesRegex(
            course_discovery.CourseDiscoveryError,
            "no learning items",
        ):
            course_discovery.build_course_manifest(
                COURSE_URL,
                "Course",
                [{"title": "Module 1", "items": []}],
            )


if __name__ == "__main__":
    unittest.main()
