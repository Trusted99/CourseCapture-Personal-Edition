import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.organizer import course_manager


class CourseManifestTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def manifest(self):
        return {
            "course_title": "Course Example",
            "course_id": "course-example",
            "course_url": "https://www.coursera.org/learn/course-example",
            "modules": [
                {
                    "module_title": "Module 1",
                    "module_order": 1,
                    "items": [
                        {
                            "title": "Reading",
                            "type": "reading",
                            "url": "https://www.coursera.org/learn/course-example/reading/1",
                            "status": "pending",
                            "item_order": 1,
                        }
                    ],
                }
            ],
        }

    def test_manifest_is_saved_in_existing_course_directory_and_status_is_resumable(self):
        with patch.object(
            course_manager,
            "get_project_path",
            side_effect=lambda *parts: self.root.joinpath(*parts),
        ):
            path = course_manager.save_course_manifest(self.manifest())
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["modules"][0]["items"][0]["status"] = "extracted"
            path.write_text(json.dumps(saved), encoding="utf-8")

            updated = self.manifest()
            updated["modules"][0]["items"][0]["title"] = "Updated title"
            updated_path = course_manager.save_course_manifest(updated)

        self.assertEqual(path, updated_path)
        self.assertEqual(path.name, "manifest.json")
        self.assertEqual(path.parent.name, "course-example")
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["modules"][0]["items"][0]["status"], "extracted")
        self.assertEqual(saved["modules"][0]["items"][0]["title"], "Updated title")
        self.assertEqual(len(list(path.parent.parent.iterdir())), 1)

    def test_malformed_existing_manifest_is_not_silently_overwritten(self):
        course_directory = self.root / "data" / "courses" / "course-example"
        course_directory.mkdir(parents=True)
        (course_directory / "manifest.json").write_text(
            "{not json",
            encoding="utf-8",
        )
        with (
            patch.object(
                course_manager,
                "get_project_path",
                side_effect=lambda *parts: self.root.joinpath(*parts),
            ),
            self.assertRaises(json.JSONDecodeError),
        ):
            course_manager.save_course_manifest(self.manifest())
        self.assertEqual(
            (course_directory / "manifest.json").read_text(encoding="utf-8"),
            "{not json",
        )


if __name__ == "__main__":
    unittest.main()
