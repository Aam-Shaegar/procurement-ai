from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from procurement.domain.types import Allocation


class WorkbookExport:
    def generate(
        self, request_id: str, revision: int, scenario: str, rows: tuple[Allocation, ...]
    ) -> bytes:
        book = Workbook()
        sheet = book.active
        sheet.title = "Утверждённая корзина"
        sheet.freeze_panes = "D2"
        headers = [
            "Заявка",
            "Версия",
            "Сценарий",
            "Позиция",
            "Поставщик",
            "Артикул",
            "Упаковок",
            "Штук",
            "Товары, ₽",
            "Доставка, ₽",
            "Всего, ₽",
            "Прибытие",
        ]
        sheet.append(headers)
        for i, header in enumerate(headers, 1):
            cell = sheet.cell(1, i)
            cell.fill = PatternFill("solid", fgColor="123833")
            cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
            sheet.column_dimensions[get_column_letter(i)].width = max(16, len(header) + 6)
        sheet.column_dimensions["C"].width = 42
        for n, row in enumerate(rows, 2):
            values = (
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
            )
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
        output = BytesIO()
        book.save(output)
        return output.getvalue()
