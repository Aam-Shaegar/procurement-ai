from dataclasses import dataclass
from decimal import Decimal
from typing import Literal
from unicodedata import category, normalize

from procurement.domain.types import Failure, Policy, valid_amount


def label(value: str, limit: int = 96) -> str:
    if (
        not value.strip()
        or len(value) > limit
        or value != value.strip()
        or any(category(character).startswith("C") for character in value)
    ):
        raise Failure(f"Укажите название от 1 до {limit} знаков без управляющих символов")
    return " ".join(normalize("NFC", value).casefold().split())


@dataclass(frozen=True, slots=True)
class Supplier:
    name: str
    freight: Decimal | None = None
    included: bool = True
    vat: int = 0
    currency: Literal["RUB", "USD", "EUR", "CNY"] = "RUB"
    order_min: Decimal = Decimal(0)

    def __post_init__(self):
        label(self.name)
        if (
            self.freight is not None
            and not valid_amount(self.freight)
            or not valid_amount(self.order_min)
            or type(self.vat) is not int
            or not 0 <= self.vat <= 100
            or type(self.included) is not bool
            or self.currency not in {"RUB", "USD", "EUR", "CNY"}
        ):
            raise Failure("Уточните валюту, доставку, минимум и условия НДС для поставщика")


@dataclass(frozen=True, slots=True)
class Preferences:
    suppliers: tuple[Supplier, ...] = ()
    restricted: bool = False
    onec: bool = True
    policy: Policy = Policy()

    def __post_init__(self):
        if type(self.restricted) is not bool or type(self.onec) is not bool:
            raise Failure("Укажите режимы работы со справочником и 1С")
        if self.restricted and not self.suppliers:
            raise Failure("Добавьте поставщика перед ограничением справочника")
        if len(self.suppliers) > 500:
            raise Failure("В справочнике может быть до 500 поставщиков")
        if len({label(v.name) for v in self.suppliers}) != len(self.suppliers):
            raise Failure("Проверьте повторяющиеся названия поставщиков")

    def validate_request(self, suppliers: tuple[str, ...]) -> None:
        if len({label(name) for name in suppliers}) != len(suppliers):
            raise Failure("Не повторяйте поставщика в заявке")
        if self.restricted and set(suppliers) - {v.name for v in self.suppliers}:
            raise Failure("Выберите поставщиков из справочника компании", 409)
