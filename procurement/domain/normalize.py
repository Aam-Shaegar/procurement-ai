import re
import unicodedata
from decimal import Decimal, InvalidOperation

from procurement.domain.imports import Layout, Parsed, Terms
from procurement.domain.types import Failure, Line, Money, Offer, Specification

ALIASES = {
    "sku": ("артикул", "арт", "sku", "код", "код товара"),
    "name": ("название", "наименование", "номенклатура", "товар", "name"),
    "pack": ("упаковка", "фасовка", "штук в упаковке", "шт/уп", "pack"),
    "price": ("цена", "цена упаковки", "цена за упаковку", "price"),
    "quantity": ("количество", "потребность", "кол-во", "quantity"),
    "unit": ("единица", "ед", "ед. изм", "unit"),
    "stock": ("остаток", "наличие", "упаковок в наличии", "stock"),
    "strength": ("класс", "класс прочности", "strength"),
    "diameter": ("диаметр", "diameter"),
    "length": ("длина", "length"),
    "standard": ("стандарт", "standard"),
    "coating": ("покрытие", "coating"),
    "pitch": ("шаг", "шаг резьбы", "pitch"),
    "minimum": ("минимум", "minimum"),
    "step": ("кратность", "step"),
}
TITLE = {field: values[0].capitalize() for field, values in ALIASES.items()}
LOOKUP = {alias: field for field, aliases in ALIASES.items() for alias in aliases}
SIZE = re.compile(r"(?<!\w)m\s*(\d{1,3})\s*x\s*(?:(\d+(?:[.,]\d+)?)\s*x\s*)?(\d{1,4})(?![\d.,])")
GRADE = re.compile(r"(?<![\d.,])(?:[3-9]|10|12)[.,][0-9](?!\d)")
STANDARD = re.compile(r"\b(din|iso|гост)\s*[- ]?\s*(\d+(?:-\d+)?)\b")


def normalized(text: str) -> str:
    return " ".join(
        unicodedata.normalize("NFKC", text)
        .casefold()
        .replace("ё", "е")
        .translate(str.maketrans("мх×", "mxx"))
        .split()
    )


def preview(sheets: dict[str, list[list[str]]]) -> list[dict]:
    result = []
    for sheet, rows in sheets.items():
        best: dict[str, int] = {}
        header = 1
        for n, row in enumerate(rows[:25], 1):
            mapping = {}
            duplicates = set()
            for i, cell in enumerate(row):
                field = LOOKUP.get(cell.strip().casefold().rstrip("."))
                if field:
                    if field in mapping:
                        duplicates.add(field)
                    mapping[field] = i
            for field in duplicates:
                del mapping[field]
            if len(mapping) > len(best):
                best = mapping
                header = n
        if rows:
            result.append(
                {
                    "sheet": sheet,
                    "header": header,
                    "mapping": best,
                    "headers": rows[header - 1],
                    "sample": rows[:28],
                }
            )
    if not result:
        raise Failure("Нет заполненных листов")
    return sorted(result, key=lambda r: -len(r["mapping"]))


def address(column: int, row: int) -> str:
    prefix = ""
    column += 1
    while column:
        column, digit = divmod(column - 1, 26)
        prefix = chr(65 + digit) + prefix
    return prefix + str(row)


def validate_layout(layout: Layout, rows: list[list[str]], demand: bool = False) -> list[str]:
    needed = {"sku", "name", "quantity"} if demand else {"sku", "name", "price", "pack", "stock"}
    missing = needed - layout.mapping.keys()
    if missing:
        raise Failure("Назначьте колонки: " + ", ".join(TITLE[k] for k in sorted(missing)))
    if (
        layout.mapping.keys() - ALIASES.keys()
        or len(rows) <= layout.header
        or max(layout.mapping.values()) >= len(rows[layout.header - 1])
    ):
        raise Failure("Проверьте номера колонок и шапку")
    return rows[layout.header - 1]


def number(value: str) -> Decimal:
    raw = value.replace(" ", "").replace("\u00a0", "").replace(",", ".").removesuffix("₽")
    if not re.fullmatch(r"\d{1,12}(?:\.\d{1,6})?", raw):
        raise ValueError
    return Decimal(raw)


def count(value: str) -> int:
    amount = number(value)
    if amount != int(amount):
        raise ValueError
    return int(amount)


def fields(row: list[str], layout: Layout) -> dict[str, str]:
    return {key: row[col].strip() if col < len(row) else "" for key, col in layout.mapping.items()}


def standard_code(value: str) -> str:
    value = normalized(value)
    match = STANDARD.fullmatch(value)
    return match[1] + match[2] if match else value.replace(" ", "")


