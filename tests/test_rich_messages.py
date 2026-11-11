from importlib import import_module
from importlib.util import find_spec

from parsers.base import Video


def _rich_messages_module():
    assert find_spec("bot.rich_messages") is not None, "Rich Message support is not implemented"
    return import_module("bot.rich_messages")


def test_direct_video_is_a_spoiler_and_metadata_stays_visible():
    video = Video(
        site="aibooru",
        file_url="https://cdn.test/v.mp4",
        page_url="https://site.test/v/1",
        title="Clip & scene",
        likes=7,
        tags=["MILF"],
        categories=["Anime"],
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=True)

    assert '<video src="https://cdn.test/v.mp4" tg-spoiler>' in html
    assert "Clip &amp; scene" in html
    assert "Источник: aibooru" in html and "лайки: 7" in html
    assert "Теги: MILF" in html and "Категории: Anime" in html
    assert "https://site.test/v/1" in html
    assert "<tg-spoiler>Источник:" not in html


def test_direct_video_has_no_spoiler_when_hide_content_is_disabled():
    video = Video(
        site="aibooru",
        file_url="https://cdn.test/v.mp4",
        page_url="https://site.test/v/1",
        title="Clip & scene",
        likes=7,
        tags=["MILF"],
        categories=["Anime"],
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=False)

    assert '<video src="https://cdn.test/v.mp4"></video>' in html
    assert "tg-spoiler" not in html
    assert "Clip &amp; scene" in html
    assert "Источник: aibooru" in html and "лайки: 7" in html
    assert "Теги: MILF" in html and "Категории: Anime" in html
    assert "https://site.test/v/1" in html


def test_preview_image_is_a_spoiler_when_no_direct_video_exists():
    video = Video(
        site="ourdream",
        preview_url="https://cdn.test/preview.jpg",
        page_url="https://site.test/v/2",
        title="Preview card",
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=True)

    assert '<img src="https://cdn.test/preview.jpg" tg-spoiler/>' in html
    assert "https://site.test/v/2" in html
    assert "Источник: ourdream" in html


def test_preview_image_has_no_spoiler_when_hide_content_is_disabled():
    video = Video(
        site="ourdream",
        preview_url="https://cdn.test/preview.jpg",
        page_url="https://site.test/v/2",
        title="Preview card",
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=False)

    assert '<img src="https://cdn.test/preview.jpg"/>' in html
    assert "tg-spoiler" not in html
    assert "https://site.test/v/2" in html
    assert "Источник: ourdream" in html


def test_result_without_media_keeps_page_link_and_visible_fields():
    video = Video(
        site="madeporn",
        page_url="https://site.test/v/3",
        title="Page only",
        tags=["tag-a"],
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=False)

    assert "https://site.test/v/3" in html
    assert "Page only" in html
    assert "Теги: tag-a" in html
    assert "<video" not in html and "<img" not in html


def test_rich_result_escapes_html_text_and_url_attributes():
    video = Video(
        site="test<&>",
        file_url="https://cdn.test/v.mp4?x=1&y=2",
        title="<scene> & title",
        tags=["<tag>"],
    )

    html = _rich_messages_module().build_rich_video_result_html(
        video, hide_content=False)

    assert "&lt;scene&gt; &amp; title" in html
    assert "&lt;tag&gt;" in html
    assert 'src="https://cdn.test/v.mp4?x=1&amp;y=2"' in html
    assert "Источник: test&lt;&amp;&gt;" in html


def test_send_rich_message_uses_aiogram_method_dispatch_contract():
    method_class = _rich_messages_module().SendRichMessage
    method = method_class(chat_id=42, rich_message={"html": "<p>hello</p>"})

    assert method.__api_method__ == "sendRichMessage"
    assert method.chat_id == 42
    assert method.rich_message == {"html": "<p>hello</p>"}
