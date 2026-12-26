import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.exporter.export_manager import ExportResult
from app.extractor.course_discovery import CourseDiscoveryError
from app.extractor.reading_pilot import ReadingPilotError
from app.workflow import course_workflow


class CourseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.course_directory = Path(self.temporary_directory.name) / "course"
        self.course_directory.mkdir()
        self.manifest_path = self.course_directory / "manifest.json"
        self.manifest = {
            "course_title": "Workflow Course",
            "course_url": "https://www.coursera.org/learn/workflow-course",
            "modules": [
                {
                    "module_title": "Module 1",
                    "module_order": 1,
                    "items": [
                        {
                            "title": "Reading One",
                            "type": "reading",
                            "url": (
                                "https://www.coursera.org/learn/"
                                "workflow-course/supplement/one"
                            ),
                            "status": "pending",
                            "item_order": 1,
                        },
                        {
                            "title": "Video One",
                            "type": "video",
                            "url": (
                                "https://www.coursera.org/learn/"
                                "workflow-course/lecture/one"
                            ),
                            "status": "skipped",
                            "item_order": 2,
                        },
                    ],
                }
            ],
        }
        self.manifest_path.write_text(
            json.dumps(self.manifest),
            encoding="utf-8",
        )
        self.export_result = ExportResult(
            target="course",
            course_name="Workflow Course",
            lesson_name=None,
            requested_format="both",
            successful_paths={
                "word": self.course_directory / "exports" / "course.docx",
                "pdf": self.course_directory / "exports" / "course.pdf",
            },
            failed_formats={},
        )

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_new_workflow_orders_discovery_extraction_then_both_exports(self):
        operations = []

        def discover(url):
            operations.append(("discover", url))
            return self.manifest

        def save(manifest):
            operations.append(("save", manifest["course_title"]))
            self.manifest_path.write_text(
                json.dumps(manifest),
                encoding="utf-8",
            )
            return self.manifest_path

        def extract(path, progress_callback):
            operations.append(("extract", Path(path)))
            progress_callback({"event": "started", "total": 1})
            return {
                "course_title": "Workflow Course",
                "total_readings": 1,
                "successful_extractions": [{"lesson_title": "Reading One"}],
                "reused_saved_lessons": [],
                "already_extracted": [],
                "failures": [],
                "pending": [],
                "non_reading_statuses": [
                    {"type": "video", "status": "skipped", "count": 1}
                ],
                "paused_for_authentication": False,
            }

        def export(directory, format):
            operations.append(("export", Path(directory), format))
            return self.export_result

        progress_events = []
        with (
            patch.object(
                course_workflow,
                "discover_course_with_edge",
                side_effect=discover,
            ),
            patch.object(
                course_workflow,
                "save_course_manifest",
                side_effect=save,
            ),
            patch.object(
                course_workflow,
                "extract_pending_readings_with_edge",
                side_effect=extract,
            ),
            patch.object(
                course_workflow,
                "export_course",
                side_effect=export,
            ),
        ):
            result = course_workflow.run_course_workflow(
                "https://www.coursera.org/learn/workflow-course",
                progress_callback=progress_events.append,
            )

        self.assertEqual(
            [operation[0] for operation in operations],
            ["discover", "save", "extract", "export"],
        )
        self.assertEqual(operations[-1], ("export", self.course_directory, "both"))
        self.assertEqual(result.operation, "new")
        self.assertEqual(result.manifest_path, self.manifest_path)
        self.assertTrue(result.export_result.success)
        self.assertIn(
            {"event": "stage", "stage": "discovery"},
            progress_events,
        )
        self.assertIn(
            {"event": "stage", "stage": "export", "course_title": "Workflow Course"},
            progress_events,
        )

    def test_invalid_course_url_does_not_discover_or_save(self):
        with (
            patch.object(course_workflow, "discover_course_with_edge") as discover,
            patch.object(course_workflow, "save_course_manifest") as save,
        ):
            with self.assertRaises(CourseDiscoveryError):
                course_workflow.run_course_workflow(
                    "https://example.org/course"
                )

        discover.assert_not_called()
        save.assert_not_called()

    def test_discovery_saves_supplied_course_name_and_platform(self):
        discovered_manifest = json.loads(json.dumps(self.manifest))
        saved_manifests = []

        def save(manifest):
            saved_manifests.append(json.loads(json.dumps(manifest)))
            return self.manifest_path

        with (
            patch.object(
                course_workflow,
                "discover_course_with_edge",
                return_value=discovered_manifest,
            ) as discover,
            patch.object(
                course_workflow,
                "save_course_manifest",
                side_effect=save,
            ),
        ):
            manifest, manifest_path = (
                course_workflow.discover_and_save_course_manifest(
                    self.manifest["course_url"],
                    course_name="Operating Systems",
                    platform_name="Coursera",
                    require_existing_browser=True,
                )
            )

        discover.assert_called_once_with(
            self.manifest["course_url"],
            require_existing_browser=True,
        )
        self.assertEqual(manifest["course_title"], "Operating Systems")
        self.assertEqual(manifest["platform"], "Coursera")
        self.assertEqual(
            saved_manifests[0]["course_title"],
            "Operating Systems",
        )
        self.assertEqual(manifest_path, self.manifest_path)

    def test_empty_discovery_outline_is_not_saved(self):
        empty_manifest = {
            "course_title": "Empty Course",
            "modules": [],
        }
        with (
            patch.object(
                course_workflow,
                "discover_course_with_edge",
                return_value=empty_manifest,
            ),
            patch.object(course_workflow, "save_course_manifest") as save,
        ):
            with self.assertRaisesRegex(CourseDiscoveryError, "empty outline"):
                course_workflow.run_course_workflow(
                    "https://www.coursera.org/learn/workflow-course"
                )

        save.assert_not_called()

    def test_resume_skips_discovery_and_exports_after_pending_extraction(self):
        with (
            patch.object(course_workflow, "discover_course_with_edge") as discover,
            patch.object(course_workflow, "save_course_manifest") as save,
            patch.object(
                course_workflow,
                "extract_pending_readings_with_edge",
                return_value={
                    "total_readings": 1,
                    "successful_extractions": [],
                    "reused_saved_lessons": [],
                    "already_extracted": [],
                    "failures": [],
                    "pending": [],
                    "non_reading_statuses": [],
                    "paused_for_authentication": False,
                },
            ) as extract,
            patch.object(
                course_workflow,
                "export_course",
                return_value=self.export_result,
            ) as export,
        ):
            result = course_workflow.resume_course_workflow(
                self.manifest_path
            )

        discover.assert_not_called()
        save.assert_not_called()
        extract.assert_called_once()
        export.assert_called_once_with(self.course_directory, format="both")
        self.assertEqual(result.operation, "resume")

    def test_extraction_start_error_is_reported_but_existing_readings_export(self):
        with (
            patch.object(
                course_workflow,
                "extract_pending_readings_with_edge",
                side_effect=ReadingPilotError(
                    "Microsoft Edge is unavailable."
                ),
            ),
            patch.object(
                course_workflow,
                "export_course",
                return_value=self.export_result,
            ) as export,
        ):
            result = course_workflow.resume_course_workflow(
                self.manifest_path
            )

        self.assertIn("Edge is unavailable", result.extraction_error)
        self.assertTrue(result.export_result.success)
        export.assert_called_once_with(self.course_directory, format="both")

    def test_authentication_pause_from_bulk_report_is_preserved_for_cli(self):
        report = {
            "total_readings": 1,
            "successful_extractions": [],
            "reused_saved_lessons": [],
            "already_extracted": [],
            "failures": [{"lesson_title": "Reading One"}],
            "pending": [{"lesson_title": "Reading One"}],
            "non_reading_statuses": [],
            "paused_for_authentication": True,
            "authentication_message": "Sign in again in Edge.",
        }
        events = []
        with (
            patch.object(
                course_workflow,
                "extract_pending_readings_with_edge",
                side_effect=lambda _path, progress_callback: (
                    progress_callback(
                        {
                            "event": "authentication_expired",
                            "item": {"lesson_title": "Reading One"},
                        }
                    ),
                    report,
                )[1],
            ),
            patch.object(
                course_workflow,
                "export_course",
                return_value=self.export_result,
            ),
        ):
            result = course_workflow.resume_course_workflow(
                self.manifest_path,
                progress_callback=events.append,
            )

        self.assertTrue(
            result.extraction_report["paused_for_authentication"]
        )
        self.assertIn(
            {"event": "authentication_expired", "item": {"lesson_title": "Reading One"}},
            events,
        )


if __name__ == "__main__":
    unittest.main()
