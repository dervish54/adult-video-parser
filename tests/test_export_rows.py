import asyncio
from parsers.base import Video
from services.full_export import FullExportResult


class PreviewStore:
    def __init__(self, failures=None):
        self.failures = failures or set()
        self.calls = []

    async def upload_video_preview(self, video):
        self.calls.append(video.page_url)
        if video.page_url in self.failures:
            raise RuntimeError("private upload token")
        return f"https://ik.example/{video.page_url.rsplit('/', 1)[-1]}.jpg"


def test_export_rows_keep_selection_fields_and_use_media_and_card_urls():
    from services.export_rows import build_export_rows

    video = Video(site="source", file_url="https://cdn.example/v.mp4",
                  page_url="https://site.example/card", tags=["actual-tag"],
                  categories=["actual-category"], preview_url="https://site.example/p.jpg")
    result = FullExportResult(videos_by_source={"source": [video]})
    preview_store = PreviewStore()

    built = asyncio.run(build_export_rows(
        result,
        {"order": "top_week", "tags": ["tag-a", "tag-b"],
         "categories": ["cat-a"]},
        preview_store,
    ))

    row = built.rows[0]
    assert (row.source, row.order, row.category, row.tag, row.media_url,
            row.page_url, row.preview_url) == (
        "source", "Топ за неделю", "cat-a", "tag-a, tag-b",
        "https://cdn.example/v.mp4", "https://site.example/card",
        "https://ik.example/card.jpg",
    )
    assert preview_store.calls == ["https://site.example/card"]


def test_missing_selection_keeps_category_and_tag_cells_empty():
    from services.export_rows import build_export_rows

    video = Video(site="source", page_url="https://site.example/card")
    built = asyncio.run(build_export_rows(
        FullExportResult(videos_by_source={"source": [video]}),
        {"order": "new", "tags": [], "categories": []},
        PreviewStore(),
    ))

    assert built.rows[0].category == ""
    assert built.rows[0].tag == ""
    assert built.rows[0].media_url == ""
    assert built.rows[0].page_url == "https://site.example/card"


def test_preview_failure_keeps_media_row_and_adds_safe_note():
    from services.export_rows import build_export_rows

    video = Video(site="source", file_url="https://cdn.example/v.mp4",
                  page_url="https://site.example/card")
    built = asyncio.run(build_export_rows(
        FullExportResult(videos_by_source={"source": [video]}),
        {"order": "new", "tags": [], "categories": []},
        PreviewStore({video.page_url}),
    ))

    assert len(built.rows) == 1
    assert built.rows[0].media_url == video.file_url
    assert built.rows[0].preview_url == ""
    assert built.notes
    assert "private upload token" not in " ".join(built.notes)


def test_preview_uploads_are_cached_per_identity_and_rows_keep_input_order():
    from services.export_rows import build_export_rows

    first = Video(site="source", page_url="https://site.example/first")
    second = Video(site="source", page_url="https://site.example/second")
    repeated = Video(site="other", page_url=first.page_url)
    store = PreviewStore()
    result = FullExportResult(videos_by_source={
        "source": [first, second], "other": [repeated],
    })

    built = asyncio.run(build_export_rows(
        result, {"order": "new", "tags": [], "categories": []}, store))

    assert [row.page_url for row in built.rows] == [
        first.page_url, second.page_url, repeated.page_url,
    ]
    assert store.calls == [first.page_url, second.page_url]
