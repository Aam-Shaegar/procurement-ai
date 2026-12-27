from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Literal

from procurement.domain.catalog import CatalogSpec, Category
from procurement.domain.errors import Failure as Failure

RULES = "fasteners-2"
CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999999.99")


def valid_amount(value: Decimal) -> bool:
    return (
        isinstance(value, Decimal)
        and value.is_finite()
        and 0 <= value <= MAX_AMOUNT
        and value == value.quantize(CENT)
    )


class Role(StrEnum):
    OWNER = "owner"
    BUYER = "buyer"
    OPERATOR = "operator"
    EXPERT = "expert"
    MANAGER = "manager"
    ACCOUNTANT = "accountant"
    ANALYST = "analyst"
    SUPPORT = "support"
    CONNECTOR = "connector"


class Phase(StrEnum):
    IMPORT = "import"
    REVIEW = "review"
    READY = "ready"
    PENDING = "pending"
    APPROVED = "approved"
    EXPORTING = "exporting"
    SENT = "sent"
    RECEIVED = "received"


@dataclass(frozen=True, slots=True)
class Organization:
    id: str
    name: str
    separate: bool = True
    quota: int = 200000
    onec: bool = True


@dataclass(frozen=True, slots=True)
class Warehouse:
    id: str
    name: str
    division: str


@dataclass(frozen=True, slots=True)
class Actor:
    org: str
    user: str
    roles: frozenset[Role]
    limit: Decimal = Decimal(0)
    category: str = "fasteners"
    mfa: bool = False
    epoch: int = 1

    def check_roles(self) -> None:
        if len(self.roles) > 1 and self.roles.intersection(
            {Role.SUPPORT, Role.ANALYST, Role.CONNECTOR}
        ):
            raise Failure("Поддержке, аналитику и коннектору нужны отдельные учётные записи", 403)

    def require(self, *roles: Role, privileged: bool = False) -> None:
        self.check_roles()
        if not self.roles.intersection(roles) or privileged and not self.mfa:
            raise Failure("Недостаточно прав или нужен второй фактор", 403)


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str = "RUB"
    precision: int = 2

    def __post_init__(self):
        if (
            not valid_amount(self.amount)
            or self.precision != 2
            or self.currency not in {"RUB", "USD", "EUR", "CNY"}
        ):
            raise Failure("Некорректная сумма, точность или валюта")

    def __add__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise Failure("Валюты различаются")
        return Money(self.amount + other.amount, self.currency)


@dataclass(frozen=True, slots=True)
class Specification:
    kind: str
    diameter: int | None
    length: int | None
    strength: str | None
    standard: str = ""
    coating: str = ""
    pitch: Decimal | None = None
    version: int = 1

    def __post_init__(self):
        if self.version < 1 or any(
            v is not None and v <= 0 for v in (self.diameter, self.length, self.pitch)
        ):
            raise Failure("Размеры и версия должны быть положительными")


@dataclass(frozen=True, slots=True)
class Line:
    code: str
    name: str
    quantity: int
    spec: Specification | CatalogSpec
    unit: str = "шт"
    source: str = ""

    def __post_init__(self):
        if (
            not self.code.strip()
            or not self.name.strip()
            or self.unit != (self.spec.unit if isinstance(self.spec, CatalogSpec) else "шт")
            or type(self.quantity) is not int
            or not 1 <= self.quantity <= 10_000_000
        ):
            raise Failure("Укажите код, название и целое количество в единицах категории")
        if isinstance(self.spec, CatalogSpec) and (
            self.spec.reference != self.code or not all(value for _, value in self.spec.properties)
        ):
            raise Failure("Укажите код заказчика и все обязательные характеристики")


@dataclass(frozen=True, slots=True)
class Revision:
    id: str
    number: int
    warehouse: str
    due: date
    author: str
    lines: tuple[Line, ...]
    suppliers: tuple[str, ...]
    budget: Money | None = None
    currency: str = "RUB"
    category: str = "fasteners"
    definition: Category | None = None
    pilot_date: date | None = None

    def __post_init__(self):
        if self.pilot_date and not date(1900, 1, 1) <= self.pilot_date <= self.due:
            raise Failure("Укажите дату разбора с 1900 года не позже срока поставки")
        if (
            self.number < 1
            or not self.lines
            or len({line.code for line in self.lines}) != len(self.lines)
        ):
            raise Failure("Нужны уникальные строки заявки и положительная ревизия")
        if self.currency != "RUB" or self.budget and self.budget.currency != self.currency:
            raise Failure("Поддерживается смета в RUB")
        definition = self.definition
        if definition is None:
            if self.category != "fasteners" or any(
                not isinstance(line.spec, Specification) for line in self.lines
            ):
                raise Failure("Для заявки требуется единая категория")
        elif definition.code != self.category or any(
            not isinstance(line.spec, CatalogSpec) or not line.spec.fits(definition)
            for line in self.lines
        ):
            raise Failure("Характеристики или единицы расходятся с категорией заявки")
        if not self.warehouse or not self.suppliers or len(set(self.suppliers)) != len(self.suppliers):
            raise Failure("Укажите склад и список разных поставщиков")


