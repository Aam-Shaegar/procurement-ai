from datetime import date
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

from procurement.domain.reporting import PeriodReport, Results

NAVY = "123833"
TEAL = "007864"
SAND = "E7F5EF"
RUB = '#,##0.00" ₽";[Red](#,##0.00)" ₽";0.00" ₽"'
FIELDS = (
    "План",
    "Факт",
    "Закрыто заявок",
    "Сопоставимо",
    "Без базы",
    "Другой объём",
    "Опоздало строк",
    "База сравнения",
    "Факт сравнения",
    "Экономия",
)


def values(data: Results) -> tuple:
    return (
        data.planned,
        data.actual,
        data.completed,
        data.comparable,
        data.without_baseline,
        data.different_volume,
        data.late,
        data.baseline,
        data.matched_actual,
        data.savings,
    )


def page(sheet, widths: list[int]) -> None:
    sheet.sheet_view.showGridLines = False
    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.tabColor = TEAL
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width


def row(sheet, index: int, items: tuple, fill: str = "", height: int = 24) -> None:
    sheet.row_dimensions[index].height = height
    for position, item in enumerate(items, 1):
        cell = sheet.cell(index, position, item)
        if isinstance(item, str):
            cell.data_type = "s"
        elif isinstance(item, Decimal):
            cell.number_format = RUB
        elif isinstance(item, date):
            cell.number_format = "mmm yyyy"
        cell.alignment = Alignment(vertical="center", wrap_text=isinstance(item, str), indent=1)
        cell.font = Font(name="Calibri", color="FFFFFF" if fill else NAVY, bold=bool(fill), size=11)
        background = fill or (SAND if index % 2 == 0 else "F5FAF8")
        cell.fill = PatternFill(patternType="solid", fgColor=background)


def period_workbook(report: PeriodReport) -> bytes:
    book = Workbook()
    summary = book.active
    summary.title = "Итоги"
    page(summary, [29, 32, 3, *([13] * 8)])
    summary.merge_cells("A1:K1")
    row(summary, 1, (report.company,), NAVY, 42)
    row(summary, 2, ("Период", f"{report.start:%d.%m.%Y} — {report.end:%d.%m.%Y}"), TEAL)
    row(summary, 3, ("Сформировано", f"{report.as_of:%d.%m.%Y}"), NAVY)
    for i, pair in enumerate(zip(FIELDS, values(report.totals), strict=True), 5):
        row(summary, i, pair, TEAL if i == 14 else "")
    months = book.create_sheet("По месяцам")
    page(months, [20, 25, 25, *([19] * 5), 25, 25, 25])
    row(months, 1, ("Месяц", *FIELDS), NAVY, 34)
    for index, entry in enumerate(report.months, 2):
        row(months, index, (entry.month, *values(entry.totals)))
    months.freeze_panes = "B2"
    months.print_title_rows = "1:1"
    months.auto_filter.ref = months.dimensions
    if report.totals.completed:
        last = len(report.months) + 1
        chart = BarChart()
        chart.type = "col"
        chart.title = "План и факт по месяцам, ₽"
        chart.legend.position = "b"
        chart.width, chart.height = 18, 10
        chart.visible_cells_only = False
        chart.add_data(
            Reference(months, min_col=2, max_col=3, min_row=1, max_row=last), titles_from_data=True
        )
        chart.set_categories(Reference(months, min_col=1, min_row=2, max_row=last))
        chart.x_axis.numFmt = "mmm yy"
        for series, shade in zip(chart.series, ("91B4C4", TEAL), strict=True):
            series.graphicalProperties.solidFill = shade
            series.graphicalProperties.line.noFill = True
        summary.add_chart(chart, "D3")
    summary.print_area = "A1:K18"
    summary.page_setup.fitToHeight = 1
    notes = book.create_sheet("Как читать")
    page(notes, [27, 96])
    row(notes, 1, ("Показатель", "Расшифровка"), NAVY)
    explanations = (
        (
            "Период",
            "Обе даты включены. Месяц определяет регистрация первого комплекта актов по всем поставщикам в часовом поясе установки.",
        ),
        (
            "Суммы",
            "Все значения в рублях с налогом и доставкой. План относится к утверждённому сценарию. Факт учитывает последние версии актов.",
        ),
        (
            "Сопоставимо",
            "Есть вариант «По приоритету» на ту же дату и с теми же условиями. Заказанное количество получено без отклонений по каждой строке.",
        ),
        (
            "Без базы",
            "Подходящего варианта «По приоритету» нет. Эти заявки учтены здесь даже при расхождении объёмов.",
        ),
        (
            "Другой объём",
            "Есть база, но получено меньше или больше заказанного хотя бы по одной строке.",
        ),
        (
            "Опоздало строк",
            "Число строк с поставкой после обещанной даты. Опоздание само по себе не исключает заявку из сравнения.",
        ),
        (
            "Экономия",
            "База минус фактические расходы только сопоставимых заявок. Отрицательная сумма означает перерасход. Пустая ячейка означает отсутствие сравнения.",
        ),
        (
            "Исправления",
            "Новый акт заменяет сумму в месяце первого закрытия. При повторной выгрузке цифры за прошедшие месяцы могут измениться.",
        ),
    )
    for index, item in enumerate(explanations, 2):
        row(notes, index, item, height=52)
    output = BytesIO()
    book.save(output)
    return output.getvalue()
