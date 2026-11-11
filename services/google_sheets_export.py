"""Create and share private Google Sheets exports using the project service account."""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote

import httpx

from services.export_rows import ExportRow
from services.xlsx_export import HEADERS


SHEETS_API = "https://sheets.googleapis.com/v4"
DRIVE_API = "https://www.googleapis.com/drive/v3"
SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
)
DEFAULT_CREDENTIALS_PATH = Path("data/google_service_account.json")
DEFAULT_ACCESS_CONFIG_PATH = Path("data/google_sheets_access.json")
REQUEST_TIMEOUT_SECONDS = 30
MAX_WRITE_ROWS = 500
MAX_API_RETRIES = 3


class GoogleSheetsExportError(RuntimeError):
    """Safe-to-display failure while creating or sharing a spreadsheet."""

    def __init__(self, message: str, spreadsheet_id: str = "") -> None:
        super().__init__(message)
        self.spreadsheet_id = spreadsheet_id


@dataclass(frozen=True)
class GoogleDestination:
    spreadsheet_id: str
    spreadsheet_url: str
    owner_email: str
    editor_emails: list[str]
    permissions: list[dict]


GoogleSheetResult = GoogleDestination


def load_access_config(path: str | Path = DEFAULT_ACCESS_CONFIG_PATH) -> dict:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GoogleSheetsExportError("Google Sheets access configuration is unavailable") from exc
    if not isinstance(value, dict):
        raise GoogleSheetsExportError("Google Sheets access configuration must be an object")
    return value


def load_google_export_config(data_dir: str | Path = "data") -> dict:
    return load_access_config(Path(data_dir) / "google_sheets_access.json")


def resolve_editor_emails(config: dict, user_id: int | str | None = None) -> list[str]:
    values = list(config.get("default_editors") or [])
    telegram_users = config.get("telegram_users") or {}
    if user_id is not None:
        mapped = telegram_users.get(str(user_id))
        if mapped:
            values.append(mapped)

    unique = {}
    for value in values:
        email = str(value or "").strip().casefold()
        if email and "@" in email:
            unique.setdefault(email, email)
    return list(unique.values())


def google_cell_rows(rows: list[ExportRow]) -> list[dict]:
    output = [{"values": [
        {"userEnteredValue": {"stringValue": header}} for header in HEADERS
    ]}]
    for row in rows:
        strings = [row.source, row.order, row.category, row.tag,
                   row.media_url, row.page_url]
        values = [{"userEnteredValue": {"stringValue": str(value or "")}}
                  for value in strings]
        preview = str(row.preview_url or "")
        if preview.startswith("https://"):
            preview = preview.replace('"', '""')
            values.append({"userEnteredValue": {
                "formulaValue": f'=IMAGE("{preview}")'
            }})
        else:
            values.append({})
        output.append({"values": values})
    return output


