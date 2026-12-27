import re
from dataclasses import dataclass
from unicodedata import category, normalize

from procurement.domain.columns import RESERVED
from procurement.domain.errors import Failure

CATALOG_RULES = "catalog-1"


def label(value: str, limit: int = 96) -> str:
    if (
        not value.strip()
        or len(value) > limit
        or value != value.strip()
        or any(category(character).startswith("C") for character in value)
    ):
        raise Failure(f"Укажите название от 1 до {limit} знаков без управляющих символов")
    return " ".join(normalize("NFC", value).casefold().split())


def cell_value(value: str, limit: int = 256) -> str:
    text = normalize("NFC", value.strip())
    if len(text) > limit or any(category(character).startswith("C") for character in text):
        raise Failure(f"Значение может содержать до {limit} знаков без управляющих символов")
    return text


@dataclass(frozen=True, slots=True)
class Category:
    code: str
    name: str
    unit: str
    fields: tuple[str, ...]

    def __post_init__(self):
        object.__setattr__(self, "name", normalize("NFC", self.name))
        object.__setattr__(self, "unit", normalize("NFC", self.unit))
        object.__setattr__(self, "fields", tuple(normalize("NFC", key) for key in self.fields))
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", self.code) or self.code in {
            "all",
            "none",
            "fasteners",
        }:
            raise Failure(
                "Укажите другой код категории из латинских букв, цифр, дефисов и подчёркиваний"
            )
        if label(self.name) in {"крепёж", "крепеж", "метрический крепёж", "метрический крепеж"}:
            raise Failure("Для метрического крепежа предусмотрена отдельная категория")
        label(self.unit, 24)
        if not 1 <= len(self.fields) <= 8:
            raise Failure("Выберите от одной до восьми обязательных характеристик")
        keys = {label(name, 64).rstrip(".") for name in self.fields}
        if len(keys) != len(self.fields):
            raise Failure("Названия характеристик должны быть уникальными")
        for value in (self.name, self.unit, *self.fields):
            if value.startswith(("=", "+", "-", "@")):
                raise Failure("Название или единица не могут начинаться со знака формулы")
        if not all(keys) or keys.intersection(RESERVED):
            raise Failure("Характеристика совпадает с основной колонкой файла. Уточните её название")


@dataclass(frozen=True, slots=True)
class Assortment:
    categories: tuple[Category, ...] = ()
    active: tuple[str, ...] = ("fasteners",)
    default: str = "fasteners"

    def __post_init__(self):
        codes = {c.code for c in self.categories}
        names = {label(c.name) for c in self.categories}
        if len(codes) != len(self.categories) or len(names) != len(codes) or len(codes) > 100:
            raise Failure("Можно задать до 100 категорий с уникальными кодами и названиями")
        if (
            self.default not in self.active
            or set(self.active) - codes - {"fasteners"}
            or len(self.active) != len(set(self.active))
        ):
            raise Failure("Выберите действующую категорию по умолчанию")

    def get(self, code: str, *, active: bool = True) -> Category | None:
        if active and code not in self.active:
            raise Failure("Категория недоступна для новой заявки. Проверьте настройки компании", 409)
        if code == "fasteners":
            return None
        match = next((c for c in self.categories if c.code == code), None)
        if not match:
            raise Failure("Нет такой категории у компании", 404)
        return match

    def replace_by(self, updated: Assortment) -> None:
        if not set(self.categories).issubset(updated.categories):
            raise Failure(
                "Сохраните действующие описания категорий. Для новой структуры добавьте отдельную категорию",
                409,
            )


@dataclass(frozen=True, slots=True)
class CatalogSpec:
    category: str
    unit: str
    reference: str
    properties: tuple[tuple[str, str], ...]

    def __post_init__(self):
        if (
            not self.category
            or self.category == "fasteners"
            or not self.unit
            or cell_value(self.unit, 24) != self.unit
            or cell_value(self.reference, 96) != self.reference
            or not 1 <= len(self.properties) <= 8
            or len({key for key, _ in self.properties}) != len(self.properties)
            or any(
                not key or cell_value(key, 64) != key or cell_value(value) != value
                for key, value in self.properties
            )
        ):
            raise Failure("Проверьте код, единицу и свойства товара")

    def fits(self, definition: Category) -> bool:
        return (
            self.category == definition.code
            and self.unit == definition.unit
            and tuple(key for key, _ in self.properties) == definition.fields
        )
