import unittest
from unittest.mock import patch

from app.cli import commands
from app.extractor import url_session


COURSE_URL = "https://www.coursera.org/learn/course-id"
LESSON_URL = "https://www.coursera.org/learn/course-id/lecture/lesson-id"


class DirectUrlSessionTests(unittest.TestCase):
    def test_course_overview_url_routes_to_discovery_without_extraction(self):
        with (
            patch.object(
                url_session.console,
                "input",
                side_effect=["Course", COURSE_URL],
            ),
            patch.object(url_session.console, "print"),
            patch.object(url_session, "extract_from_url") as extract,
            patch.object(
                commands,
                "start_reading_first_discovery",
            ) as discover,
        ):
            url_session.start_url_extraction()

        discover.assert_called_once_with(COURSE_URL)
        extract.assert_not_called()

    def test_individual_lesson_url_still_uses_direct_extraction(self):
        lesson = {
            "title": "Lesson",
            "url": LESSON_URL,
            "word_count": 1,
            "blocks": [{"type": "paragraph", "text": "Text"}],
        }
        with (
            patch.object(
                url_session.console,
                "input",
                side_effect=["Course", LESSON_URL, "n"],
            ),
            patch.object(url_session.console, "print"),
            patch.object(url_session, "extract_from_url", return_value=lesson) as extract,
            patch.object(commands, "start_reading_first_discovery") as discover,
        ):
            url_session.start_url_extraction()

        extract.assert_called_once_with(LESSON_URL)
        discover.assert_not_called()

    def test_redirect_to_course_overview_routes_without_saving_a_lesson(self):
        lesson = {
            "title": "Course overview",
            "url": COURSE_URL,
            "word_count": 10,
            "blocks": [{"type": "paragraph", "text": "Overview"}],
        }
        with (
            patch.object(
                url_session.console,
                "input",
                side_effect=["Course", "https://example.org/redirect"],
            ),
            patch.object(url_session.console, "print"),
            patch.object(url_session, "extract_from_url", return_value=lesson),
            patch.object(url_session, "save_lesson") as save_lesson,
            patch.object(
                commands,
                "start_reading_first_discovery",
            ) as discover,
        ):
            url_session.start_url_extraction()

        discover.assert_called_once_with(COURSE_URL)
        save_lesson.assert_not_called()


if __name__ == "__main__":
    unittest.main()
