import asyncio
import json

from parsers.base import Video
from services.full_export import FullExportResult
from services.export_rows import ExportRow


class FakeBot:
    def __init__(self, *, fail_document=False, fail_messages=False):
        self.documents = []
        self.messages = []
        self.fail_document = fail_document
        self.fail_messages = fail_messages

    async def send_document(self, chat_id, document, caption=None):
        if self.fail_document:
            raise RuntimeError("document send failed")
        self.documents.append((chat_id, document, caption))

    async def send_message(self, chat_id, text, **kwargs):
        if self.fail_messages:
            raise RuntimeError("message send failed")
        self.messages.append((chat_id, text))


class FakeSheetExporter:
    def __init__(self, *, preflight_error=None, create_error=None):
        self.preflight_error = preflight_error
        self.create_error = create_error
        self.preflight_calls = 0
        self.create_calls = []

    async def preflight(self):
        self.preflight_calls += 1
        if self.preflight_error:
            raise self.preflight_error

    async def create_private_google_sheet(self, rows, **kwargs):
        self.create_calls.append((rows, kwargs))
        if self.create_error:
            raise self.create_error
        return type("Destination", (), {
            "spreadsheet_id": "sheet-1",
            "spreadsheet_url": "https://docs.google.com/spreadsheets/d/sheet-1/edit",
        })()


class FakeShownResults:
    def __init__(self):
        self.values = []

    def add(self, user_id, url):
        self.values.append((user_id, url))


def _one_row_result():
    video = Video(site="source", page_url="https://source.test/v/1",
                  file_url="https://cdn.test/v/1.mp4")
    return FullExportResult(videos_by_source={"source": [video]})


def test_execute_export_delivers_both_artifacts_and_marks_rows_shown(tmp_path):
    from bot.export import execute_full_export

    bot = FakeBot()
    sheet = FakeSheetExporter()
    shown = FakeShownResults()
    original_filters = {"sources": ["source"], "order": "new", "tags": [],
                        "categories": []}

    async def collect(parsers, filters, **kwargs):
        assert filters == original_filters
        assert kwargs["excluded_urls"] == {"https://old.test/1"}
        return _one_row_result()

    async def build_rows(result, filters, preview_store):
        assert result.videos_by_source["source"]
        return type("Rows", (), {
            "rows": [ExportRow("source", "Новое", "", "", "https://cdn.test/v/1.mp4",
                               "https://source.test/v/1", "https://ik.test/p.jpg")],
            "notes": [],
        })()

    result = asyncio.run(execute_full_export(
        bot=bot, chat_id=7, user_id=12, export_id="export-1",
        filters=original_filters, parsers={"source": object()},
        category_support={"source": True}, preferences={"show_previous_results": False},
        excluded_urls={"https://old.test/1"}, data_dir=tmp_path,
        collector=collect, rows_builder=build_rows,
        xlsx_builder=lambda rows: b"xlsx", google_exporter=sheet,
        google_config={"default_editors": []}, preview_store=object(),
        shown_results=shown,
    ))

    status = json.loads((tmp_path / "exports" / "12.json").read_text(encoding="utf-8"))
    assert result["status"] == "complete"
    assert status["spreadsheet_id"] == "sheet-1"
    assert len(bot.documents) == 1
    assert "https://docs.google.com/spreadsheets/d/sheet-1/edit" in " ".join(
        message for _chat_id, message in bot.messages)
    assert shown.values == [(12, "https://source.test/v/1")]
    assert original_filters == {"sources": ["source"], "order": "new", "tags": [],
                                "categories": []}


def test_google_failure_still_delivers_xlsx_and_keeps_row(tmp_path):
    from bot.export import execute_full_export

    bot = FakeBot()
    shown = FakeShownResults()
    sheet = FakeSheetExporter(create_error=RuntimeError("secret token"))

    result = asyncio.run(execute_full_export(
        bot=bot, chat_id=7, user_id=12, export_id="export-2",
        filters={"sources": ["source"], "order": "new", "tags": [], "categories": []},
        parsers={"source": object()}, category_support={"source": True},
        preferences={}, excluded_urls=set(), data_dir=tmp_path,
        collector=lambda *args, **kwargs: _one_row_result(),
        rows_builder=lambda *args: type("Rows", (), {
            "rows": [ExportRow("source", "Новое", "", "", "", "https://source.test/v/1", "")],
            "notes": [],
        })(), xlsx_builder=lambda rows: b"xlsx", google_exporter=sheet,
        google_config={"default_editors": []}, shown_results=shown,
    ))

    status = json.loads((tmp_path / "exports" / "12.json").read_text(encoding="utf-8"))
    assert result["status"] == "partial"
    assert len(bot.documents) == 1
    assert "secret token" not in " ".join(message for _chat_id, message in bot.messages)
    assert shown.values == [(12, "https://source.test/v/1")]
    assert status["status"] == "partial"