class GoogleSheetsExporter:
    def __init__(
        self,
        *,
        credentials_path: str | Path = DEFAULT_CREDENTIALS_PATH,
        client_factory: Callable[..., httpx.AsyncClient] = httpx.AsyncClient,
        credentials_loader: Callable | None = None,
        token_refresher: Callable | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        sleep: Callable = asyncio.sleep,
        uniform: Callable = random.uniform,
    ) -> None:
        self.credentials_path = Path(credentials_path)
        self.client_factory = client_factory
        self.credentials_loader = credentials_loader or _load_credentials
        self.token_refresher = token_refresher or _refresh_credentials
        self.timeout = timeout
        self.sleep = sleep
        self.uniform = uniform

    async def preflight(self) -> str:
        """Validate and refresh service-account credentials before media collection."""
        credentials = await asyncio.to_thread(
            self.credentials_loader, self.credentials_path)
        try:
            await asyncio.to_thread(self.token_refresher, credentials)
        except Exception as exc:
            raise GoogleSheetsExportError(
                "Google service-account authorization failed") from exc
        token = str(getattr(credentials, "token", "") or "")
        service_email = str(
            getattr(credentials, "service_account_email", "") or "").casefold()
        if not token or not service_email:
            raise GoogleSheetsExportError(
                "Google service-account credentials lack a token or account email")
        return service_email

    async def create_private_google_sheet(
        self,
        rows,
        *,
        user_id: int,
        export_id: str,
        config: dict,
    ) -> GoogleSheetResult:
        if not rows:
            raise GoogleSheetsExportError("Cannot create an empty export")
        export_id = str(export_id or "").strip()
        if not export_id or len(export_id) > 124:
            raise GoogleSheetsExportError("Export ID must contain 1 to 124 characters")
        grid = google_cell_rows(rows)
        raw_rows = []
        for row in grid:
            raw_row = []
            for cell in row["values"]:
                entered = cell.get("userEnteredValue") or {}
                raw_row.append(dict(entered))
            raw_rows.append(raw_row)
        return await self.create_private_spreadsheet(
            f"Полная выгрузка {export_id}", raw_rows, config,
            user_id=user_id, export_id=export_id)

    async def create_private_spreadsheet(
        self,
        title: str,
        rows: list[dict],
        access_config: dict | None = None,
        *,
        user_id: int | str | None = None,
        export_id: str = "",
    ) -> GoogleDestination:
        if not rows:
            raise GoogleSheetsExportError("Cannot create an empty export")
        config = access_config if access_config is not None else load_access_config()
        editors = resolve_editor_emails(config, user_id)
        credentials = await asyncio.to_thread(
            self.credentials_loader, self.credentials_path)
        try:
            await asyncio.to_thread(self.token_refresher, credentials)
        except Exception as exc:
            raise GoogleSheetsExportError(
                "Google service-account authorization failed") from exc
        token = str(getattr(credentials, "token", "") or "")
        service_email = str(getattr(credentials, "service_account_email", "") or "").casefold()
        if not token or not service_email:
            raise GoogleSheetsExportError(
                "Google service-account credentials lack a token or account email")

        headers = {"Authorization": f"Bearer {token}"}
        async with self.client_factory(
            timeout=self.timeout,
            follow_redirects=False,
        ) as client:
            created = await self._request(
                client, "POST", f"{SHEETS_API}/spreadsheets",
                headers=headers,
                json={"properties": {"title": str(title)}},
            )
            spreadsheet_id = str(created.get("spreadsheetId") or "")
            if not spreadsheet_id:
                raise GoogleSheetsExportError(
                    "Google Sheets did not return a spreadsheet ID")
            try:
                if export_id:
                    marker_response = await self._request(
                        client, "PATCH",
                        f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}",
                        headers=headers,
                        params={"fields": "id,appProperties"},
                        json={"appProperties": {"export_id": export_id}},
                        retryable=True,
                    )
                    if (marker_response.get("appProperties") or {}).get("export_id") != export_id:
                        raise GoogleSheetsExportError(
                            "Google Drive did not confirm the export marker")

                for row_start in range(0, len(rows), MAX_WRITE_ROWS):
                    row_chunk = rows[row_start:row_start + MAX_WRITE_ROWS]
                    await self._request(
                        client, "POST",
                        f"{SHEETS_API}/spreadsheets/{quote(spreadsheet_id, safe='')}:batchUpdate",
                        headers=headers,
                        json={"requests": [{"updateCells": {
                            "start": {"sheetId": 0, "rowIndex": row_start,
                                      "columnIndex": 0},
                            "rows": [{"values": [
                                {"userEnteredValue": _cell_value(cell)} for cell in row
                            ]} for row in row_chunk],
                            "fields": "userEnteredValue",
                        }}]},
                        retryable=True,
                    )

                await self._request(
                    client, "POST",
                    f"{SHEETS_API}/spreadsheets/{quote(spreadsheet_id, safe='')}:batchUpdate",
                    headers=headers,
                    json={"requests": _sheet_format_requests(len(rows))},
                    retryable=True,
                )

                for email in editors:
                    await self._request(
                        client, "POST",
                        f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}/permissions",
                        headers=headers,
                        params={"sendNotificationEmail": "false"},
                        json={"type": "user", "role": "writer", "emailAddress": email},
                    )

                metadata = await self._request(
                    client, "GET",
                    f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}",
                    headers=headers,
                    params={"fields": "id,name,owners(emailAddress),appProperties"},
                    retryable=True,
                )
                if export_id and (metadata.get("appProperties") or {}).get("export_id") != export_id:
                    raise GoogleSheetsExportError(
                        "Google Drive export marker changed during export")
                permissions = await self._list_permissions(
                    client, spreadsheet_id, headers)

                owners = metadata.get("owners") or []
                owner_email = str((owners[0] if owners else {}).get("emailAddress") or "").casefold()
                if owner_email != service_email:
                    raise GoogleSheetsExportError(
                        "Google spreadsheet owner does not match the configured service account")
                if any(str(row.get("type") or "").casefold() in {"anyone", "domain"}
                       for row in permissions):
                    raise GoogleSheetsExportError(
                        "Google spreadsheet has a public or domain-wide permission")
                allowed_emails = {service_email, *editors}
                unexpected = [row for row in permissions
                              if str(row.get("type") or "").casefold() != "user"
                              or str(row.get("emailAddress") or "").casefold()
                              not in allowed_emails]
                if unexpected:
                    raise GoogleSheetsExportError(
                        "Google spreadsheet has an unconfigured user or group permission")
                granted = {
                    str(row.get("emailAddress") or "").casefold()
                    for row in permissions
                    if str(row.get("type") or "").casefold() == "user"
                    and str(row.get("role") or "").casefold() in {"writer", "owner"}
                }
                missing = [email for email in editors if email not in granted]
                if missing:
                    raise GoogleSheetsExportError(
                        "Google Sheets did not confirm all configured editor permissions")
            except Exception as exc:
                if export_id:
                    await self._cleanup_if_owned(client, spreadsheet_id, export_id, headers)
                if isinstance(exc, GoogleSheetsExportError):
                    raise GoogleSheetsExportError(
                        str(exc), spreadsheet_id=spreadsheet_id) from exc
                raise GoogleSheetsExportError(
                    "Google spreadsheet export failed", spreadsheet_id=spreadsheet_id) from exc

        return GoogleDestination(
            spreadsheet_id=spreadsheet_id,
            spreadsheet_url=f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
            owner_email=owner_email,
            editor_emails=editors,
            permissions=permissions,
        )

    async def _cleanup_if_owned(self, client, spreadsheet_id: str,
                                export_id: str, headers: dict) -> bool:
        """Delete only a file whose Drive appProperties prove this export owns it."""
        try:
            metadata = await self._request(
                client, "GET",
                f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}",
                headers=headers,
                params={"fields": "id,appProperties"},
                retryable=True,
            )
            if (metadata.get("appProperties") or {}).get("export_id") != export_id:
                return False
            await self._request(
                client, "DELETE",
                f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}",
                headers=headers,
            )
            return True
        except GoogleSheetsExportError:
            return False

    async def _list_permissions(self, client, spreadsheet_id: str,
                                headers: dict) -> list[dict]:
        permissions = []
        page_token = ""
        seen_tokens = set()
        while True:
            params = {
                "pageSize": 100,
                "fields": "nextPageToken,permissions(id,type,emailAddress,role)",
            }
            if page_token:
                params["pageToken"] = page_token
            response = await self._request(
                client, "GET",
                f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}/permissions",
                headers=headers,
                params=params,
                retryable=True,
            )
            permissions.extend(response.get("permissions") or [])
            next_token = str(response.get("nextPageToken") or "")
            if not next_token:
                return permissions
            if next_token in seen_tokens:
                raise GoogleSheetsExportError(
                    "Google Drive repeated a permissions page token")
            seen_tokens.add(next_token)
            page_token = next_token

    async def _request(self, client, method: str, url: str, *,
                       retryable: bool = False, **kwargs) -> dict:
        attempts = MAX_API_RETRIES if retryable else 1
        for attempt in range(attempts):
            try:
                response = await client.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                if retryable and attempt + 1 < attempts:
                    delay = self.uniform(0.5, min(8.0, 2 ** attempt))
                    await self.sleep(delay)
                    continue
                raise GoogleSheetsExportError("Google API request failed") from exc

            if response.is_success:
                if not response.content:
                    return {}
                try:
                    value = response.json()
                except ValueError as exc:
                    raise GoogleSheetsExportError(
                        "Google API returned invalid JSON") from exc
                if not isinstance(value, dict):
                    raise GoogleSheetsExportError(
                        "Google API returned an unexpected response")
                return value

            retry_status = response.status_code == 429 or response.status_code >= 500
            if retryable and retry_status and attempt + 1 < attempts:
                retry_after = response.headers.get("retry-after", "")
                try:
                    delay = max(0.0, float(retry_after))
                except (TypeError, ValueError):
                    delay = self.uniform(0.5, min(8.0, 2 ** attempt))
                await self.sleep(delay)
                continue
            raise GoogleSheetsExportError(
                f"Google API returned HTTP {response.status_code}")
        raise GoogleSheetsExportError("Google API request failed after retries")


