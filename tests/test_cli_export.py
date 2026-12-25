import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from rich.console import Console

from app.cli import commands
from app.exporter.export_manager import ExportResult
from app.workflow.course_workflow import CourseWorkflowResult

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None


class CliExportTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.courses_directory = self.root / "courses"
        self.course_directory = self.courses_directory / "physics-basics"
        self.lessons_directory = self.course_directory / "lessons"
        self.courses_directory.mkdir()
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
        console_patcher = patch.object(commands, "console", console)
        console_patcher.start()
        self.addCleanup(console_patcher.stop)
        return console

    def write_lesson(self, filename="optics.json", title="Optics"):
        path = self.lessons_directory / filename
        self.lessons_directory.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "title": title,
                    "blocks": [{"type": "paragraph", "text": "Study content."}],
                }
            ),
            encoding="utf-8",
        )
        return path

    def result(
        self,
        requested_format="word",
        successful_paths=None,
        failed_formats=None,
        warnings=(),
        target="course",
        lesson_name=None,
    ):
        return ExportResult(
            target=target,
            course_name="physics-basics",
            lesson_name=lesson_name,
            requested_format=requested_format,
            successful_paths=successful_paths or {},
            failed_formats=failed_formats or {},
            warnings=warnings,
        )

    def run_app(self, choices):
        console = self.install_console()
        with patch.object(console, "input", side_effect=choices), patch.object(
            commands,
            "get_project_path",
            return_value=self.courses_directory,
        ):
            commands.run_application()
        return self.output.getvalue()

    def test_export_notes_main_menu_lists_courses_and_reports_success(self):
        self.write_lesson()
        output_path = self.course_directory / "exports" / "physics-basics.docx"
        result = self.result(
            successful_paths={"word": output_path},
            target="course",
        )

        with (
            patch.object(commands, "export_course", return_value=result) as export,
            patch.object(commands, "run_course_workflow") as workflow,
            patch.object(commands, "extract_pending_readings_with_edge") as extract,
            patch.object(commands, "discover_and_save_course_manifest") as discover,
        ):
            output = self.run_app(["3", "1", "2", "1", "5"])

        export.assert_called_once_with(self.course_directory, format="word")
        workflow.assert_not_called()
        extract.assert_not_called()
        discover.assert_not_called()
        self.assertIn("Available Courses", output)
        self.assertIn("Physics Basics", output)
        self.assertIn("Export report", output)
        self.assertIn(str(output_path), output)
        self.assertIn("Requested format: Microsoft Word (.docx)", output)

    def test_no_available_courses_returns_to_main_menu(self):
        output = self.run_app(["3", "5"])

        self.assertIn("No courses with saved lessons", output)
        self.assertIn("Main Menu", output)

    def test_new_course_menu_dispatches_reading_first_discovery(self):
        with patch.object(commands, "start_reading_first_discovery") as discovery:
            output = self.run_app(["1", "3", "5"])

        discovery.assert_called_once_with()
        self.assertIn("Reading-First Course Discovery", output)

    def test_new_course_menu_dispatches_bulk_reading_extraction(self):
        with patch.object(
            commands,
            "start_bulk_reading_extraction",
        ) as extract_readings:
            output = self.run_app(["1", "4", "5"])

        extract_readings.assert_called_once_with()
        self.assertIn("Bulk Reading Extraction", output)

    def test_main_menu_dispatches_new_and_resume_course_workflows(self):
        with (
            patch.object(commands, "start_course_workflow") as new_workflow,
            patch.object(
                commands,
                "start_resume_course_workflow",
            ) as resume_workflow,
        ):
            output = self.run_app(["6", "7", "5"])

        new_workflow.assert_called_once_with()
        resume_workflow.assert_called_once_with()
        self.assertIn("New Course Workflow", output)
        self.assertIn("Resume Course Workflow", output)

    def test_course_workflow_summary_reports_counts_and_document_paths(self):
        console = self.install_console()
        result = CourseWorkflowResult(
            operation="new",
            manifest_path=self.course_directory / "manifest.json",
            manifest={
                "course_title": "Course Example",
                "modules": [],
            },
            extraction_report={
                "total_readings": 4,
                "successful_extractions": [{}],
                "reused_saved_lessons": [{}],
                "already_extracted": [{}],
                "failures": [{}],
                "pending": [{}],
                "non_reading_statuses": [
                    {"type": "video", "status": "skipped", "count": 2},
                    {
                        "type": "assignment",
                        "status": "not_extracted",
                        "count": 1,
                    },
                ],
                "paused_for_authentication": False,
            },
            extraction_error="",
            export_result=self.result(
                requested_format="both",
                successful_paths={
                    "word": self.course_directory / "exports" / "course.docx",
                    "pdf": self.course_directory / "exports" / "course.pdf",
                },
            ),
        )

        commands._display_course_workflow_report(result)
        output = self.output.getvalue()

        self.assertIn("Reading lessons discovered: 4", output)
        self.assertIn("Newly extracted this run: 1", output)
        self.assertIn("Reused saved lessons: 1", output)
        self.assertIn("Already extracted before this run: 1", output)
        self.assertIn("Failed Reading lessons: 1", output)
        self.assertIn("Non-Reading items skipped: 3", output)
        self.assertIn("Reading lessons still pending: 1", output)
        self.assertIn("course.docx", output)
        self.assertIn("course.pdf", output)

    def test_bulk_reading_cli_reports_progress_failures_and_pending_items(self):
        console = self.install_console()
        report = {
            "course_title": "Course Example",
            "total_readings": 3,
            "pending_at_start": 2,
            "successful_extractions": [],
            "reused_saved_lessons": [],
            "already_extracted": [],
            "failures": [
                {
                    "module_title": "Module 1",
                    "lesson_title": "Failed Reading",
                    "error": "Page timed out",
                }
            ],
            "paused_for_authentication": True,
            "authentication_message": "Sign in again in Edge.",
            "pending": [
                {
                    "module_title": "Module 1",
                    "lesson_title": "Failed Reading",
                },
                {
                    "module_title": "Module 2",
                    "lesson_title": "Not Attempted",
                },
            ],
            "non_reading_statuses": [
                {"type": "video", "status": "skipped", "count": 3}
            ],
        }

        def run_bulk(manifest_path, progress_callback):
            progress_callback(
                {
                    "event": "processing",
                    "position": 1,
                    "total": 2,
                    "item": {
                        "module_title": "Module 1",
                        "lesson_title": "Failed Reading",
                    },
                }
            )
            return report

        with patch.object(
            commands,
            "extract_pending_readings_with_edge",
            side_effect=run_bulk,
        ) as extract_readings:
            commands.start_bulk_reading_extraction(self.root / "manifest.json")

        extract_readings.assert_called_once()
        output = self.output.getvalue()
        self.assertIn("Progress 1/2: Module 1 — Failed Reading", output)
        self.assertIn("BULK READING EXTRACTION PAUSED", output)
        self.assertIn("Failed Reading lessons", output)
        self.assertIn("Not Attempted", output)
        self.assertIn("video", output)
        self.assertIn("skipped", output)
        self.assertIn(
            "Sign in to Coursera in the existing Edge session",
            output,
        )

    def test_bulk_reading_cli_selects_a_saved_manifest_without_lesson_files(self):
        manifest_path = self.course_directory / "manifest.json"
        self.course_directory.mkdir(parents=True)
        manifest_path.write_text("{}", encoding="utf-8")
        self.install_console()
        report = {
            "course_title": "Course Example",
            "total_readings": 0,
            "pending_at_start": 0,
            "successful_extractions": [],
            "reused_saved_lessons": [],
            "already_extracted": [],
            "failures": [],
            "paused_for_authentication": False,
            "pending": [],
            "non_reading_statuses": [],
        }

        with (
            patch.object(commands.console, "input", return_value="1"),
            patch.object(
                commands,
                "get_project_path",
                return_value=self.courses_directory,
            ),
            patch.object(
                commands,
                "extract_pending_readings_with_edge",
                return_value=report,
            ) as extract_readings,
        ):
            commands.start_bulk_reading_extraction()

        extract_readings.assert_called_once_with(
            manifest_path,
            progress_callback=commands._display_bulk_reading_progress,
        )

    def test_individual_lesson_export_supports_each_format_and_skips_malformed(self):
        lesson_path = self.write_lesson()
        (self.lessons_directory / "broken.json").write_text(
            "{not valid json",
            encoding="utf-8",
        )

        for choice, expected_format in (("1", "word"), ("2", "pdf"), ("3", "both")):
            with self.subTest(format=expected_format):
                result = self.result(
                    requested_format=expected_format,
                    successful_paths={
                        "word": self.course_directory / "exports" / "lesson.docx"
                    },
                    target="lesson",
                    lesson_name="Optics",
                )
                with patch.object(
                    commands,
                    "export_lesson",
                    return_value=result,
                ) as export:
                    output = self.run_app(["3", "1", "1", "1", choice, "5"])

                export.assert_called_once_with(
                    self.course_directory,
                    lesson_path,
                    format=expected_format,
                )
                self.assertIn("Optics", output)
                self.assertIn("broken.json", output)
                lesson_listing = output.split("Available Lessons", 1)[1].split(
                    "Output Format",
                    1,
                )[0]
                self.assertNotIn("broken.json", lesson_listing)

    def test_course_export_supports_each_format(self):
        self.write_lesson()

        for choice, expected_format in (("1", "word"), ("2", "pdf"), ("3", "both")):
            with self.subTest(format=expected_format):
                result = self.result(
                    requested_format=expected_format,
                    successful_paths={"pdf": self.course_directory / "exports" / "course.pdf"},
                )
                with patch.object(
                    commands,
                    "export_course",
                    return_value=result,
                ) as export:
                    self.run_app(["3", "1", "2", choice, "5"])

                export.assert_called_once_with(
                    self.course_directory,
                    format=expected_format,
                )

    def test_invalid_choices_at_each_menu_are_retried(self):
        self.write_lesson()
        result = self.result(successful_paths={"word": self.root / "out.docx"})

        with patch.object(commands, "export_course", return_value=result):
            output = self.run_app(
                ["x", "3", "x", "1", "x", "2", "x", "1", "x", "5"]
            )

        self.assertGreaterEqual(output.count("Invalid option"), 5)
        self.assertIn("Export report", output)

    def test_back_navigation_returns_to_previous_menus(self):
        self.write_lesson()
        result = self.result(successful_paths={"word": self.root / "out.docx"})
        with patch.object(commands, "export_course", return_value=result) as export:
            output = self.run_app(
                ["3", "1", "0", "1", "1", "0", "2", "0", "2", "1", "5"]
            )

        export.assert_called_once_with(self.course_directory, format="word")
        self.assertIn("Export Scope", output)
        self.assertIn("Output Format", output)

    def test_backing_out_of_lesson_selection_does_not_export_course(self):
        self.write_lesson()
        with patch.object(commands, "export_course") as export_course, patch.object(
            commands,
            "export_lesson",
        ) as export_lesson:
            output = self.run_app(
                ["3", "1", "1", "1", "0", "0", "0", "0", "5"]
            )

        export_course.assert_not_called()
        export_lesson.assert_not_called()
        self.assertIn("Thank you for using Course Extractor", output)

    def test_main_menu_exit_is_available_from_scope_and_format_menus(self):
        self.write_lesson()
        output = self.run_app(["3", "1", "1", "m", "3", "1", "2", "m", "5"])

        self.assertIn("Thank you for using Course Extractor", output)
        self.assertNotIn("Export report", output)

    def test_empty_lesson_directory_is_handled_without_export(self):
        self.lessons_directory.mkdir(parents=True)
        with patch.object(commands, "export_course") as export:
            output = self.run_app(["3", "1", "1", "2", "1", "5"])

        export.assert_called_once_with(self.course_directory, format="word")
        self.assertIn("No valid lessons are available", output)

    def test_malformed_only_lessons_are_not_selectable(self):
        self.lessons_directory.mkdir(parents=True)
        (self.lessons_directory / "broken.json").write_text(
            "{not valid json",
            encoding="utf-8",
        )
        output = self.run_app(["3", "1", "1", "1", "2", "1", "5"])

        self.assertIn("No valid lessons are available", output)
        self.assertIn("broken.json", output)
        self.assertNotIn("Available Lessons", output)

    def test_partial_export_reports_success_and_format_failure(self):
        self.write_lesson()
        result = self.result(
            requested_format="both",
            successful_paths={"word": self.root / "saved.docx"},
            failed_formats={"pdf": "RuntimeError: PDF backend unavailable"},
            target="lesson",
            lesson_name="Optics",
        )

        with patch.object(commands, "export_lesson", return_value=result):
            output = self.run_app(["3", "1", "1", "1", "3", "5"])

        self.assertIn(str(self.root / "saved.docx"), output)
        self.assertIn("PDF (.pdf): RuntimeError: PDF backend unavailable", output)

    def test_missing_lesson_after_selection_reports_manager_failure(self):
        self.write_lesson()
        result = self.result(
            failed_formats={"word": "ValueError: Lesson was not found"},
            target="lesson",
            lesson_name="Optics",
        )

        with patch.object(commands, "export_lesson", return_value=result):
            output = self.run_app(["3", "1", "1", "1", "1", "5"])

        self.assertIn("No files were generated", output)
        self.assertIn("Lesson was not found", output)

    def test_complete_export_failure_reports_reasons_and_warnings(self):
        self.write_lesson()
        result = self.result(
            requested_format="both",
            failed_formats={
                "word": "OSError: Word failed",
                "pdf": "OSError: PDF failed",
            },
            warnings=("Skipped malformed lesson: broken.json",),
        )

        with patch.object(commands, "export_course", return_value=result):
            output = self.run_app(["3", "1", "2", "3", "5"])

        self.assertIn("No files were generated", output)
        self.assertIn("Word failed", output)
        self.assertIn("PDF failed", output)
        self.assertIn("Skipped malformed lesson: broken.json", output)

    def test_real_cli_exports_each_scope_and_format_without_overwriting(self):
        self.write_lesson()
        (self.lessons_directory / "broken.json").write_text(
            "{not valid json",
            encoding="utf-8",
        )
        lesson_output_directory = self.course_directory / "exports" / "lessons"
        course_output_directory = self.course_directory / "exports"
        lesson_output_directory.mkdir(parents=True)
        course_output_directory.mkdir(parents=True, exist_ok=True)
        existing_lesson_word = lesson_output_directory / "optics.docx"
        existing_course_word = course_output_directory / "physics-basics.docx"
        existing_lesson_word.write_bytes(b"keep lesson export")
        existing_course_word.write_bytes(b"keep course export")

        workflows = (
            ("lesson", "1", lesson_output_directory),
            ("course", "2", course_output_directory),
        )
        for scope, scope_choice, output_directory in workflows:
            for format_choice, requested_format in (
                ("1", "word"),
                ("2", "pdf"),
                ("3", "both"),
            ):
                with self.subTest(scope=scope, format=requested_format):
                    output = self.run_app(
                        [
                            "3",
                            "1",
                            scope_choice,
                            "1",
                            format_choice,
                            "5",
                        ]
                        if scope == "lesson"
                        else ["3", "1", scope_choice, format_choice, "5"]
                    )
                    self.assertIn("Export report", output)
                    self.assertIn("broken.json", output)

        self.assertEqual(existing_lesson_word.read_bytes(), b"keep lesson export")
        self.assertEqual(existing_course_word.read_bytes(), b"keep course export")
        for directory, original_word_name in (
            (lesson_output_directory, "optics.docx"),
            (course_output_directory, "physics-basics.docx"),
        ):
            generated_words = [
                path for path in directory.glob("*.docx")
                if path.name != original_word_name
            ]
            generated_pdfs = list(directory.glob("*.pdf"))
            self.assertEqual(len(generated_words), 2)
            self.assertEqual(len(generated_pdfs), 2)
            for path in generated_words:
                document = Document(path)
                self.assertTrue(
                    any("Study content." in paragraph.text
                        for paragraph in document.paragraphs)
                )
            for path in generated_pdfs:
                self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
                if PdfReader is not None:
                    self.assertTrue(PdfReader(str(path)).pages)


if __name__ == "__main__":
    unittest.main()