def test_google_preflight_failure_does_not_stop_xlsx_collection(tmp_path):
    from bot.export import execute_full_export

    bot = FakeBot()
    sheet = FakeSheetExporter(preflight_error=RuntimeError("private key value"))
    collected = []

    async def collect(*args, **kwargs):
        collected.append(True)
        return _one_row_result()

    result = asyncio.run(execute_full_export(
        bot=bot, chat_id=7, user_id=12, export_id="export-preflight",
        filters={"sources": ["source"], "order": "new", "tags": [], "categories": []},
        parsers={"source": object()}, category_support={"source": True},
        preferences={}, excluded_urls=set(), data_dir=tmp_path,
        collector=collect,
        rows_builder=lambda *args: type("Rows", (), {
            "rows": [ExportRow("source", "Новое", "", "", "", "https://source.test/v/1", "")],
            "notes": [],
        })(), xlsx_builder=lambda rows: b"xlsx", google_exporter=sheet,
        google_config={"default_editors": []},
    ))

    assert collected == [True]
    assert len(bot.documents) == 1
    assert sheet.create_calls == []
    assert result["status"] == "partial"


def test_failed_delivery_does_not_mark_any_url_as_shown(tmp_path):
    from bot.export import execute_full_export

    bot = FakeBot(fail_document=True, fail_messages=True)
    shown = FakeShownResults()
    sheet = FakeSheetExporter(create_error=RuntimeError("api error"))

    result = asyncio.run(execute_full_export(
        bot=bot, chat_id=7, user_id=12, export_id="export-3",
        filters={"sources": ["source"], "order": "new", "tags": [], "categories": []},
        parsers={"source": object()}, category_support={"source": True},
        preferences={}, excluded_urls=set(), data_dir=tmp_path,
        collector=lambda *args, **kwargs: _one_row_result(),
        rows_builder=lambda *args: type("Rows", (), {
            "rows": [ExportRow("source", "Новое", "", "", "", "https://source.test/v/1", "")],
            "notes": [],
        })(), xlsx_builder=lambda rows: b"xlsx", google_exporter=sheet,
        google_config={"default_editors": []}, shown_results=shown,
    ))

    assert result["status"] == "failed"
    assert shown.values == []


def test_active_export_guard_blocks_double_click_until_first_task_finishes(monkeypatch):
    from bot import export as export_module

    class FakeCallback:
        def __init__(self, user_id):
            self.from_user = type("User", (), {"id": user_id})()
            self.message = type("Message", (), {
                "chat": type("Chat", (), {"id": user_id})(),
            })()
            self.answers = []
            self.bot = FakeBot()

        async def answer(self, text=None, **kwargs):
            self.answers.append(text)

    async def run(*args, **kwargs):
        await asyncio.Event().wait()

    async def scenario():
        await export_module.shutdown_exports()
        callback_a = FakeCallback(41)
        callback_b = FakeCallback(41)
        kwargs = dict(filters={"sources": ["source"]}, parsers={"source": object()},
                      category_support={}, preferences={}, excluded_urls=set(),
                      runner=run)
        first = await export_module.start_full_export(callback_a, **kwargs)
        second = await export_module.start_full_export(callback_b, **kwargs)
        assert first
        assert second is None
        assert "уже выполняется" in (callback_b.answers[-1] or "")
        await export_module.shutdown_exports()

    asyncio.run(scenario())


def test_recover_interrupted_export_statuses(tmp_path):
    from bot.export import recover_interrupted_exports

    folder = tmp_path / "exports"
    folder.mkdir()
    status_path = folder / "7.json"
    status_path.write_text(json.dumps({"status": "running", "export_id": "old"}),
                           encoding="utf-8")

    assert recover_interrupted_exports(tmp_path) == 1
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert status["status"] == "interrupted"
    assert status["export_id"] == "old"
