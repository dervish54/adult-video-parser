from io import BytesIO

from PIL import Image


def orientation_for_video(video, preview_bytes: bytes | None = None) -> str:
    is_landscape = getattr(video, "is_landscape", None)
    if isinstance(is_landscape, bool):
        return "horizontal" if is_landscape else "vertical"
    width = getattr(video, "width", None)
    height = getattr(video, "height", None)
    if width and height:
        if width > height:
            return "horizontal"
        if height > width:
            return "vertical"
        return "unknown"
    if not preview_bytes:
        return "unknown"
    try:
        with Image.open(BytesIO(preview_bytes)) as image:
            width, height = image.size
    except (OSError, ValueError):
        return "unknown"
    if width > height:
        return "horizontal"
    if height > width:
        return "vertical"
    return "unknown"


def matches_format(video, requested: str, preview_bytes: bytes | None = None) -> bool:
    if requested in (None, "", "any"):
        return True
    orientation = orientation_for_video(video, preview_bytes)
    return orientation == "unknown" or orientation == requested
