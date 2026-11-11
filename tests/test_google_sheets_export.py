import asyncio
import json

import httpx

from services.google_sheets_export import GoogleSheetsExporter
from services.export_rows import ExportRow


def test_google_cell_rows_keep_taxonomy_literal_and_only_use_image_formula_for_preview():
    from services.google_sheets_export import google_cell_rows
    from services.xlsx_export import HEADERS

    grid = google_cell_rows([ExportRow(
        source="x", order="Новое", category="", tag="=1+1", media_url="",
        page_url="https://example.test/card",
        preview_url="https://ik.example/preview.jpg",
    )])
    headers = [cell["userEnteredValue"]["stringValue"]
               for cell in grid[0]["values"]]
    values = grid[1]["values"]

    assert headers == HEADERS
    assert values[3]["userEnteredValue"] == {"stringValue": "=1+1"}
    assert values[5]["userEnteredValue"] == {"stringValue": "https://example.test/card"}
    assert values[6]["userEnteredValue"]["formulaValue"].startswith('=IMAGE("https://ik.example/')


def test_google_cell_rows_leave_preview_blank_when_no_secure_image_url():
    from services.google_sheets_export import google_cell_rows

    values = google_cell_rows([ExportRow(
        source="x", order="Новое", category="", tag="", media_url="",
        page_url="https://example.test/card", preview_url="http://example.test/p.jpg",
    )])[1]["values"]

    assert "userEnteredValue" not in values[6]


def _exporter(handle):
    class Credentials:
        token = "test-token"
        service_account_email = "service-account@example.test"

        def refresh(self, request):
            return None

    exporter = GoogleSheetsExporter(
        credentials_path="unused.json",
        credentials_loader=lambda _path: Credentials(),
        token_refresher=lambda credentials: credentials.refresh(None),
        client_factory=lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(handle), **kwargs),
    )
    return exporter


def test_create_private_sheet_writes_cells_and_shares_only_configured_editors():
    calls = []
    permissions = [
        {"id": "owner", "type": "user", "role": "owner",
         "emailAddress": "service-account@example.test"}
    ]

    def handle(request):
        calls.append(request)
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            return httpx.Response(200, json={"replies": [{}]})
        if request.method == "POST" and "/permissions" in request.url.path:
            body = json.loads(request.content)
            permissions.append({"id": body["emailAddress"], "type": "user",
                                "role": "writer", "emailAddress": body["emailAddress"]})
            return httpx.Response(200, json={"id": body["emailAddress"]})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={
                "id": "sheet-123",
                "name": "Export",
                "owners": [{"emailAddress": "service-account@example.test"}],
            })
        if request.method == "GET" and request.url.path.endswith("/permissions"):
            return httpx.Response(200, json={"permissions": permissions})
        return httpx.Response(404)

    exporter = _exporter(handle)
    result = asyncio.run(exporter.create_private_spreadsheet(
        "Export",
        [[{"stringValue": "A1"}, {"formulaValue": '=IMAGE("https://image.test/p.jpg")'}]],
        {
            "default_editors": [" Editor@Example.test ", "editor@example.test"],
            "telegram_users": {"42": " user@example.test "},
        },
        user_id=42,
    ))

    assert result.spreadsheet_id == "sheet-123"
    assert result.owner_email == "service-account@example.test"
    assert result.editor_emails == ["editor@example.test", "user@example.test"]
    assert all(permission["type"] not in ("anyone", "domain")
               for permission in result.permissions)
    assert len([call for call in calls
                if call.method == "POST" and "/permissions" in call.url.path]) == 2
    assert all(call.headers["authorization"] == "Bearer test-token" for call in calls)


def test_public_permission_on_later_page_is_detected():
    def handle(request):
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            return httpx.Response(200, json={"replies": [{}]})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={
                "owners": [{"emailAddress": "service-account@example.test"}],
            })
        if request.method == "GET" and request.url.path.endswith("/permissions"):
            if request.url.params.get("pageToken") == "next":
                return httpx.Response(200, json={"permissions": [
                    {"type": "anyone", "role": "reader"}
                ]})
            return httpx.Response(200, json={"permissions": [], "nextPageToken": "next"})
        return httpx.Response(404)

    import pytest
    from services.google_sheets_export import GoogleSheetsExportError

    with pytest.raises(GoogleSheetsExportError, match="public or domain-wide"):
        asyncio.run(_exporter(handle).create_private_spreadsheet(
            "Export", [[{"stringValue": "A1"}]], {"default_editors": []}))


def test_google_sheet_writes_at_most_500_rows_per_batch():
    batches = []

    def handle(request):
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            requests = json.loads(request.content)["requests"]
            batches.extend(item["updateCells"] for item in requests
                           if "updateCells" in item)
            return httpx.Response(200, json={"replies": [{}]})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={
                "owners": [{"emailAddress": "service-account@example.test"}],
            })
        if request.method == "GET" and request.url.path.endswith("/permissions"):
            return httpx.Response(200, json={"permissions": [
                {"type": "user", "role": "owner",
                 "emailAddress": "service-account@example.test"},
            ]})
        return httpx.Response(404)

    rows = [[{"stringValue": str(index)}] for index in range(501)]
    asyncio.run(_exporter(handle).create_private_spreadsheet(
        "Export", rows, {"default_editors": []}))

    assert [len(batch["rows"]) for batch in batches] == [500, 1]
    assert [batch["start"]["rowIndex"] for batch in batches] == [0, 500]


