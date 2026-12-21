import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.extractor.image_assets import (
    ImageDownloadError,
    download_lesson_images,
    fetch_authenticated_image,
    fetch_public_image,
)
from app.extractor.lesson_schema import build_lesson
from app.organizer.course_manager import save_lesson


def image_block(source_url, alt_text="Lesson figure"):
    return {
        "type": "image",
        "text": alt_text,
        "data": {"src": source_url} if source_url else None,
        "source_url": source_url,
        "alt_text": alt_text,
        "alt": alt_text,
        "caption": None,
        "local_path": None,
        "dimensions": None,
    }


class ImageAssetTests(unittest.TestCase):
    def test_public_fetcher_streams_through_requests(self):
        response = Mock(
            headers={"Content-Type": "image/png"},
            url="https://cdn.example.test/diagram.png",
        )
        response.iter_content.return_value = [b"PNG ", b"payload"]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)

        with patch(
            "app.extractor.image_assets.requests.get",
            return_value=response,
        ) as request:
            result = fetch_public_image(
                "https://cdn.example.test/diagram.png"
            )

        self.assertEqual(
            result,
            (
                b"PNG payload",
                "image/png",
                "https://cdn.example.test/diagram.png",
            ),
        )
        request.assert_called_once()
        self.assertTrue(request.call_args.kwargs["stream"])

    def test_downloads_to_course_relative_lesson_asset_path(self):
        lesson = {
            "title": "Introduction",
            "blocks": [
                image_block("https://cdn.example.test/diagrams/system.png")
            ],
        }
        payload = b"PNG image payload"

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            asset_directory = course_directory / "assets" / "introduction"

            errors = download_lesson_images(
                lesson,
                course_directory,
                asset_directory,
                lambda url: (payload, "image/png", url),
            )

            block = lesson["blocks"][0]
            asset_path = course_directory / block["local_path"]

            self.assertEqual(errors, [])
            self.assertTrue(block["local_path"].startswith("assets/"))
            self.assertEqual(asset_path.read_bytes(), payload)
            self.assertEqual(
                block["source_url"],
                "https://cdn.example.test/diagrams/system.png",
            )

    def test_duplicate_urls_are_downloaded_once_and_share_the_asset(self):
        source_url = "https://cdn.example.test/shared/figure.webp"
        lesson = {
            "title": "Lesson",
            "blocks": [
                image_block(source_url, "First reference"),
                image_block(source_url, "Second reference"),
            ],
        }
        fetcher = Mock(
            return_value=(b"WEBP payload", "image/webp", source_url)
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            errors = download_lesson_images(
                lesson,
                course_directory,
                course_directory / "assets" / "lesson",
                fetcher,
            )

        self.assertEqual(errors, [])
        self.assertEqual(fetcher.call_count, 1)
        self.assertEqual(
            lesson["blocks"][0]["local_path"],
            lesson["blocks"][1]["local_path"],
        )

    def test_failed_or_unsupported_images_do_not_block_other_downloads(self):
        valid_url = "https://cdn.example.test/valid.png"
        lesson = {
            "title": "Lesson",
            "blocks": [
                image_block("https://cdn.example.test/failing.png"),
                image_block("https://cdn.example.test/unknown.unknown"),
                image_block(None, "Image with no source"),
                image_block(valid_url),
            ],
        }

        def fetcher(source_url):
            if source_url.endswith("failing.png"):
                raise ImageDownloadError("request failed")
            if source_url.endswith("unknown.unknown"):
                return b"not an image", "application/octet-stream", source_url
            return b"PNG payload", "image/png", source_url

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            errors = download_lesson_images(
                lesson,
                course_directory,
                course_directory / "assets" / "lesson",
                fetcher,
            )

        self.assertEqual(len(errors), 3)
        self.assertIsNone(lesson["blocks"][0]["local_path"])
        self.assertIsNone(lesson["blocks"][1]["local_path"])
        self.assertIsNone(lesson["blocks"][2]["local_path"])
        self.assertTrue(lesson["blocks"][3]["local_path"])

    def test_authenticated_fetcher_uses_the_existing_context_request(self):
        source_url = "https://secure.example.test/image.png"
        response = Mock(
            ok=True,
            status=200,
            headers={"content-type": "image/png"},
            url=source_url,
        )
        response.body.return_value = b"authenticated image"
        context = Mock()
        context.request.get.return_value = response

        result = fetch_authenticated_image(
            context,
            source_url,
            "https://secure.example.test/lesson",
        )

        self.assertEqual(
            result,
            (b"authenticated image", "image/png", source_url),
        )
        context.request.get.assert_called_once_with(
            source_url,
            headers={"Referer": "https://secure.example.test/lesson"},
            timeout=30000,
        )
        response.dispose.assert_called_once_with()

    def test_save_lesson_persists_asset_path_and_skips_duplicate_download(self):
        lesson = build_lesson(
            "Introduction",
            "https://example.test/lesson",
            [
                {
                    "type": "image",
                    "text": "Overview",
                    "source_url": "https://cdn.example.test/overview.png",
                    "alt_text": "Course overview",
                    "caption": "Overview diagram",
                }
            ],
            "direct_url",
        )
        fetcher = Mock(
            return_value=(
                b"PNG image",
                "image/png",
                "https://cdn.example.test/overview.png",
            )
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                saved = save_lesson(
                    "Course",
                    lesson,
                    image_fetcher=fetcher,
                )
                duplicate = save_lesson(
                    "Course",
                    lesson,
                    image_fetcher=Mock(
                        side_effect=AssertionError("duplicate was fetched")
                    ),
                )

            saved_lesson = json.loads(
                Path(saved["path"]).read_text(encoding="utf-8")
            )
            saved_asset_exists = (
                course_directory
                / saved_lesson["blocks"][0]["local_path"]
            ).is_file()

        self.assertEqual(saved["status"], "saved")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(fetcher.call_count, 1)
        self.assertTrue(saved_asset_exists)

    def test_lesson_is_saved_when_an_image_download_fails(self):
        lesson = build_lesson(
            "Lesson",
            "https://example.test/lesson",
            [
                {
                    "type": "image",
                    "text": "Course diagram",
                    "source_url": "https://cdn.example.test/failing.png",
                    "alt_text": "Course diagram",
                },
                {"type": "paragraph", "text": "Lesson text."},
            ],
            "direct_url",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            course_directory = Path(temporary_directory)
            with patch(
                "app.organizer.course_manager.get_course_directory",
                return_value=course_directory,
            ):
                result = save_lesson(
                    "Course",
                    lesson,
                    image_fetcher=Mock(
                        side_effect=ImageDownloadError("request failed")
                    ),
                )
            saved_file_exists = Path(result["path"]).is_file()

        self.assertEqual(result["status"], "saved")
        self.assertEqual(len(result["image_errors"]), 1)
        self.assertTrue(saved_file_exists)


if __name__ == "__main__":
    unittest.main()
