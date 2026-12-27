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

METRIC = {"strength", "diameter", "length", "standard", "coating", "pitch"}
COMMON = {key: values for key, values in ALIASES.items() if key not in METRIC}
REFERENCE = ("код заказчика", "код потребности", "buyer code", "reference")
RESERVED = {alias for aliases in COMMON.values() for alias in aliases} | set(REFERENCE)


def layout_fields(attributes: tuple[str, ...], demand: bool) -> dict[str, tuple[str, ...]]:
    if not attributes:
        return ALIASES
    fields = {
        key: values
        for key, values in COMMON.items()
        if (key in {"name", "sku", "unit", "quantity"} if demand else key != "quantity")
    }
    if not demand:
        fields["reference"] = REFERENCE
    for i, name in enumerate(attributes, 1):
        fields[f"field_{i}"] = (name,)
    return fields