def _cell_value(cell: dict) -> dict:
    if cell == {}:
        return {}
    if not isinstance(cell, dict) or len(cell) != 1:
        raise GoogleSheetsExportError("Export cells must use one explicit Google value type")
    key, value = next(iter(cell.items()))
    if key == "stringValue" and isinstance(value, str):
        return {"stringValue": value}
    if key == "formulaValue" and isinstance(value, str) and value.startswith("="):
        return {"formulaValue": value}
    raise GoogleSheetsExportError("Export cell value has an unsupported type")


def _sheet_format_requests(row_count: int) -> list[dict]:
    requests = [
        {"updateSheetProperties": {
            "properties": {"sheetId": 0, "gridProperties": {"frozenRowCount": 1}},
            "fields": "gridProperties.frozenRowCount",
        }},
        {"repeatCell": {
            "range": {"sheetId": 0, "startRowIndex": 0, "endRowIndex": 1,
                      "startColumnIndex": 0, "endColumnIndex": len(HEADERS)},
            "cell": {"userEnteredFormat": {
                "backgroundColor": {"red": 0.14, "green": 0.21, "blue": 0.29},
                "textFormat": {"bold": True,
                               "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                "verticalAlignment": "MIDDLE",
                "wrapStrategy": "WRAP",
            }},
            "fields": "userEnteredFormat",
        }},
    ]
    widths = (140, 160, 160, 200, 320, 320, 140)
    requests.extend({"updateDimensionProperties": {
        "range": {"sheetId": 0, "dimension": "COLUMNS",
                  "startIndex": index, "endIndex": index + 1},
        "properties": {"pixelSize": width},
        "fields": "pixelSize",
    }} for index, width in enumerate(widths))
    requests.extend((
        {"updateDimensionProperties": {
            "range": {"sheetId": 0, "dimension": "ROWS",
                      "startIndex": 0, "endIndex": 1},
            "properties": {"pixelSize": 32},
            "fields": "pixelSize",
        }},
        {"updateDimensionProperties": {
            "range": {"sheetId": 0, "dimension": "ROWS",
                      "startIndex": 1, "endIndex": max(2, row_count)},
            "properties": {"pixelSize": 84},
            "fields": "pixelSize",
        }},
    ))
    return requests


def _load_credentials(path: str | Path):
    from google.oauth2 import service_account

    return service_account.Credentials.from_service_account_file(
        str(path), scopes=list(SCOPES))


def _refresh_credentials(credentials) -> None:
    from google.auth.transport.requests import Request

    credentials.refresh(Request())