def test_google_sheet_freezes_and_formats_header_and_preview_rows():
    requests_seen = []

    def handle(request):
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            requests_seen.extend(json.loads(request.content)["requests"])
            return httpx.Response(200, json={"replies": [{}]})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={
                "owners": [{"emailAddress": "service-account@example.test"}],
            })
        if request.method == "GET" and request.url.path.endswith("/permissions"):
            return httpx.Response(200, json={"permissions": [
                {"type": "user", "role": "owner",
                 "emailAddress": "service-account@example.test"},
            ]})
        return httpx.Response(404)

    asyncio.run(_exporter(handle).create_private_spreadsheet(
        "Export", [[{"stringValue": "source"}]], {"default_editors": []}))

    sheet_properties = next(request["updateSheetProperties"] for request in requests_seen
                            if "updateSheetProperties" in request)
    assert sheet_properties["properties"]["gridProperties"]["frozenRowCount"] == 1
    formatted_ranges = [request.get("repeatCell", {}).get("range")
                        for request in requests_seen]
    assert any(area and area.get("startRowIndex") == 0
               and area.get("endRowIndex") == 1 for area in formatted_ranges)
    dimensions = [request["updateDimensionProperties"] for request in requests_seen
                  if "updateDimensionProperties" in request]
    assert any(item["range"]["dimension"] == "COLUMNS"
               and item["properties"]["pixelSize"] >= 120 for item in dimensions)
    assert any(item["range"]["dimension"] == "ROWS"
               and item["range"].get("startIndex") == 1
               and item["properties"]["pixelSize"] >= 72 for item in dimensions)


def test_idempotent_google_request_retries_rate_limit_using_retry_after():
    attempts = []
    delays = []

    def handle(request):
        attempts.append(request)
        if len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.25"}, json={})
        return httpx.Response(200, json={"ok": True})

    async def sleep(seconds):
        delays.append(seconds)

    exporter = GoogleSheetsExporter(
        client_factory=lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(handle), **kwargs),
        credentials_loader=lambda _path: None,
        token_refresher=lambda _credentials: None,
        sleep=sleep,
        uniform=lambda _minimum, _maximum: 1.0,
    )

    async def run():
        async with exporter.client_factory(timeout=5.0) as client:
            return await exporter._request(
                client, "GET", "https://www.googleapis.com/drive/v3/files/x",
                retryable=True)

    assert asyncio.run(run()) == {"ok": True}
    assert len(attempts) == 2
    assert delays == [0.25]


def test_full_export_is_marked_before_rows_are_written_and_marker_is_verified():
    calls = []
    permissions = [{"type": "user", "role": "owner",
                    "emailAddress": "service-account@example.test"}]
    marker = {"export_id": "export-42"}

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "PATCH" and request.url.path == "/drive/v3/files/sheet-123":
            assert json.loads(request.content)["appProperties"] == marker
            return httpx.Response(200, json={"appProperties": marker})
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            assert calls.index(("PATCH", "/drive/v3/files/sheet-123")) < len(calls) - 1
            return httpx.Response(200, json={"replies": [{}]})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={
                "owners": [{"emailAddress": "service-account@example.test"}],
                "appProperties": marker,
            })
        if request.method == "GET" and request.url.path.endswith("/permissions"):
            return httpx.Response(200, json={"permissions": permissions})
        return httpx.Response(404)

    rows = [ExportRow(
        source="x", order="Новое", category="", tag="", media_url="",
        page_url="https://example.test/card", preview_url="",
    )]
    result = asyncio.run(_exporter(handle).create_private_google_sheet(
        rows, user_id=42, export_id="export-42", config={"default_editors": []}))

    assert result.spreadsheet_id == "sheet-123"
    assert calls.index(("PATCH", "/drive/v3/files/sheet-123")) < calls.index(
        ("POST", "/v4/spreadsheets/sheet-123:batchUpdate"))


def test_failed_export_deletes_only_a_file_with_matching_export_marker():
    calls = []
    marker = {"export_id": "export-42"}

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "PATCH" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={"appProperties": marker})
        if request.method == "POST" and "/permissions" in request.url.path:
            return httpx.Response(400, json={})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={"appProperties": marker})
        if request.method == "DELETE" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(204)
        return httpx.Response(404)

    from services.google_sheets_export import GoogleSheetsExportError
    import pytest

    with pytest.raises(GoogleSheetsExportError) as error:
        asyncio.run(_exporter(handle).create_private_spreadsheet(
            "Export", [[{"stringValue": "A1"}]],
            {"default_editors": ["editor@example.test"]}, export_id="export-42"))

    assert error.value.spreadsheet_id == "sheet-123"
    assert ("DELETE", "/drive/v3/files/sheet-123") in calls


def test_failed_export_does_not_delete_file_when_marker_does_not_match():
    calls = []

    def handle(request):
        calls.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/v4/spreadsheets":
            return httpx.Response(200, json={"spreadsheetId": "sheet-123"})
        if request.method == "PATCH" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={"appProperties": {"export_id": "export-42"}})
        if request.method == "POST" and "/permissions" in request.url.path:
            return httpx.Response(400, json={})
        if request.method == "GET" and request.url.path == "/drive/v3/files/sheet-123":
            return httpx.Response(200, json={"appProperties": {"export_id": "someone-else"}})
        return httpx.Response(404)

    from services.google_sheets_export import GoogleSheetsExportError
    import pytest

    with pytest.raises(GoogleSheetsExportError):
        asyncio.run(_exporter(handle).create_private_spreadsheet(
            "Export", [[{"stringValue": "A1"}]],
            {"default_editors": ["editor@example.test"]}, export_id="export-42"))

    assert not any(method == "DELETE" for method, _path in calls)


def test_google_export_preflight_validates_service_account_before_collection():
    exporter = _exporter(lambda _request: httpx.Response(404))

    assert asyncio.run(exporter.preflight()) == "service-account@example.test"
