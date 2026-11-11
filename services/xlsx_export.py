"""Build the local XLSX artifact for a complete media export."""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from services.export_rows import ExportRow


HEADERS = [
    "Источник", "Сортировка", "Категория", "Тег",
    "Ссылка на медиа", "Ссылка на карточку", "Превью",
]
COLUMN_WIDTHS = (18, 22, 28, 36, 48, 48, 24)
PREVIEW_ROW_HEIGHT = 72


def build_xlsx(rows: list[ExportRow]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Полная выгрузка"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:G{max(1, len(rows) + 1)}"

    for index, header in enumerate(HEADERS, 1):
        cell = sheet.cell(row=1, column=index, value=header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24364B")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.column_dimensions[get_column_letter(index)].width = COLUMN_WIDTHS[index - 1]
    sheet.row_dimensions[1].height = 30

    for row_number, row in enumerate(rows, 2):
        values = [row.source, row.order, row.category, row.tag,
                  row.media_url, row.page_url]
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row=row_number, column=column)
            cell.value = str(value or "")
            cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=column < 5)
        preview = str(row.preview_url or "")
        if preview.startswith("https://"):
            formula_url = preview.replace('"', '""')
            cell = sheet.cell(row=row_number, column=7)
            cell.value = f'=_xlfn.IMAGE("{formula_url}")'
            cell.data_type = "f"
            cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.row_dimensions[row_number].height = PREVIEW_ROW_HEIGHT

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
