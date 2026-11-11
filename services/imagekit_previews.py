"""Create private, blurred preview images and store them in ImageKit."""

import asyncio
import hashlib
import hmac
import io
import os
import shutil
import subprocess
import time
from collections.abc import Callable

import httpx
from dotenv import load_dotenv
from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError


IMAGEKIT_UPLOAD_URL = "https://upload.imagekit.io/api/v1/files/upload"
IMAGEKIT_URL_ENDPOINT = ""
IMAGEKIT_PREVIEW_FOLDER = "/adult_video_parser/blurred_previews"
MAX_PREVIEW_BYTES = 50_000
MAX_SOURCE_IMAGE_BYTES = 25_000_000
MAX_PREVIEW_DIMENSION = 640
SIGNED_URL_TTL_SECONDS = 10 * 365 * 24 * 60 * 60
DOWNLOAD_TIMEOUT_SECONDS = 20
FFMPEG_TIMEOUT_SECONDS = 25


class ImageKitPreviewError(RuntimeError):
    """An expected failure while creating or storing a preview."""


def blur_and_compress_preview(image_bytes: bytes) -> bytes:
    """Return a strongly blurred JPEG that is no larger than 50,000 bytes."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as opened:
            opened.seek(0)
            image = ImageOps.exif_transpose(opened)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                rgba = image.convert("RGBA")
                flattened = Image.new("RGB", rgba.size, "white")
                flattened.paste(rgba, mask=rgba.getchannel("A"))
                image = flattened
            else:
                image = image.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ImageKitPreviewError("Preview source is not a readable image") from exc

    image.thumbnail(
        (MAX_PREVIEW_DIMENSION, MAX_PREVIEW_DIMENSION),
        Image.Resampling.LANCZOS,
    )
    blur_radius = max(12.0, min(image.size) * 0.045) * 0.75
    image = image.filter(ImageFilter.GaussianBlur(radius=blur_radius))

    qualities = (82, 74, 66, 58, 50, 42, 34, 26, 18)
    while True:
        for quality in qualities:
            output = io.BytesIO()
            image.save(
                output,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
                subsampling=2,
            )
            encoded = output.getvalue()
            if len(encoded) <= MAX_PREVIEW_BYTES:
                return encoded

        width, height = image.size
        if width <= 1 and height <= 1:
            raise ImageKitPreviewError("Could not fit preview under 50,000 bytes")
        image = image.resize(
            (max(1, int(width * 0.8)), max(1, int(height * 0.8))),
            Image.Resampling.LANCZOS,
        )


def extract_first_frame(video_source: str, ffmpeg_path: str | None = None) -> bytes:
    """Read one frame from a local video or direct video URL with FFmpeg."""
    ffmpeg = ffmpeg_path or shutil.which("ffmpeg")
    if not ffmpeg:
        raise ImageKitPreviewError("FFmpeg is not available for frame extraction")

    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-ss",
        "0",
        "-i",
        video_source,
        "-frames:v",
        "1",
        "-vf",
        "scale=w='min(640,iw)':h='min(640,ih)':force_original_aspect_ratio=decrease",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-q:v",
        "5",
        "pipe:1",
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ImageKitPreviewError("FFmpeg could not read the video frame") from exc

    if result.returncode != 0 or not result.stdout:
        raise ImageKitPreviewError("FFmpeg could not read the video frame")
    return result.stdout


class ImageKitPreviewStore:
    """Upload blurred previews as private ImageKit assets with signed URLs."""

    def __init__(
        self,
        *,
        private_key: str,
        url_endpoint: str = IMAGEKIT_URL_ENDPOINT,
        folder: str = IMAGEKIT_PREVIEW_FOLDER,
        timeout: float = DOWNLOAD_TIMEOUT_SECONDS,
        client_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient,
        ffmpeg_path: str | None = None,
    ) -> None:
        if not private_key.strip():
            raise ValueError("ImageKit private key is required")
        if not url_endpoint.startswith("https://ik.imagekit.io/"):
            raise ValueError("ImageKit URL endpoint must use ik.imagekit.io over HTTPS")
        self.private_key = private_key.strip()
        self.url_endpoint = url_endpoint.rstrip("/")
        self.folder = folder.strip().rstrip("/") or "/"
        if not self.folder.startswith("/"):
            raise ValueError("ImageKit preview folder must start with '/'")
        self.timeout = timeout
        self.client_factory = client_factory
        self.ffmpeg_path = ffmpeg_path

    @classmethod
    def from_env(cls, environ=None) -> "ImageKitPreviewStore":
        """Load the ImageKit private key from the project's .env file."""
        if environ is None:
            load_dotenv()
            environ = os.environ
        private_key = (
            environ.get("ImageKit_Private_key")
            or environ.get("IMAGEKIT_PRIVATE_KEY")
            or ""
        )
        return cls(
            private_key=private_key,
            url_endpoint=environ.get("IMAGEKIT_URL_ENDPOINT", IMAGEKIT_URL_ENDPOINT),
            folder=environ.get("IMAGEKIT_PREVIEW_FOLDER", IMAGEKIT_PREVIEW_FOLDER),
        )

    def sign_url(self, url: str, expires_at: int | None = None) -> str:
        """Sign a private ImageKit URL with a long-lived expiry for spreadsheets."""
        endpoint = httpx.URL(self.url_endpoint)
        image_url = httpx.URL(url)
        if image_url.scheme != "https" or image_url.host != endpoint.host:
            raise ImageKitPreviewError("ImageKit returned an unexpected preview URL")

        endpoint_path = endpoint.raw_path.rstrip(b"/")
        image_path = image_url.raw_path.split(b"?", 1)[0]
        if not image_path.startswith(endpoint_path + b"/"):
            raise ImageKitPreviewError("ImageKit returned a URL outside this account endpoint")
        if image_url.query:
            raise ImageKitPreviewError("ImageKit returned a URL with unexpected query parameters")

        relative_path = image_path[len(endpoint_path):].lstrip(b"/").decode("ascii")
        expires_at = int(expires_at or time.time() + SIGNED_URL_TTL_SECONDS)
        signature = hmac.new(
            self.private_key.encode("utf-8"),
            f"{relative_path}{expires_at}".encode("utf-8"),
            hashlib.sha1,
        ).hexdigest()
        return f"{url}?ik-t={expires_at}&ik-s={signature}"

    async def upload_video_preview(self, video) -> str:
        """Upload a blurred poster, or extract and upload the first video frame."""
        identity = str(
            getattr(video, "page_url", "")
            or getattr(video, "file_url", "")
            or getattr(video, "preview_url", "")
        ).strip()
        if not identity:
            raise ImageKitPreviewError("Video has no URL to identify its preview")

        async with self.client_factory(
            timeout=self.timeout,
            follow_redirects=True,
        ) as client:
            preview_url = str(getattr(video, "preview_url", "") or "").strip()
            video_url = str(getattr(video, "file_url", "") or "").strip()
            prepared = None
            if preview_url:
                try:
                    source_image = await self._download_image(client, preview_url)
                    prepared = await asyncio.to_thread(
                        blur_and_compress_preview, source_image)
                except ImageKitPreviewError:
                    if not video_url:
                        raise
            if prepared is None:
                if not video_url:
                    raise ImageKitPreviewError("Video has no poster or direct video URL")
                source_image = await asyncio.to_thread(
                    extract_first_frame,
                    video_url,
                    self.ffmpeg_path,
                )
                prepared = await asyncio.to_thread(
                    blur_and_compress_preview, source_image)
            file_name = hashlib.sha256(identity.encode("utf-8")).hexdigest() + ".jpg"
            return await self._upload_preview_bytes(client, prepared, file_name)

    async def _download_image(self, client: httpx.AsyncClient, url: str) -> bytes:
        if not url.startswith(("https://", "http://")):
            raise ImageKitPreviewError("Preview URL must use HTTP or HTTPS")
        result = bytearray()
        try:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_SOURCE_IMAGE_BYTES:
                    raise ImageKitPreviewError("Preview source exceeds the input size limit")
                async for chunk in response.aiter_bytes():
                    result.extend(chunk)
                    if len(result) > MAX_SOURCE_IMAGE_BYTES:
                        raise ImageKitPreviewError("Preview source exceeds the input size limit")
        except httpx.HTTPError as exc:
            raise ImageKitPreviewError("Preview image download failed") from exc
        except ValueError as exc:
            raise ImageKitPreviewError("Preview source has an invalid content length") from exc
        return bytes(result)

    async def _upload_preview_bytes(
        self,
        client: httpx.AsyncClient,
        image_bytes: bytes,
        file_name: str,
    ) -> str:
        if len(image_bytes) > MAX_PREVIEW_BYTES:
            raise ImageKitPreviewError("Preview exceeds 50,000 bytes; upload was stopped")

        try:
            response = await client.post(
                IMAGEKIT_UPLOAD_URL,
                auth=(self.private_key, ""),
                data={
                    "fileName": file_name,
                    "folder": self.folder,
                    "useUniqueFileName": "false",
                    "overwriteFile": "true",
                    "isPrivateFile": "true",
                },
                files={"file": (file_name, image_bytes, "image/jpeg")},
            )
        except httpx.HTTPError as exc:
            raise ImageKitPreviewError("ImageKit upload request failed") from exc

        if response.is_error:
            raise ImageKitPreviewError(
                f"ImageKit upload failed with HTTP {response.status_code}"
            )
        try:
            image_url = str(response.json().get("url") or "").strip()
        except (ValueError, AttributeError) as exc:
            raise ImageKitPreviewError("ImageKit returned an invalid upload response") from exc
        if not image_url:
            raise ImageKitPreviewError("ImageKit upload response has no image URL")
        return self.sign_url(image_url)
