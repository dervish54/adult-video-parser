import asyncio
import base64
import hashlib
import hmac
import io
import shutil
import subprocess
import threading
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import pytest
from PIL import Image

from parsers.base import Video

try:
    from services import imagekit_previews
except ImportError:
    imagekit_previews = None


def _checkerboard_png(width=128, height=96):
    image = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            color = 255 if (x // 8 + y // 8) % 2 else 0
            image.putpixel((x, y), (color, color, color))

    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _make_tiny_video(video_path):
    subprocess.run(
        [
            shutil.which("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=80x60:d=0.2",
            "-frames:v",
            "1",
            "-y",
            str(video_path),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )


def _multipart_parts(request):
    content_type = request.headers["content-type"]
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
        + request.content
    )
    return {
        part.get_param("name", header="content-disposition"): part
        for part in message.iter_parts()
    }


def test_blurred_preview_is_jpeg_and_no_larger_than_50000_bytes():
    assert imagekit_previews is not None, "ImageKit preview service is missing"

    output = imagekit_previews.blur_and_compress_preview(_checkerboard_png())

    assert len(output) <= 50_000
    with Image.open(io.BytesIO(output)) as image:
        assert image.format == "JPEG"
        assert max(image.size) <= 640
        center_gray = image.convert("L").getpixel((64, 48))
        assert 105 <= center_gray <= 150


@pytest.mark.parametrize("size", [(128, 96), (512, 384)])
def test_blur_radius_is_75_percent_of_previous_radius(monkeypatch, size):
    assert imagekit_previews is not None, "ImageKit preview service is missing"
    original_gaussian_blur = imagekit_previews.ImageFilter.GaussianBlur
    radii = []

    def capture_radius(radius):
        radii.append(radius)
        return original_gaussian_blur(radius=radius)

    monkeypatch.setattr(
        imagekit_previews.ImageFilter,
        "GaussianBlur",
        capture_radius,
    )

    imagekit_previews.blur_and_compress_preview(_checkerboard_png(*size))

    previous_radius = max(12.0, min(size) * 0.045)
    assert radii == [previous_radius * 0.75]


def test_signed_url_includes_expiry_required_for_private_media():
    assert imagekit_previews is not None, "ImageKit preview service is missing"

    store = imagekit_previews.ImageKitPreviewStore(
        private_key="test-private-key",
        url_endpoint="https://ik.imagekit.io/test-account",
    )

    expiry = 1_800_000_000
    signed = store.sign_url(
        "https://ik.imagekit.io/test-account/adult_video_parser/blurred_previews/thumb.jpg",
        expires_at=expiry,
    )
    expected_signature = hmac.new(
        b"test-private-key",
        f"adult_video_parser/blurred_previews/thumb.jpg{expiry}".encode(),
        hashlib.sha1,
    ).hexdigest()

    assert signed.endswith(f"?ik-t={expiry}&ik-s={expected_signature}")


def test_preview_upload_blurs_off_loop_compresses_and_marks_image_private(monkeypatch):
    assert imagekit_previews is not None, "ImageKit preview service is missing"
    source_png = _checkerboard_png()
    requests = []
    blur_thread_ids = []
    main_thread_id = threading.get_ident()
    original_blur = imagekit_previews.blur_and_compress_preview

    def capture_blur(image_bytes):
        blur_thread_ids.append(threading.get_ident())
        return original_blur(image_bytes)

    monkeypatch.setattr(imagekit_previews, "blur_and_compress_preview", capture_blur)

    def handle(request):
        requests.append(request)
        if request.url.host == "cdn.example":
            return httpx.Response(200, content=source_png, headers={"content-type": "image/png"})

        assert request.url == "https://upload.imagekit.io/api/v1/files/upload"
        expected_auth = base64.b64encode(b"test-private-key:").decode()
        assert request.headers["authorization"] == f"Basic {expected_auth}"
        parts = _multipart_parts(request)
        assert parts["folder"].get_content().strip() == (
            "/adult_video_parser/blurred_previews"
        )
        assert parts["isPrivateFile"].get_content().strip() == "true"
        assert parts["useUniqueFileName"].get_content().strip() == "false"
        image_part = parts["file"]
        assert image_part.get_content_type() == "image/jpeg"
        assert len(image_part.get_payload(decode=True)) <= 50_000
        return httpx.Response(
            200,
            json={
                "url": "https://ik.imagekit.io/test-account/adult_video_parser/blurred_previews/thumb.jpg",
                "fileId": "file-123",
            },
        )

    transport = httpx.MockTransport(handle)
    store = imagekit_previews.ImageKitPreviewStore(
        private_key="test-private-key",
        url_endpoint="https://ik.imagekit.io/test-account",
        client_factory=lambda **kwargs: httpx.AsyncClient(
            transport=transport,
            **kwargs,
        ),
    )

    url = asyncio.run(
        store.upload_video_preview(
            Video(
                site="example",
                file_url="https://cdn.example/video.mp4",
                preview_url="https://cdn.example/poster.png",
            )
        )
    )

    assert url.startswith("https://ik.imagekit.io/test-account/")
    assert "ik-s=" in url
    assert len(requests) == 2
    assert blur_thread_ids and all(thread_id != main_thread_id
                                   for thread_id in blur_thread_ids)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_preview_without_poster_uses_first_video_frame(tmp_path):
    assert imagekit_previews is not None, "ImageKit preview service is missing"
    video_path = Path(tmp_path) / "first-frame-test.mp4"
    _make_tiny_video(video_path)

    frame = imagekit_previews.extract_first_frame(str(video_path))

    with Image.open(io.BytesIO(frame)) as image:
        assert image.format == "JPEG"
        assert image.size == (80, 60)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_unreadable_poster_falls_back_to_first_video_frame(tmp_path):
    assert imagekit_previews is not None, "ImageKit preview service is missing"
    video_path = Path(tmp_path) / "fallback-frame-test.mp4"
    _make_tiny_video(video_path)
    requests = []

    def handle(request):
        requests.append(request)
        if request.url.host == "cdn.example":
            return httpx.Response(200, content=b"not an image")
        return httpx.Response(
            200,
            json={
                "url": "https://ik.imagekit.io/test-account/adult_video_parser/blurred_previews/frame.jpg",
                "fileId": "file-frame",
            },
        )

    transport = httpx.MockTransport(handle)
    store = imagekit_previews.ImageKitPreviewStore(
        private_key="test-private-key",
        url_endpoint="https://ik.imagekit.io/test-account",
        client_factory=lambda **kwargs: httpx.AsyncClient(
            transport=transport,
            **kwargs,
        ),
    )

    url = asyncio.run(
        store.upload_video_preview(
            Video(
                site="example",
                file_url=str(video_path),
                preview_url="https://cdn.example/broken-poster.jpg",
            )
        )
    )

    assert "ik-s=" in url
    assert [request.url.host for request in requests] == [
        "cdn.example",
        "upload.imagekit.io",
    ]


def test_imagekit_store_reads_the_existing_private_key_env_name():
    assert imagekit_previews is not None, "ImageKit preview service is missing"

    store = imagekit_previews.ImageKitPreviewStore.from_env(
        {"ImageKit_Private_key": "test-private-key", "IMAGEKIT_URL_ENDPOINT": "https://ik.imagekit.io/example"}
    )

    assert store.private_key == "test-private-key"
    assert store.url_endpoint == "https://ik.imagekit.io/example"
