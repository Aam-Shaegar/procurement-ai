import re
from dataclasses import dataclass, fields
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import cast

from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation

from procurement.adapters.results import NAVY, TEAL, page, row
from procurement.domain.pilot import Method, Observation, PilotReport, Source
from procurement.service.imports import Reader

FIELDS = tuple(field.name for field in fields(Observation))
RUSSIAN = (
    "Источник",
    "Случай",
    "Способ",
    "Идентификатор набора",
    "Дата цен",
    "Строк заявки",
    "Прайсов",
    "Спорных строк",
    "Активное время, с",
    "Заказов",
    "Ошибочных заказов",
    "Пропущено предложений",
    "Расхождений",
)
SHEET = "Замеры"
ORIGINS = {"Учебные": "synthetic", "Закрытые": "closed"}
METHODS = {"Вручную": "manual", "В кабинете": "cabinet"}


def parse(row: list[str]) -> Observation:
    if len(row) != len(FIELDS):
        raise ValueError("Заполните все 13 столбцов")
    source, case, method, scope, day, *numbers = (item.strip() for item in row)
    try:
        stamp = date.fromisoformat(day)
        if stamp.isoformat() != day or stamp.year < 1900:
            raise ValueError
    except ValueError:
        raise ValueError("Укажите дату цен с 1900 года в формате ГГГГ-ММ-ДД") from None
    for name, value in zip(RUSSIAN[5:], numbers, strict=True):
        if not re.fullmatch(r"[0-9]{1,9}", value):
            raise ValueError(f"В столбце «{name}» нужно целое число")
    return Observation(
        cast(Source, ORIGINS.get(source, source)),
        case,
        cast(Method, METHODS.get(method, method)),
        scope,
        stamp,
        *map(int, numbers),
    )


def observations(reader: Reader, data: bytes, name: str) -> list[Observation]:
    sheet = "CSV" if Path(name).suffix.lower() == ".csv" else SHEET
    rows = reader.read(data, name, sheet)[sheet]
    if not rows or tuple(rows[0]) not in (FIELDS, RUSSIAN):
        raise ValueError("Проверьте заголовок и порядок полей в первой строке")
    result: list[Observation] = []
    for line, cells in enumerate(rows[1:], 2):
        if not any(cells):
            continue
        if len(result) >= 2000:
            raise ValueError("Допустимо не более 1 000 пар наблюдений")
        try:
            result.append(parse(cells))
        except ValueError as error:
            raise ValueError(f"Недопустимые поля в строке {line}. {error}") from None
    return result


