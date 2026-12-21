
import json
import re

from pathlib import Path
from app.core.config import get_project_path


def create_slug(text):
    """Convert a name into a safe folder or filename."""

    text = text.lower().strip()

    text = re.sub(r"[^a-z0-9]+", "-", text)

    return text.strip("-") or "untitled"


def get_course_directory(course_name):

    course_slug = create_slug(course_name)

    course_directory = get_project_path(
        "data",
        "courses",
        course_slug
    )

    course_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    return course_directory


def save_lesson(course_name, lesson):

    course_directory = get_course_directory(
        course_name
    )

    lessons_directory = course_directory / "lessons"

    lessons_directory.mkdir(
        parents=True,
        exist_ok=True
    )

    content_hash = lesson["content_hash"]

    # Check for previously saved identical content.
    for existing_file in lessons_directory.glob("*.json"):

        try:
            with open(
                existing_file,
                "r",
                encoding="utf-8"
            ) as file:

                existing_lesson = json.load(file)

            if existing_lesson.get("content_hash") == content_hash:

                return {
                    "status": "duplicate",
                    "path": str(existing_file)
                }

        except (json.JSONDecodeError, OSError):
            continue

    lesson_slug = create_slug(lesson["title"])

    filename = (
        f"{lesson_slug}_{content_hash[:10]}.json"
    )

    file_path = lessons_directory / filename

    with open(
        file_path,
        "w",
        encoding="utf-8"
    ) as file:

        json.dump(
            lesson,
            file,
            indent=4,
            ensure_ascii=False
        )

    return {
        "status": "saved",
        "path": str(file_path)
    }
