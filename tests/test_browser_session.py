import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.browser import session


class BrowserSessionTests(unittest.TestCase):
    def test_existing_cdp_session_is_reused_without_launching_edge(self):
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(session, "_is_cdp_available", return_value=True),
            mock.patch.object(session, "_find_edge_executable") as find_edge,
            mock.patch.object(session.subprocess, "Popen") as popen,
        ):
            endpoint = session._ensure_edge_cdp()

        self.assertEqual(endpoint, "http://127.0.0.1:9222")
        find_edge.assert_not_called()
        popen.assert_not_called()

    def test_add_course_cdp_check_does_not_launch_a_browser(self):
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(session, "_is_cdp_available", return_value=False),
            mock.patch.object(session, "_find_edge_executable") as find_edge,
            mock.patch.object(session.subprocess, "Popen") as popen,
        ):
            self.assertFalse(session.edge_cdp_is_available())

        find_edge.assert_not_called()
        popen.assert_not_called()

    def test_course_discovery_can_require_existing_cdp_without_launching(self):
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(session, "_is_cdp_available", return_value=False),
            mock.patch.object(session, "_ensure_edge_cdp") as ensure,
        ):
            with self.assertRaisesRegex(
                session.CourseDiscoveryError,
                "No existing Microsoft Edge CDP session",
            ):
                session.discover_course_with_edge(
                    "https://www.coursera.org/learn/course-example",
                    require_existing_browser=True,
                )

        ensure.assert_not_called()

    def test_launch_uses_configured_port_and_persistent_profile(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            profile_directory = os.path.join(temporary_directory, "EdgeProfile")
            os.makedirs(profile_directory)
            process = mock.Mock()
            process.poll.return_value = None
            with (
                mock.patch.object(
                    session,
                    "_browser_settings",
                    return_value={
                        "cdp_port": 9333,
                        "profile_directory": profile_directory,
                        "startup_timeout_seconds": 5,
                        "initial_url": "https://www.coursera.org",
                    },
                ),
                mock.patch.object(
                    session,
                    "_is_cdp_available",
                    side_effect=[False, True],
                ),
                mock.patch.object(
                    session,
                    "_find_edge_executable",
                    return_value=r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                ),
                mock.patch.object(
                    session.subprocess,
                    "Popen",
                    return_value=process,
                ) as popen,
                mock.patch.object(session.time, "sleep"),
            ):
                endpoint = session._ensure_edge_cdp()

        self.assertEqual(endpoint, "http://127.0.0.1:9333")
        arguments = popen.call_args.args[0]
        self.assertIn("--remote-debugging-address=127.0.0.1", arguments)
        self.assertIn("--remote-debugging-port=9333", arguments)
        self.assertIn(f"--user-data-dir={profile_directory}", arguments)
        self.assertEqual(arguments[-1], "https://www.coursera.org")
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_launch_reuses_an_existing_profile_directory(self):
        with tempfile.TemporaryDirectory() as profile_directory:
            with mock.patch.object(
                session.subprocess,
                "Popen",
                return_value=mock.Mock(),
            ) as popen:
                session._launch_edge(
                    "msedge.exe",
                    "http://127.0.0.1:9222",
                    profile_directory,
                    "https://www.coursera.org",
                )
                session._launch_edge(
                    "msedge.exe",
                    "http://127.0.0.1:9222",
                    profile_directory,
                    "https://www.coursera.org",
                )
                self.assertTrue(os.path.isdir(profile_directory))

        self.assertEqual(popen.call_count, 2)
        for call in popen.call_args_list:
            self.assertIn(f"--user-data-dir={profile_directory}", call.args[0])

    def test_wait_for_cdp_succeeds_after_polling(self):
        process = mock.Mock()
        process.poll.return_value = None
        with (
            mock.patch.object(
                session,
                "_is_cdp_available",
                side_effect=[False, True],
            ),
            mock.patch.object(session.time, "sleep") as sleep,
        ):
            session._wait_for_cdp(
                "http://127.0.0.1:9222",
                process,
                timeout=2,
            )

        sleep.assert_called_once()

    def test_wait_for_cdp_times_out(self):
        process = mock.Mock()
        process.poll.return_value = None
        with (
            mock.patch.object(session, "_is_cdp_available", return_value=False),
            mock.patch.object(
                session.time,
                "monotonic",
                side_effect=[0.0, 0.0, 0.2],
            ),
        ):
            with self.assertRaises(session.BrowserStartupTimeout):
                session._wait_for_cdp(
                    "http://127.0.0.1:9222",
                    process,
                    timeout=0.1,
                )

    def test_missing_edge_executable_is_reported(self):
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(session, "_is_cdp_available", return_value=False),
            mock.patch.object(session, "_find_edge_executable", return_value=None),
            mock.patch.object(session.console, "print") as print_message,
            mock.patch.object(session.subprocess, "Popen") as popen,
        ):
            result = session._ensure_edge_cdp()

        self.assertFalse(result)
        self.assertIn("Could not locate Microsoft Edge.", str(print_message.call_args))
        popen.assert_not_called()

    def test_edge_launch_failure_is_reported(self):
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(session, "_is_cdp_available", return_value=False),
            mock.patch.object(session, "_find_edge_executable", return_value="msedge.exe"),
            mock.patch.object(session, "_edge_profile_directory", return_value="profile"),
            mock.patch.object(
                session.subprocess,
                "Popen",
                side_effect=OSError("access denied"),
            ),
            mock.patch.object(session.console, "print") as print_message,
        ):
            result = session._ensure_edge_cdp()

        self.assertFalse(result)
        self.assertIn("Edge failed to start.", str(print_message.call_args))

    def test_edge_executable_discovery_checks_common_installation_paths(self):
        environment = {
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
            "ProgramFiles": r"C:\Program Files",
            "LOCALAPPDATA": r"C:\Users\Example\AppData\Local",
        }
        expected_path = os.path.join(
            environment["ProgramFiles"],
            "Microsoft",
            "Edge",
            "Application",
            "msedge.exe",
        )
        with (
            mock.patch.object(session.sys, "platform", "win32"),
            mock.patch.dict(session.os.environ, environment, clear=True),
            mock.patch.object(
                session.os.path,
                "isfile",
                side_effect=lambda path: path == expected_path,
            ),
            mock.patch.object(session.shutil, "which", return_value=None),
        ):
            executable = session._find_edge_executable()

        self.assertEqual(executable, expected_path)

    def test_playwright_connection_failure_is_reported(self):
        playwright = mock.Mock()
        playwright.chromium.connect_over_cdp.side_effect = RuntimeError(
            "connection refused"
        )
        playwright_context = mock.MagicMock()
        playwright_context.__enter__.return_value = playwright
        with (
            mock.patch.object(
                session,
                "_ensure_edge_cdp",
                return_value="http://127.0.0.1:9222",
            ),
            mock.patch.object(session, "sync_playwright", return_value=playwright_context),
            mock.patch.object(session.console, "print") as print_message,
        ):
            session.start_browser_session()

        rendered_panels = [
            call.args[0].renderable
            for call in print_message.call_args_list
            if hasattr(call.args[0], "renderable")
        ]
        self.assertTrue(
            any("Could not connect to Microsoft Edge." in panel for panel in rendered_panels)
        )

    def test_browser_session_is_not_terminated_after_cdp_start(self):
        process = mock.Mock()
        process.poll.return_value = None
        with (
            mock.patch.object(session, "_browser_settings", return_value={}),
            mock.patch.object(
                session,
                "_is_cdp_available",
                side_effect=[False, True],
            ),
            mock.patch.object(session, "_find_edge_executable", return_value="msedge.exe"),
            mock.patch.object(session, "_edge_profile_directory", return_value="profile"),
            mock.patch.object(session.subprocess, "Popen", return_value=process),
            mock.patch.object(session.time, "sleep"),
        ):
            endpoint = session._ensure_edge_cdp()

        self.assertEqual(endpoint, "http://127.0.0.1:9222")
        process.terminate.assert_not_called()
        process.kill.assert_not_called()

    def test_start_browser_session_keeps_zero_argument_caller_compatibility(self):
        self.assertEqual(len(inspect.signature(session.start_browser_session).parameters), 0)
        with (
            mock.patch.object(session, "_ensure_edge_cdp", return_value=None),
            mock.patch.object(session.console, "print"),
        ):
            self.assertIsNone(session.start_browser_session())

    def test_course_discovery_reuses_the_existing_edge_connection_helper(self):
        playwright = mock.Mock()
        browser = mock.Mock()
        context = mock.Mock()
        page = mock.Mock()
        browser.contexts = [context]
        context.pages = [page]
        playwright_context = mock.MagicMock()
        playwright_context.__enter__.return_value = playwright
        expected_manifest = {"course_title": "Course"}

        with (
            mock.patch.object(
                session,
                "_ensure_edge_cdp",
                return_value="http://127.0.0.1:9222",
            ),
            mock.patch.object(
                session,
                "sync_playwright",
                return_value=playwright_context,
            ),
            mock.patch.object(session, "connect_to_edge", return_value=browser) as connect,
            mock.patch.object(
                session,
                "discover_course_outline",
                return_value=expected_manifest,
            ) as discover,
        ):
            result = session.discover_course_with_edge(
                "https://www.coursera.org/learn/course-id"
            )

        self.assertEqual(result, expected_manifest)
        connect.assert_called_once_with(playwright, "http://127.0.0.1:9222")
        discover.assert_called_once_with(page, "https://www.coursera.org/learn/course-id")

    def test_bulk_reading_reuses_one_authenticated_edge_connection(self):
        manifest = {
            "course_title": "Course",
            "modules": [
                {
                    "module_title": "Module 1",
                    "items": [
                        {
                            "title": "Reading",
                            "type": "reading",
                            "url": "https://www.coursera.org/learn/course/reading/1",
                            "status": "pending",
                        }
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            manifest_path = Path(temporary_directory) / "manifest.json"
            manifest_path.write_text(
                json.dumps(manifest),
                encoding="utf-8",
            )
            browser = mock.Mock()
            context = mock.Mock()
            page = mock.Mock()
            browser.contexts = [context]
            context.pages = [page]
            playwright = mock.Mock()
            playwright_context = mock.MagicMock()
            playwright_context.__enter__.return_value = playwright
            progress_callback = mock.Mock()
            expected_report = {"successful_extractions": []}

            with (
                mock.patch.object(
                    session,
                    "_ensure_edge_cdp",
                    return_value="http://127.0.0.1:9222",
                ),
                mock.patch.object(
                    session,
                    "sync_playwright",
                    return_value=playwright_context,
                ),
                mock.patch.object(
                    session,
                    "connect_to_edge",
                    return_value=browser,
                ) as connect,
                mock.patch.object(
                    session,
                    "extract_pending_readings",
                    return_value=expected_report,
                ) as extract,
            ):
                result = session.extract_pending_readings_with_edge(
                    manifest_path,
                    progress_callback,
                )

        self.assertEqual(result, expected_report)
        connect.assert_called_once_with(playwright, "http://127.0.0.1:9222")
        extract.assert_called_once_with(
            page,
            manifest_path,
            context,
            progress_callback=progress_callback,
        )

    def test_bulk_reading_with_no_pending_items_does_not_connect_to_edge(self):
        manifest = {
            "course_title": "Course",
            "modules": [
                {
                    "module_title": "Module 1",
                    "items": [
                        {
                            "title": "Reading",
                            "type": "reading",
                            "url": "https://www.coursera.org/learn/course/reading/1",
                            "status": "extracted",
                        }
                    ],
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            manifest_path = Path(temporary_directory) / "manifest.json"
            manifest_path.write_text(
                json.dumps(manifest),
                encoding="utf-8",
            )
            with mock.patch.object(
                session,
                "_ensure_edge_cdp",
                side_effect=AssertionError("No pending items require Edge"),
            ):
                report = session.extract_pending_readings_with_edge(manifest_path)

        self.assertEqual(report["pending_at_start"], 0)
        self.assertEqual(len(report["already_extracted"]), 1)
        self.assertEqual(report["pending"], [])

    def test_invalid_course_url_does_not_start_or_connect_edge(self):
        with mock.patch.object(session, "_ensure_edge_cdp") as ensure_edge:
            with self.assertRaises(session.CourseDiscoveryError):
                session.discover_course_with_edge("https://example.org/learn/course")

        ensure_edge.assert_not_called()

    def test_course_overview_in_guided_browser_routes_to_discovery(self):
        page = mock.Mock()
        page.title.return_value = "Course page"
        page.url = "https://www.coursera.org"
        context = mock.Mock()
        context.pages = [page]
        browser = mock.Mock()
        browser.contexts = [context]
        playwright = mock.Mock()
        playwright_context = mock.MagicMock()
        playwright_context.__enter__.return_value = playwright
        course_url = "https://www.coursera.org/learn/course-id"

        with (
            mock.patch.object(
                session,
                "_ensure_edge_cdp",
                return_value="http://127.0.0.1:9222",
            ),
            mock.patch.object(
                session,
                "sync_playwright",
                return_value=playwright_context,
            ),
            mock.patch.object(session, "connect_to_edge", return_value=browser),
            mock.patch.object(
                session.console,
                "input",
                side_effect=["Course", "2", course_url, "4"],
            ),
            mock.patch.object(session.console, "print"),
            mock.patch(
                "app.cli.commands.start_reading_first_discovery"
            ) as discover,
            mock.patch.object(session, "extract_lesson") as extract,
        ):
            session.start_browser_session()

        discover.assert_called_once_with(course_url, page=page)
        extract.assert_not_called()
        page.goto.assert_not_called()


if __name__ == "__main__":
    unittest.main()