def specification(values: dict[str, str]) -> Specification:
    title = normalized(values["name"])
    sizes = {match.groups() for match in SIZE.finditer(title)}
    grades = {match[0].replace(",", ".") for match in GRADE.finditer(SIZE.sub(" ", title))}
    standards = {standard_code(match[0]) for match in STANDARD.finditer(title)}
    if len(sizes) > 1 or len(grades) > 1 or len(standards) > 1:
        raise Failure("Неоднозначные размер, класс или стандарт. Разделите варианты по строкам")
    diameter, pitch, length = next(iter(sizes), ("", "", ""))
    kind = "болт" if re.search(r"\b(болт|bolt|болты)\b", title) else ""
    if re.search(r"\b(винт|гайка|шуруп|шайба|screw|nut)\b", title):
        kind = "другой крепёж"
    raw = {
        "diameter": diameter,
        "length": length,
        "pitch": pitch or "",
        "strength": next(iter(grades), ""),
        "standard": next(iter(standards), ""),
    }
    for key, extracted in raw.items():
        source = values.get(key, "") or extracted
        if extracted and source != extracted:
            if key == "standard":
                same = standard_code(source) == extracted
            elif key == "strength":
                same = source.replace(",", ".") == extracted
            else:
                same = number(source) == number(extracted)
            if not same:
                raise Failure(f"{TITLE[key]}: расходятся название и колонка")
        raw[key] = source.replace(",", ".")
    if raw["strength"] and not GRADE.fullmatch(raw["strength"]):
        raise Failure("Проверьте класс прочности")
    return Specification(
        kind,
        count(raw["diameter"]) if raw["diameter"] else None,
        count(raw["length"]) if raw["length"] else None,
        raw["strength"] or None,
        standard_code(raw["standard"]),
        normalized(values.get("coating", "")),
        number(raw["pitch"]) if raw["pitch"] else None,
    )


def pieces(value: str, unit: str) -> int:
    key = unit.casefold().rstrip(".")
    if key in {"тыс", "тыс. шт", "тыс шт"}:
        amount = number(value) * 1000
        if int(amount) == amount:
            return int(amount)
    if key in {"", "шт", "штука", "штук", "pcs"}:
        return count(value)
    raise Failure("Нужны штуки или тыс. шт с явным коэффициентом")


def demand_lines(layout: Layout, rows: list[list[str]], file_id: str) -> tuple[Line, ...]:
    validate_layout(layout, rows, True)
    result = []
    for n, row in enumerate(rows[layout.header :], layout.header + 1):
        if not any(row):
            continue
        data = fields(row, layout)
        try:
            if any(v.startswith("=") for v in data.values()):
                raise Failure("Замените формулы проверенными значениями")
            if len(data["sku"]) > 96:
                raise Failure("Код потребности должен содержать не более 96 символов")
            spec = specification(data)
            if spec.kind != "болт" or not all((spec.diameter, spec.length, spec.strength)):
                raise Failure("Для эталона укажите болт, размер и класс")
            result.append(
                Line(
                    data["sku"],
                    data["name"],
                    pieces(data["quantity"], data.get("unit", "")),
                    spec,
                    source=f"{file_id}/{layout.sheet}!{address(layout.mapping['quantity'], n)}",
                )
            )
        except (Failure, ValueError, InvalidOperation) as error:
            raise Failure(
                f"{layout.sheet}, строка {n}: {str(error) or 'проверьте количество и размеры'}"
            ) from error
    if not result or len(result) > 10000:
        raise Failure("Нужно от 1 до 10 000 строк")
    return tuple(result)


def parse_offer(
    row: list[str], layout: Layout, terms: Terms, warehouse: str, batch: str, n: int
) -> Parsed:
    values = fields(row, layout)
    issues = []

    def issue(field: str, message: str):
        issues.append(
            {
                "sheet": layout.sheet,
                "cell": address(layout.mapping[field], n),
                "field": field,
                "value": values[field],
                "message": message,
            }
        )

    for key, value in values.items():
        if value.startswith("="):
            issue(key, "Формула. Уточните и загрузите проверенное значение")
    if any(error["field"] != "price" for error in issues):
        return Parsed(n, row, None, issues)
    price = None
    if not issues:
        try:
            amount = number(values["price"])
            if amount <= 0:
                raise ValueError
            price = Money(amount, terms.currency)
        except ValueError, Failure, InvalidOperation:
            issue("price", "Уточните положительную цену за упаковку с точностью до копейки")
    field = "name"
    try:
        spec = specification(values)
        field = "pack"
        pack = pieces(values[field], values.get("unit", ""))
        if not 1 <= pack <= 100_000_000:
            raise ValueError
        field = "stock"
        stock = count(values[field])
        if stock > 100_000_000:
            raise ValueError
        field = "minimum"
        minimum = count(values.get(field, "1"))
        if not 1 <= minimum <= 100_000_000:
            raise ValueError
        field = "step"
        step = count(values.get(field, "1"))
        if not 1 <= step <= 100_000_000:
            raise ValueError
        field = "sku"
        if not values[field] or len(values[field]) > 256:
            raise Failure("Укажите артикул поставщика длиной до 256 символов")
        source = f"{layout.sheet}!{address(layout.mapping['price'], n)}"
        offer = Offer(
            f"{batch}:{n}",
            terms.supplier,
            values["sku"],
            values["name"],
            spec,
            warehouse,
            terms.valid,
            terms.arrival,
            pack,
            price,
            terms.freight,
            stock,
            minimum,
            step,
            terms.vat,
            terms.included,
            terms.order_min,
            source,
        )
    except (ValueError, Failure, InvalidOperation) as error:
        issue(field if field in layout.mapping else "name", str(error) or "Исправьте целое количество")
        offer = None
    return Parsed(n, row, offer, issues)
