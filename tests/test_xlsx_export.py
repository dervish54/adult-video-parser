from io import BytesIO

from openpyxl import load_workbook

from services.export_rows import ExportRow


HEADERS = [
    "Источник", "Сортировка", "Категория", "Тег",
    "Ссылка на медиа", "Ссылка на карточку", "Превью",
]


def test_xlsx_has_contract_columns_literal_text_and_image_formula_only_in_last_column():
    from services.xlsx_export import build_xlsx

    rows = [ExportRow(
        source="source", order="Новое", category="", tag="=1+1",
        media_url="https://cdn.example/v.mp4", page_url="https://site.example/card",
        preview_url="https://ik.example/blurred.jpg",
    )]

    workbook = load_workbook(BytesIO(build_xlsx(rows)), data_only=False)
    sheet = workbook.active

    assert [sheet.cell(1, column).value for column in range(1, 8)] == HEADERS
    assert sheet["D2"].value == "=1+1"
    assert sheet["D2"].data_type == "s"
    assert sheet["G2"].value == '=_xlfn.IMAGE("https://ik.example/blurred.jpg")'
    assert sheet["G2"].data_type == "f"
    assert all(sheet.cell(2, column).data_type == "s"
               for column in (1, 2, 4, 5, 6))
    assert sheet.freeze_panes == "A2"


def test_xlsx_leaves_missing_preview_blank_and_empty_selection_fields_empty():
    from services.xlsx_export import build_xlsx

    workbook = load_workbook(BytesIO(build_xlsx([ExportRow(
        source="source", order="Новое", category="", tag="", media_url="",
        page_url="https://site.example/card", preview_url="",
    )])))
    sheet = workbook.active

    assert sheet["C2"].value is None
    assert sheet["D2"].value is None
    assert sheet["G2"].value is None