def dump(book: Workbook) -> bytes:
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def template(
    scope: str = "", day: date | None = None, lines: int | None = None, lists: int | None = None
) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = SHEET
    page(sheet, [20, 15, 19, 38, 19, 14, 14, 15, 18, 14, 16, 21, 17])
    row(sheet, 1, RUSSIAN, NAVY, 42)
    for index, method in enumerate(METHODS, 2):
        data = (
            None,
            "C01",
            method,
            scope,
            day.isoformat() if day else None,
            lines,
            lists,
            *([None] * 6),
        )
        row(sheet, index, data, height=62)
    for column in ("B", "D", "E"):
        sheet.column_dimensions[column].number_format = "@"
    for column, choices in (("A", ORIGINS), ("C", METHODS)):
        rule = DataValidation(type="list", formula1='"' + ",".join(choices) + '"', allow_blank=False)
        rule.showErrorMessage = True
        rule.error = "Выберите значение из списка"
        sheet.add_data_validation(rule)
        rule.add(f"{column}2:{column}2001")
    sheet.freeze_panes = "D2"
    sheet.print_title_rows = "1:1"
    note = book.create_sheet("Как заполнить")
    page(note, [32, 90])
    row(note, 1, ("Пилот", "Два независимых замера на одну закупку"), NAVY, 38)
    items = (
        (
            "С чего начать",
            "Заполняйте лист «Замеры». Для каждой новой закупки скопируйте обе строки и задайте следующий код C02, C03 и далее. До 1 000 пар.",
        ),
        (
            "Источник",
            "Выберите одно значение на весь лист. «Учебные» для примера. «Закрытые» только для подтверждённых данных завершённых закупок с разрешением компании.",
        ),
        (
            "Случай и способ",
            "Один код C и от 2 до 12 цифр для обоих способов. По одной строке «Вручную» и «В кабинете». Не записывайте имена, цены и названия компаний.",
        ),
        (
            "Идентификатор набора",
            "Сверьте одинаковые файлы и условия для обоих исполнителей. Скопируйте 64 символа из B25 листа «Сравнение» разбора этой закупки в обе строки.",
        ),
        (
            "Дата цен и объём",
            "Совпадают для обоих способов. Формат даты ГГГГ-ММ-ДД. Строк заявки и прайсов должно быть больше нуля. Спорные строки заранее определяет эксперт.",
        ),
        (
            "Активное время",
            "Укажите секунды работы закупщика, включая исправления и сверку. Исключите пассивное ожидание и не складывайте пересекающиеся отрезки.",
        ),
        (
            "Заказы и ошибки",
            "Сколько заказов подготовлено и сколько из них содержат хотя бы одну ошибку. Заполняйте после проверки обоих способов по одному эталону.",
        ),
        (
            "Пропуски и расхождения",
            "Укажите число пропущенных пригодных предложений и число обнаруженных расхождений. При отсутствии поставьте 0. Все числа целые, без формул.",
        ),
        (
            "Проверка",
            "Владелец или руководитель загружает эту книгу в «Аналитика» → «Пилот». Сохраните исходные измерения и отчёт в закрытом месте.",
        ),
    )
    for n, item in enumerate(items, 2):
        row(note, n, item, height=62)
    return dump(book)


def report(result: PilotReport) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Результат"
    page(sheet, [45, 28, 28])
    sheet.merge_cells("A1:C1")
    training = result.source == "synthetic"
    title = (
        "Учебный пример · результат пилота не определён"
        if training
        else "Закрытые закупки · источник указан участником"
    )
    row(sheet, 1, (title,), NAVY, 42)
    row(sheet, 2, ("Сопоставимых закупок", result.pairs, None), TEAL)
    row(sheet, 3, ("Показатель", "Вручную", "В кабинете"), NAVY, 34)
    fields = (
        ("Активное время, с", "active_seconds"),
        ("Подготовлено заказов", "orders"),
        ("Из них ошибочных", "wrong"),
        ("Ошибочные заказы, %", "orders_wrong_percent"),
        ("Пропущено предложений", "missed"),
        ("Выявлено расхождений", "differences"),
    )
    for n, (label, field) in enumerate(fields, 4):
        row(sheet, n, (label, getattr(result.manual, field), getattr(result.cabinet, field)))
    row(sheet, 10, ("Сэкономлено времени, с", result.saved_seconds, None), TEAL)
    row(sheet, 11, ("Сокращение времени, %", result.reduction_percent, None), TEAL)
    outcome = "Не оценивается" if training else "Выполнен" if result.pilot_target else "Не выполнен"
    row(sheet, 12, ("Критерий пилота по числам", outcome, None), NAVY, 32)
    for n, text in enumerate(
        (
            "Цель — не менее 30% сокращения суммарного активного времени без роста числа ошибочных заказов. Сравнение проводится до округления.",
            "При отрицательном значении времени затрачено больше. Расхождения проверяет эксперт. Достоверность и полноту исходных сведений подтверждают участники пилота.",
            "Отчёт не подтверждает фактическую экономию денег и не заменяет решение о внедрении.",
        ),
        13,
    ):
        sheet.merge_cells(start_row=n, start_column=1, end_row=n, end_column=3)
        row(sheet, n, (text,), height=55)
    return dump(book)


@dataclass(frozen=True)
class PilotFiles:
    reader: Reader

    def read(self, data: bytes, name: str) -> list[Observation]:
        return observations(self.reader, data, name)

    def template(self) -> bytes:
        return template()

    def export(self, result: PilotReport) -> bytes:
        return report(result)
