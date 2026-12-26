import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console

from app.cli import commands


COURSE_URL = "https://www.coursera.org/learn/physics-basics"
READING_URL = (
    "https://www.coursera.org/learn/physics-basics/"
    "supplement/optics/optics-fundamentals"
)


class CourseLibraryCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.courses_directory = self.root / "courses"
        self.course_directory = self.courses_directory / "physics-basics"
        self.lessons_directory = self.course_directory / "lessons"
        self.courses_directory.mkdir()
        self.manifest_path = self.course_directory / "manifest.json"
        self.write_manifest()
        self.write_lesson()
        self.output = None

    def tearDown(self):
        self.temporary_directory.cleanup()

    def install_console(self):
        from io import StringIO

        self.output = StringIO()
        console = Console(
            file=self.output,
            force_terminal=False,
            color_system=None,
            width=200,
        )
        patcher = patch.object(commands, "console", console)
        patcher.start()
        self.addCleanup(patcher.stop)
        return console

    def write_manifest(self, modules=None):
        self.course_directory.mkdir(parents=True, exist_ok=True)
        manifest = {
            "course_title": "Physics Basics",
            "course_url": COURSE_URL,
            "modules": modules
            or [
                {
                    "module_title": "Module 1",
                    "module_order": 1,
                    "items": [
                        {
                            "title": "Optics Fundamentals",
                            "type": "reading",
                            "url": READING_URL,
                            "status": "extracted",
                            "item_order": 1,
                        },
                        {
                            "title": "Pending Reading",
                            "type": "reading",
                            "url": (
                                "https://www.coursera.org/learn/physics-basics/"
                                "supplement/optics/pending"
                            ),
                            "status": "pending",
                            "item_order": 2,
                        },
                        {
                            "title": "Failed Reading",
                            "type": "reading",
                            "url": (
                                "https://www.coursera.org/learn/physics-basics/"
                                "supplement/optics/failed"
                            ),
                            "status": "failed",
                            "item_order": 3,
                        },
                        {
                            "title": "Video",
                            "type": "video",
                            "url": (
                                "https://www.coursera.org/learn/physics-basics/"
                                "lecture/intro"
                            ),
                            "status": "skipped",
                            "item_order": 4,
                        },
                    ],
                }
            ],
        }
        for module in manifest["modules"]:
            for item in module["items"]:
                item.setdefault("completion_status", "Not completed")
        self.manifest_path.write_text(
            json.dumps(manifest),
            encoding="utf-8",
        )
        return manifest

    def write_lesson(self):
        self.lessons_directory.mkdir(parents=True, exist_ok=True)
        lesson_path = self.lessons_directory / "optics.json"
        lesson_path.write_text(
            json.dumps(
                {
                    "title": "Optics Fundamentals",
                    "url": READING_URL,
                    "blocks": [
                        {"type": "paragraph", "text": "Study content."}
                    ],
                }
            ),
            encoding="utf-8",
        )
        return lesson_path

    def run_app(self, choices):
        console = self.install_console()
        with patch.object(console, "input", side_effect=choices), patch.object(
            commands,
            "get_project_path",
            return_value=self.courses_directory,
        ):
            commands.run_application()
        return self.output.getvalue()

    @staticmethod
    def extraction_report():
        return {
            "course_title": "Physics Basics",
            "total_readings": 3,
            "pending_at_start": 1,
            "successful_extractions": [
                {
                    "module_title": "Module 1",
                    "lesson_title": "Pending Reading",
                }
            ],
            "reused_saved_lessons": [],
            "already_extracted": [
                {
                    "module_title": "Module 1",
                    "lesson_title": "Optics Fundamentals",
                }
            ],
            "failures": [],
            "paused_for_authentication": False,
            "pending": [],
            "non_reading_statuses": [
                {"type": "video", "status": "skipped", "count": 1}
            ],
        }

    def test_main_menu_has_four_requested_entries_and_exit(self):
        output = self.run_app(["4"])

        for option in ("Add New Course", "My Courses", "Settings", "Exit"):
            self.assertIn(option, output)

    def test_add_course_collects_name_and_platform_then_extracts_after_discovery(self):
        manifest = self.write_manifest()
        operations = []

        def discover(course_url, **kwargs):
            operations.append(("discover", course_url, kwargs))
            return manifest, self.manifest_path

        def extract(manifest_path, progress_callback):
            operations.append(("extract", manifest_path))
            return self.extraction_report()

        def generate(course_directory):
            operations.append(("documents", course_directory))

        with (
            patch.object(
                commands,
                "discover_and_save_course_manifest",
                side_effect=discover,
            ) as discover,
            patch.object(
                commands,
                "extract_pending_readings_with_edge",
                side_effect=extract,
            ) as extract,
            patch.object(
                commands,
                "edge_cdp_is_available",
                return_value=True,
            ),
            patch.object(
                commands,
                "_generate_course_notes",
                side_effect=generate,
            ),
        ):
            output = self.run_app(
                ["1", "Operating Systems", "A", "Coursera", COURSE_URL, "4"]
            )

        discover.assert_called_once_with(
            COURSE_URL,
            course_name="Operating Systems",
            platform_name="Coursera",
            require_existing_browser=True,
        )
        extract.assert_called_once_with(
            self.manifest_path,
            progress_callback=commands._display_bulk_reading_progress,
        )
        self.assertEqual(
            [operation[0] for operation in operations],
            ["discover", "extract", "documents"],
        )
        self.assertIn("Learning Items by", output)
        self.assertIn("BULK READING EXTRACTION COMPLETE", output)
        self.assertIn("Choose whether to generate course study documents", output)

    def test_course_name_is_required_before_selecting_access_method(self):
        with patch.object(
            commands,
            "discover_and_save_course_manifest",
        ) as discover:
            output = self.run_app(["1", "   ", "4"])

        discover.assert_not_called()
        self.assertIn("Course name cannot be empty", output)

    def test_authenticated_browser_requires_an_existing_edge_connection(self):
        with (
            patch.object(
                commands,
                "edge_cdp_is_available",
                return_value=False,
            ) as check_connection,
            patch.object(
                commands,
                "discover_and_save_course_manifest",
            ) as discover,
        ):
            output = self.run_app(
                ["1", "Operating Systems", "A", "Coursera", COURSE_URL, "4"]
            )

        check_connection.assert_called_once_with()
        discover.assert_not_called()
        self.assertIn("No existing Microsoft Edge CDP session", output)
        self.assertIn("sign in to Coursera", output)

    def test_public_course_url_is_validated_then_unsupported_discovery_is_reported(self):
        with patch.object(
            commands,
            "discover_and_save_course_manifest",
        ) as discover:
            output = self.run_app(
                [
                    "1",
                    "Public Course",
                    "B",
                    "edX",
                    "https://courses.example.org/program",
                    "4",
                ]
            )

        discover.assert_not_called()
        self.assertIn("Public course discovery is not currently supported", output)
        self.assertIn("individual lesson pages", output)

    def test_invalid_public_course_url_stops_before_discovery(self):
        with patch.object(
            commands,
            "discover_and_save_course_manifest",
        ) as discover:
            output = self.run_app(
                ["1", "Public Course", "B", "edX", "not a URL", "4"]
            )

        discover.assert_not_called()
        self.assertIn("Invalid public course URL", output)

    def test_discovery_failure_does_not_start_extraction_or_export(self):
        with (
            patch.object(
                commands,
                "edge_cdp_is_available",
                return_value=True,
            ),
            patch.object(
                commands,
                "discover_and_save_course_manifest",
                side_effect=commands.CourseDiscoveryError(
                    "Coursera requires you to sign in."
                ),
            ),
            patch.object(
                commands,
                "extract_pending_readings_with_edge",
            ) as extract,
            patch.object(commands, "export_course") as export,
        ):
            output = self.run_app(
                ["1", "Operating Systems", "A", "Coursera", COURSE_URL, "4"]
            )

        extract.assert_not_called()
        export.assert_not_called()
        self.assertIn("Course discovery failed", output)
        self.assertIn("Sign in to Coursera in the connected Edge session", output)

    def test_document_format_choices_run_only_the_selected_export(self):
        formats = {"1": "word", "2": "pdf", "3": "both"}
        manifest = self.write_manifest()
        for choice, expected_format in formats.items():
            with self.subTest(choice=choice):
                with (
                    patch.object(
                        commands,
                        "edge_cdp_is_available",
                        return_value=True,
                    ),
                    patch.object(
                        commands,
                        "discover_and_save_course_manifest",
                        return_value=(manifest, self.manifest_path),
                    ),
                    patch.object(
                        commands,
                        "extract_pending_readings_with_edge",
                        return_value=self.extraction_report(),
                    ),
                    patch.object(commands, "export_course") as export,
                    patch.object(commands, "_display_export_report"),
                ):
                    self.run_app(
                        [
                            "1",
                            "Operating Systems",
                            "A",
                            "Coursera",
                            COURSE_URL,
                            choice,
                            "4",
                        ]
                    )

                export.assert_called_once_with(
                    self.course_directory,
                    format=expected_format,
                )

    def test_document_menu_can_return_directly_to_main_menu(self):
        manifest = self.write_manifest()
        with (
            patch.object(
                commands,
                "edge_cdp_is_available",
                return_value=True,
            ),
            patch.object(
                commands,
                "discover_and_save_course_manifest",
                return_value=(manifest, self.manifest_path),
            ),
            patch.object(
                commands,
                "extract_pending_readings_with_edge",
                return_value=self.extraction_report(),
            ),
            patch.object(commands, "export_course") as export,
        ):
            output = self.run_app(
                ["1", "Operating Systems", "A", "Coursera", COURSE_URL, "m", "4"]
            )

        export.assert_not_called()
        self.assertIn("Return to main menu", output)

    def test_options_two_three_and_four_keep_their_existing_dispatch(self):
        with (
            patch.object(commands, "my_courses") as my_courses,
            patch.object(commands, "show_settings") as settings,
        ):
            self.run_app(["2", "3", "4"])

        my_courses.assert_called_once_with()
        settings.assert_called_once_with()

    def test_course_library_uses_manifest_counts_and_notes_files(self):
        exports = self.course_directory / "exports"
        exports.mkdir(parents=True)
        (exports / "physics-basics.docx").write_bytes(b"word")
        (exports / "physics-basics.pdf").write_bytes(b"pdf")

        output = self.run_app(["2", "0", "4"])

        self.assertIn("My Courses", output)
        self.assertIn("Physics Basics", output)
        self.assertIn("Modules", output)
        self.assertIn("Generated (Word + PDF)", output)
        self.assertIn("Back to main menu", output)

    def test_missing_and_malformed_manifests_are_reported_without_crashing(self):
        missing_directory = self.courses_directory / "legacy-course"
        (missing_directory / "lessons").mkdir(parents=True)
        malformed_directory = self.courses_directory / "broken-course"
        malformed_directory.mkdir()
        (malformed_directory / "manifest.json").write_text(
            "{broken",
            encoding="utf-8",
        )
        self.manifest_path.unlink()

        output = self.run_app(["2", "4"])

        self.assertIn("no manifest.json", output)
        self.assertIn("manifest.json", output)
        self.assertIn("No valid saved course manifests", output)
        self.assertIn("Thank you for using Course Extractor", output)

    def test_course_selection_navigation_displays_manifest_order_and_statuses(self):
        output = self.run_app(["2", "1", "1", "5", "4"])

        self.assertIn("Course: Physics Basics", output)
        self.assertIn("View Course Structure", output)
        self.assertIn("Module 1", output)
        self.assertIn("Optics Fundamentals", output)
        self.assertIn("Pending Reading", output)
        self.assertIn("Video", output)
        self.assertIn("extracted", output)
        self.assertIn("pending", output)
        self.assertIn("skipped", output)

    def test_extraction_action_reuses_bulk_runner_and_offers_notes(self):
        with patch.object(
            commands,
            "extract_pending_readings_with_edge",
            return_value=self.extraction_report(),
        ) as extract, patch.object(commands, "export_course") as export:
            output = self.run_app(
                ["2", "1", "2", "1", "n", "5", "4"]
            )

        extract.assert_called_once_with(
            self.manifest_path,
            progress_callback=commands._display_bulk_reading_progress,
        )
        export.assert_not_called()
        self.assertIn("BULK READING EXTRACTION COMPLETE", output)

    def test_extraction_can_continue_to_course_document_generation(self):
        with patch.object(
            commands,
            "extract_pending_readings_with_edge",
            return_value=self.extraction_report(),
        ), patch.object(commands, "export_course") as export:
            self.run_app(["2", "1", "2", "1", "y", "3", "5", "4"])

        export.assert_called_once_with(
            self.course_directory,
            format="both",
        )

    def test_export_action_reuses_course_exporter_and_selected_format(self):
        with patch.object(commands, "export_course") as export:
            output = self.run_app(["2", "1", "3", "3", "5", "4"])

        export.assert_called_once_with(
            self.course_directory,
            format="both",
        )
        self.assertIn("Output Format", output)
        self.assertIn("Export report", output)

    def test_direct_single_lesson_extraction_remains_accessible(self):
        with patch.object(commands, "start_url_extraction") as direct:
            output = self.run_app(["2", "1", "2", "2", "5", "4"])

        direct.assert_called_once_with()
        self.assertIn("Direct single-lesson URL extraction", output)

    def test_extraction_report_reads_current_manifest_statuses(self):
        output = self.run_app(["2", "1", "4", "5", "4"])

        self.assertIn("Extraction Report", output)
        self.assertIn("Reading lessons: 3", output)
        self.assertIn("Extracted: 1", output)
        self.assertIn("Pending: 1", output)
        self.assertIn("Failed status recorded: 1", output)
        self.assertIn("manifest currently retains pending status", output)


if __name__ == "__main__":
    unittest.main()
