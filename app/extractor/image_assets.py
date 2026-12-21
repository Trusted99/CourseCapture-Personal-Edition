import hashlib
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from playwright.sync_api import Error as PlaywrightError

MAX_IMAGE_SIZE = 15 * 1024 * 1024

IMAGE_MIME_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/tiff": ".tif",
    "image/svg+xml": ".svg",
    "image/avif": ".avif",
}

SUPPORTED_EXTENSIONS = set(IMAGE_MIME_TYPES.values()) | {".jpeg"}


class ImageDownloadError(Exception):
    """Raised when an image cannot be retrieved or stored."""


def _is_http_url(url):
    if not isinstance(url, str) or any(char.isspace() for char in url):
        return False

    try:
        parsed = urlparse(url)
    except ValueError:
        return False

    return (
        parsed.scheme in ("http", "https")
        and bool(parsed.netloc)
        and not parsed.username
        and not parsed.password
    )


def _check_declared_size(headers):
    content_length = headers.get("content-length")

    if content_length:
        try:
            size = int(content_length)
        except ValueError:
            return

        if size > MAX_IMAGE_SIZE:
            raise ImageDownloadError("Image exceeds the size limit.")


def fetch_public_image(source_url):
    """Fetch a public image with a bounded streamed response."""

    if not _is_http_url(source_url):
        raise ImageDownloadError("Image URL must use HTTP or HTTPS.")

    try:
        with requests.get(
            source_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/120 Safari/537.36"
                )
            },
            timeout=30,
            stream=True,
        ) as response:
            response.raise_for_status()
            _check_declared_size(response.headers)

            chunks = []
            total_size = 0

            for chunk in response.iter_content(8192):
                total_size += len(chunk)
                if total_size > MAX_IMAGE_SIZE:
                    raise ImageDownloadError("Image exceeds the size limit.")
                chunks.append(chunk)

            return (
                b"".join(chunks),
                response.headers.get("Content-Type", ""),
                response.url,
            )
    except requests.RequestException as error:
        raise ImageDownloadError(str(error)) from error


def fetch_authenticated_image(context, source_url, referer):
    """Fetch an image using the existing authenticated browser context."""

    if not _is_http_url(source_url):
        raise ImageDownloadError("Image URL must use HTTP or HTTPS.")

    try:
        response = context.request.get(
            source_url,
            headers={"Referer": referer},
            timeout=30000,
        )
    except PlaywrightError as error:
        raise ImageDownloadError(str(error)) from error

    try:
        if not response.ok:
            raise ImageDownloadError(
                f"Image request returned HTTP {response.status}."
            )

        _check_declared_size(response.headers)
        payload = response.body()
        if len(payload) > MAX_IMAGE_SIZE:
            raise ImageDownloadError("Image exceeds the size limit.")

        return (
            payload,
            response.headers.get("content-type", ""),
            response.url,
        )
    except PlaywrightError as error:
        raise ImageDownloadError(str(error)) from error
    finally:
        try:
            response.dispose()
        except PlaywrightError as error:
            raise ImageDownloadError(
                f"Unable to release image response: {error}"
            ) from error


def _image_extension(content_type, source_url):
    media_type = content_type.split(";", 1)[0].strip().lower()

    if media_type in IMAGE_MIME_TYPES:
        return IMAGE_MIME_TYPES[media_type]

    if media_type.startswith("image/"):
        raise ImageDownloadError(
            f"Unsupported image format: {media_type}."
        )

    if media_type not in ("", "application/octet-stream", "binary/octet-stream"):
        raise ImageDownloadError("The response is not an image.")

    extension = Path(unquote(urlparse(source_url).path)).suffix.lower()
    if extension in SUPPORTED_EXTENSIONS:
        return ".jpg" if extension == ".jpeg" else extension

    raise ImageDownloadError("Unsupported or unknown image format.")


def _safe_image_stem(source_url):
    filename = Path(unquote(urlparse(source_url).path)).name
    stem = Path(filename).stem
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("._-")
    return (safe_stem[:48] or "image")


def _write_without_overwriting(directory, source_url, extension, payload):
    directory.mkdir(parents=True, exist_ok=True)
    source_digest = hashlib.sha256(
        source_url.encode("utf-8")
    ).hexdigest()[:12]
    base_name = f"{_safe_image_stem(source_url)}-{source_digest}"

    for suffix in range(1000):
        suffix_text = f"-{suffix}" if suffix else ""
        path = directory / f"{base_name}{suffix_text}{extension}"
        created_path = None

        try:
            with path.open("xb") as image_file:
                created_path = path
                image_file.write(payload)
            return path
        except FileExistsError:
            if path.read_bytes() == payload:
                return path
        except OSError:
            if created_path is not None and created_path.exists():
                created_path.unlink()
            raise

    raise ImageDownloadError("Could not allocate a unique image filename.")


def download_lesson_images(
    lesson,
    course_directory,
    asset_directory,
    image_fetcher,
):
    """Download lesson images and set course-relative paths in their blocks."""

    errors = []
    downloaded_paths = {}

    for block in lesson.get("blocks", []):
        if block.get("type") != "image" or block.get("local_path"):
            continue

        source_url = block.get("source_url")
        label = block.get("alt_text") or source_url or "Image"

        if not source_url:
            errors.append(f"{label}: missing image URL.")
            continue

        if source_url in downloaded_paths:
            block["local_path"] = downloaded_paths[source_url]
            continue

        if not _is_http_url(source_url):
            errors.append(f"{label}: image URL must use HTTP or HTTPS.")
            downloaded_paths[source_url] = None
            continue

        try:
            payload, content_type, response_url = image_fetcher(source_url)
            if not _is_http_url(response_url):
                raise ImageDownloadError(
                    "Image redirect did not use HTTP or HTTPS."
                )
            if not payload:
                raise ImageDownloadError("Image response was empty.")
            if len(payload) > MAX_IMAGE_SIZE:
                raise ImageDownloadError("Image exceeds the size limit.")

            extension = _image_extension(content_type, source_url)
            asset_path = _write_without_overwriting(
                asset_directory,
                source_url,
                extension,
                payload,
            )
            local_path = asset_path.relative_to(
                course_directory
            ).as_posix()
        except (ImageDownloadError, OSError) as error:
            errors.append(f"{label}: {error}")
            downloaded_paths[source_url] = None
            continue

        block["local_path"] = local_path
        downloaded_paths[source_url] = local_path

    return errors
