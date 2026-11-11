from html import escape

from aiogram.methods.base import TelegramMethod
from aiogram.types import Message


def _safe_http_url(value: str) -> bool:
    return str(value or "").strip().lower().startswith(("https://", "http://"))


def _visible_url(value: str) -> str:
    escaped = escape(str(value or ""), quote=True)
    if _safe_http_url(value):
        return f'<a href="{escaped}">{escaped}</a>'
    return escaped


def build_rich_video_result_html(video, *, hide_content: bool) -> str:
    file_url = str(getattr(video, "file_url", "") or "").strip()
    preview_url = str(getattr(video, "preview_url", "") or "").strip()
    page_url = str(getattr(video, "page_url", "") or "").strip()

    media = ""
    spoiler_attribute = " tg-spoiler" if hide_content else ""
    if file_url and _safe_http_url(file_url):
        media = f'<figure><video src="{escape(file_url, quote=True)}"{spoiler_attribute}></video></figure>'
    elif preview_url and _safe_http_url(preview_url):
        media = f'<figure><img src="{escape(preview_url, quote=True)}"{spoiler_attribute}/></figure>'

    links = [url for url in (file_url or preview_url, page_url) if url]
    url_lines = "".join(f"<p>{_visible_url(url)}</p>" for url in links)

    title = escape(str(getattr(video, "title", "") or ""), quote=True)
    site = escape(str(getattr(video, "site", "") or ""), quote=True)
    likes = escape(str(getattr(video, "likes", 0)), quote=True)
    tags = ", ".join(
        escape(str(tag), quote=True) for tag in (getattr(video, "tags", None) or [])
    ) or "—"
    categories = ", ".join(
        escape(str(category), quote=True)
        for category in (getattr(video, "categories", None) or [])
    ) or "—"
    metadata_note = (
        "<p>Примечание: сайт не возвращает полный список тегов и категорий для этой выдачи.</p>"
        if getattr(video, "tag_metadata_available", None) is False else ""
    )

    visible_text = (
        f"<p><b>🎬 {title}</b></p>{url_lines}"
        f"<p>Источник: {site} | лайки: {likes}</p>"
        f"<p>Теги: {tags}</p><p>Категории: {categories}</p>{metadata_note}"
    )
    return f"{visible_text}{media}"


class SendRichMessage(TelegramMethod[Message]):
    __api_method__ = "sendRichMessage"
    __returning__ = Message

    chat_id: int
    rich_message: dict[str, str]
