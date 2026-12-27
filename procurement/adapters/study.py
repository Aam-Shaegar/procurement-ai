from io import BytesIO

from openpyxl import Workbook

from procurement.adapters.results import NAVY, TEAL, page, row
from procurement.domain.errors import Failure
from procurement.domain.study import Study
from procurement.service.exchange import OrderInfo

STATUS = {
    "optimal": "Подтверждённый оптимум по заданным условиям",
    "current": "Порядок по приоритету",
    "feasible": "Допустимый вариант, оптимальность не доказана",
    "incomplete": "Стоимость неполная",
    "partial": "Есть непокрытая потребность",
    "infeasible": "Нет допустимого варианта",
    "timeout": "Время вышло",
}
OBJECTIVES = {"cost": "Стоимость", "current": "Порядок по приоритету", "suppliers": "Число поставщиков"}
TITLE = "Разбор закрытой закупки · Не является заказом"


def table(book: Workbook, name: str, headers: tuple, widths: list[int], items):
    sheet = book.create_sheet(name)
    page(sheet, widths)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    row(sheet, 1, (TITLE,), NAVY, 32)
    row(sheet, 2, headers, TEAL, 33)
    for index, item in enumerate(items, 3):
        row(sheet, index, item, height=42)
    sheet.freeze_panes = "B3"
    sheet.print_title_rows = "1:2"
    sheet.auto_filter.ref = "A2:" + sheet.dimensions.split(":")[-1]


def comparison(info: OrderInfo, data: Study) -> bytes:
    request = info.request
    if not request.pilot_date:
        raise Failure("Укажите историческую заявку", 409)
    book = Workbook()
    sheet = book.active
    sheet.title = "Сравнение"
    page(sheet, [36, 92])
    sheet.merge_cells("A1:B1")
    row(sheet, 1, (TITLE,), NAVY, 39)
    result = data.result
    count = len(result.reasons)
    summary = (
        ("Компания", info.company),
        ("Заявка", f"{request.id} · {info.title} · версия {request.number}"),
        ("Дата цен", request.pilot_date.strftime("%d.%m.%Y")),
        ("Срок поставки", request.due.strftime("%d.%m.%Y")),
        ("Склад", f"{info.warehouse} · {info.division}"),
        ("Категория", request.definition.name if request.definition else "Метрический крепёж"),
        ("Строк потребности", len(request.lines)),
        ("Прайсов принято", len(data.prices)),
        ("Не загружены", ", ".join(data.missing) or "Загружены все"),
        ("Ошибок импорта", sum(p["errors"] for p in data.prices)),
        ("Расчёт", data.scenario),
        ("Цель", OBJECTIVES[data.policy.objective]),
        ("Статус", STATUS.get(result.status, result.status)),
        ("Излишек, допуск", f"{data.policy.tolerance}%"),
        ("Делить строку", "Да" if data.policy.split else "Нет"),
        ("Штраф за единицу", data.policy.penalty),
        ("Стоимость выбранных строк", result.total.amount),
        ("По приоритету", data.baseline),
        ("Разница к приоритету", data.difference),
        (
            "Условия сравнения",
            "Разница по предложениям на историческую дату. Это расчётная величина. Данные фактической приёмки в неё не входят.",
        ),
        (
            "Если разницы нет",
            "Нужны все прайсы без ошибок импорта, полная стоимость, покрытие всех позиций и вариант по приоритету с теми же условиями.",
        ),
        (
            "Отклонённые предложения",
            f"Причин в расчёте {count}. В книге приведены первые {min(count, 500)}.",
        ),
        ("SHA-256 файла потребности", data.demand_digest),
        ("Набор для пилота · scope", data.scope),
        ("Расчёт по приоритету · ID", data.reference or "Нет сопоставимого варианта"),
    )
    for n, item in enumerate(summary, 2):
        row(
            sheet, n, item, TEAL if n in (20, 25) else "", height=46 if isinstance(item[1], str) else 26
        )
    sheet.freeze_panes = "B2"
    sheet.page_setup.orientation = "portrait"
    sheet.page_setup.fitToHeight = 1
    table(
        book,
        "Прайсы",
        ("Поставщик", "Срок цены", "Поставка", "Строк", "Ошибок", "SHA-256 файла"),
        [33, 21, 21, 16, 16, 73],
        (
            (
                p["terms"]["supplier"],
                p["terms"]["valid"],
                p["terms"]["arrival"],
                p["processed"],
                p["errors"],
                p["digest"],
            )
            for p in data.prices
        ),
    )
    table(
        book,
        "Потребность",
        ("Код", "Наименование", "Единица", "Количество", "Не покрыто"),
        [24, 62, 20, 20, 20],
        (
            (line.code, line.name, line.unit, line.quantity, result.uncovered.get(line.code, 0))
            for line in request.lines
        ),
    )
    table(
        book,
        "Результат",
        ("Код", "Поставщик", "Артикул", "Упаковок", "Единиц", "Товары", "Доставка", "Итого"),
        [24, 36, 26, 17, 17, 24, 24, 24],
        (
            (r.code, r.supplier, r.sku, r.packs, r.units, r.goods, r.delivery, r.goods + r.delivery)
            for r in result.rows
        ),
    )
    table(
        book,
        "Причины",
        ("Строка и предложение", "Почему не вошло"),
        [54, 92],
        sorted(result.reasons.items())[:500],
    )
    output = BytesIO()
    book.save(output)
    return output.getvalue()
