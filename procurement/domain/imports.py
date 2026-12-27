from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from procurement.domain.types import Failure, Money, Offer, Pair, valid_amount


@dataclass(frozen=True)
class Terms:
    supplier: str
    valid: date
    arrival: date
    freight: Money | None
    included: bool
    vat: int
    currency: Literal["RUB", "USD", "EUR", "CNY"] = "RUB"
    order_min: Decimal = Decimal(0)

    def __post_init__(self):
        if (
            not self.supplier.strip()
            or not valid_amount(self.order_min)
            or type(self.included) is not bool
            or type(self.vat) is not int
            or not 0 <= self.vat <= 100
        ):
            raise Failure("Уточните поставщика, сумму минимума и налог")
        if self.freight and self.freight.currency != self.currency:
            raise Failure("Доставка и товары должны быть в одной валюте")


@dataclass(frozen=True)
class Layout:
    sheet: str
    header: int
    mapping: dict[str, int]

    def __post_init__(self):
        if (
            not self.sheet
            or not 1 <= self.header <= 25
            or len(set(self.mapping.values())) != len(self.mapping)
            or any(type(i) is not int or not 0 <= i < 64 for i in self.mapping.values())
        ):
            raise Failure("Проверьте шапку и назначьте разные колонки")


@dataclass(frozen=True)
class ImportCommand:
    request_id: str
    revision: int
    file_id: str
    digest: str
    layout: Layout
    terms: Terms
    accept_changes: bool = False


@dataclass(frozen=True)
class Parsed:
    ordinal: int
    cells: list[str]
    offer: Offer | None
    issues: list[dict]
    pairs: tuple[Pair, ...] = ()