@dataclass(frozen=True, slots=True)
class Offer:
    id: str
    supplier: str
    sku: str
    name: str
    spec: Specification | CatalogSpec
    warehouse: str
    valid: date
    arrival: date
    pack: int
    price: Money | None
    freight: Money | None
    stock: int
    minimum: int = 1
    step: int = 1
    vat: int = 0
    included: bool = True
    order_min: Decimal = Decimal(0)
    source: str = ""

    def __post_init__(self):
        if (
            any(
                type(n) is not int or not 1 <= n <= 100_000_000
                for n in (self.pack, self.minimum, self.step)
            )
            or type(self.stock) is not int
            or not 0 <= self.stock <= 100_000_000
        ):
            raise Failure("Проверьте фасовку, остаток, минимум и кратность")
        if (
            not self.sku.strip()
            or not self.supplier
            or not self.name.strip()
            or type(self.included) is not bool
            or type(self.vat) is not int
            or not 0 <= self.vat <= 100
            or not valid_amount(self.order_min)
        ):
            raise Failure("Проверьте артикул и условия поставщика")
        if self.price and (
            not self.price.amount or self.freight and self.price.currency != self.freight.currency
        ):
            raise Failure("Нужны положительная цена и единая валюта")

    def pieces(self, packs: int) -> int:
        if type(packs) is not int or packs < 0:
            raise Failure("Число упаковок должно быть целым")
        return packs * self.pack

    def required(self, quantity: int) -> int:
        if type(quantity) is not int or quantity <= 0:
            raise Failure("Нет потребности")
        raw = max(self.minimum, (quantity + self.pack - 1) // self.pack)
        return (raw + self.step - 1) // self.step * self.step

    def cost(self, packs: int) -> Money:
        if self.price is None or packs <= 0 or type(packs) is not int:
            raise Failure("Нет цены или количества")
        tax = 100 if self.included else 100 + self.vat
        amount = (self.price.amount * packs * tax / 100).quantize(CENT, ROUND_HALF_UP)
        return Money(amount, self.price.currency)


class Verdict(StrEnum):
    EXACT = "exact"
    ANALOG = "analog"
    REJECT = "reject"
    CLARIFY = "clarify"
    REVIEW = "review"
    UNDO = "undo"


@dataclass(frozen=True, slots=True)
class Pair:
    code: str
    offer: Offer
    verdict: Verdict
    reason: str
    model: str = "rules"
    score: float | None = None


@dataclass(frozen=True, slots=True)
class Policy:
    tolerance: int = 5
    split: bool = False
    penalty: Decimal = Decimal(0)
    objective: Literal["cost", "suppliers", "current"] = "cost"
    seconds: float = 15

    def __post_init__(self):
        if (
            type(self.tolerance) is not int
            or not 0 <= self.tolerance <= 100
            or type(self.split) is not bool
            or not valid_amount(self.penalty)
            or self.penalty > 1000000
            or type(self.seconds) not in (int, float)
            or not 0 < self.seconds <= 120
        ):
            raise Failure("Недопустимый допуск, штраф или время")


@dataclass(frozen=True, slots=True)
class Allocation:
    code: str
    offer: str
    supplier: str
    sku: str
    packs: int
    units: int
    goods: Decimal
    delivery: Decimal
    arrival: date


@dataclass(frozen=True, slots=True)
class Scenario:
    status: str
    rows: tuple[Allocation, ...]
    total: Money
    extra: int
    penalty: Decimal
    uncovered: dict[str, int]
    reasons: dict[str, str]
    bound: Decimal | None = None
    gap: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Approval:
    scenario: str
    revision: int
    approver: str
    comment: str


@dataclass(frozen=True, slots=True)
class Draft:
    key: str
    scenario: str
    revision: int
    supplier: str
    warehouse: str
    rows: tuple[Allocation, ...]


@dataclass(frozen=True, slots=True)
class Receipt:
    key: str
    number: str
    posted: bool = False
