from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from procurement.adapters.pilot import template as pilot_template
from procurement.adapters.study import comparison
from procurement.domain.catalog import CatalogSpec, Category
from procurement.domain.study import Study
from procurement.domain.types import Allocation, Revision
from procurement.service.exchange import OrderInfo


def title_row(sheet, headers: list[str]):
    sheet.freeze_panes = "B2"
    sheet.row_dimensions[1].height = 26
    for i, header in enumerate(headers, 1):
        letter = get_column_letter(i)
        col = sheet.column_dimensions[letter]
        col.width = 44 if header == "Наименование" else max(17, len(header) + 6)
        if header not in {"Количество", "Фасовка", "Цена", "Остаток"}:
            col.number_format = "@"
        cell = sheet.cell(1, i, header)
        cell.data_type = "s"
        cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="123833")
        cell.alignment = Alignment(vertical="center")


class WorkbookExport:
    def measurements(self, scope: str, day: date, lines: int, lists: int) -> bytes:
        return pilot_template(scope, day, lines, lists)

    def comparison(self, info: OrderInfo, data: Study) -> bytes:
        return comparison(info, data)

    def template(self, definition: Category | None, demand: bool, request: Revision | None) -> bytes:
        book = Workbook()
        sheet = book.active
        sheet.title = "Потребность" if demand else "Прайс"
        reference = ["Код", "Наименование", "Единица", "Количество"]
        price = ["Артикул", "Наименование", "Единица", "Фасовка", "Цена", "Остаток"]
        if definition:
            reference.extend(definition.fields)
            price.extend(["Код заказчика", *definition.fields])
        title_row(sheet, reference if demand else price)
        if request:
            source = book.create_sheet("Позиции заявки")
            title_row(source, reference)
            for index, line in enumerate(request.lines, 2):
                values: list = [line.code, line.name, line.unit, line.quantity]
                if isinstance(line.spec, CatalogSpec):
                    values.extend(value for _, value in line.spec.properties)
                for col, value in enumerate(values, 1):
                    cell = source.cell(index, col, value)
                    if isinstance(value, str):
                        cell.data_type = "s"
            source.auto_filter.ref = source.dimensions
        note = book.create_sheet("Как заполнить")
        note.column_dimensions["A"].width = 108
        details = [
            definition.name if definition else "Метрический крепёж",
            "Заполняйте первый лист с 2-й строки. Оставьте шапку и передайте значения без формул.",
            "Единица во всех строках — "
            + (definition.unit if definition else "шт")
            + ". Число единиц указывайте целым.",
            "Впишите уникальный код каждой позиции и нужное количество."
            if demand
            else "Фасовка — единиц в упаковке. Цена дана за упаковку. Остаток — в упаковках.",
        ]
        if definition:
            details.append("Заполните все характеристики с точным написанием значений и единиц.")
            if not demand:
                details.append(
                    "Перенесите код позиции из заявки в колонку «Код заказчика». Артикул принадлежит поставщику."
                )
        else:
            details.append(
                "Укажите в наименовании болт, размер и класс прочности, например Болт М8×40 8.8."
            )
        for i, text in enumerate(details, 1):
            cell = note.cell(i, 1, text)
            cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            note.row_dimensions[i].height = 35
            if i == 1:
                cell.font = Font(name="Calibri", bold=True, color="08765E", size=15)
        output = BytesIO()
        book.save(output)
        return output.getvalue()

    def generate(
        self,
        request_id: str,
        revision: int,
        scenario: str,
        rows: tuple[Allocation, ...],
        info: OrderInfo | None = None,
    ) -> bytes:
        book = Workbook()
        sheet = book.active
        sheet.title = "Утверждённая корзина"
        sheet.freeze_panes = "D2"
        lines = {line.code: line for line in info.request.lines} if info else {}
        definition = info.request.definition if info else None
        headers = [
            "Заявка",
            "Версия",
            "Сценарий",
            "Позиция",
            "Поставщик",
            "Артикул",
            "Упаковок",
            f"Количество, {definition.unit}" if definition else "Штук",
            "Товары, ₽",
            "Доставка, ₽",
            "Всего, ₽",
            "Прибытие",
        ]
        if info:
            headers.extend(["Наименование", "Единица"])
            if definition:
                headers.extend(definition.fields)
        sheet.append(headers)
        for i, header in enumerate(headers, 1):
            cell = sheet.cell(1, i)
            cell.fill = PatternFill("solid", fgColor="123833")
            cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
            sheet.column_dimensions[get_column_letter(i)].width = max(16, len(header) + 6)
        sheet.column_dimensions["C"].width = 42
        sheet.column_dimensions["E"].width = 26
        sheet.column_dimensions["F"].width = 24
        sheet.column_dimensions["M"].width = 46
        for n, row in enumerate(rows, 2):
            values: list = [
                request_id,
                revision,
                scenario,
                row.code,
                row.supplier,
                row.sku,
                row.packs,
                row.units,
                row.goods,
                row.delivery,
                row.goods + row.delivery,
                row.arrival,
            ]
            if info:
                line = lines[row.code]
                values.extend([line.name, line.unit])
                if isinstance(line.spec, CatalogSpec):
                    values.extend(value for _, value in line.spec.properties)
            for col, value in enumerate(values, 1):
                cell = sheet.cell(n, col, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                if isinstance(value, Decimal):
                    cell.number_format = "#,##0.00"
        sheet.auto_filter.ref = sheet.dimensions
        sheet.cell(len(rows) + 2, 10, "Итого, ₽").font = Font(bold=True)
        sheet.cell(
            len(rows) + 2, 11, sum(r.goods + r.delivery for r in rows)
        ).number_format = "#,##0.00"
        if info:
            details = book.create_sheet("Реквизиты заявки")
            details.column_dimensions["A"].width = 28
            details.column_dimensions["B"].width = 70
            details.sheet_view.showGridLines = False
            for index, (key, value) in enumerate(
                (
                    ("Компания", info.company),
                    ("Заявка", info.title),
                    ("Категория", definition.name if definition else "Метрический крепёж"),
                    ("Подразделение", info.division),
                    ("Склад", info.warehouse),
                    ("Код склада", info.request.warehouse),
                    ("Срок поставки", info.request.due.isoformat()),
                    ("Валюта", info.request.currency),
                ),
                1,
            ):
                details.row_dimensions[index].height = 24
                title = details.cell(index, 1, key)
                title.font = Font(name="Calibri", bold=True, color="123833")
                title.fill = PatternFill("solid", fgColor="DBF1E9")
                details.cell(index, 2, value).data_type = "s"
        output = BytesIO()
        book.save(output)
        return output.getvalue()
