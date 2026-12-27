from datetime import date

from procurement.domain.catalog import CatalogSpec
from procurement.domain.types import (
    Actor,
    Failure,
    Line,
    Offer,
    Pair,
    Phase,
    Revision,
    Role,
    Specification,
    Verdict,
)

TRANSITIONS = {
    (Phase.IMPORT, Phase.REVIEW): (Role.OPERATOR, Role.BUYER),
    (Phase.REVIEW, Phase.READY): (Role.BUYER,),
    (Phase.READY, Phase.PENDING): (Role.BUYER,),
    (Phase.PENDING, Phase.APPROVED): (Role.MANAGER,),
    (Phase.PENDING, Phase.REVIEW): (Role.MANAGER,),
    (Phase.APPROVED, Phase.EXPORTING): (Role.ACCOUNTANT,),
    (Phase.EXPORTING, Phase.SENT): (Role.CONNECTOR, Role.ACCOUNTANT),
    (Phase.SENT, Phase.RECEIVED): (Role.ACCOUNTANT, Role.CONNECTOR),
}


def move(current: Phase, target: Phase, actor: Actor) -> Phase:
    roles = TRANSITIONS.get((current, target))
    if not roles:
        raise Failure("Переход заявки недоступен", 409, current=current, target=target)
    actor.require(*roles, privileged=target in {Phase.APPROVED, Phase.EXPORTING})
    return target


FIELDS = {
    "kind": "Вид",
    "diameter": "Диаметр",
    "length": "Длина",
    "strength": "Класс прочности",
    "standard": "Стандарт",
    "pitch": "Шаг резьбы",
    "coating": "Покрытие",
}


def differences(line: Line, offer: Offer) -> tuple[list[str], list[str], list[str]]:
    if isinstance(line.spec, Specification) and isinstance(offer.spec, Specification):
        return compare_specs(line.spec, offer.spec)
    if not isinstance(line.spec, CatalogSpec) or not isinstance(offer.spec, CatalogSpec):
        return ["Разные категории товаров"], [], []
    required, actual = line.spec, offer.spec
    if required.category != actual.category or tuple(dict(required.properties)) != tuple(
        dict(actual.properties)
    ):
        return ["Разные наборы обязательных характеристик"], [], []
    blocked = []
    missing = []
    if actual.reference != line.code:
        blocked.append("Код заказчика не совпадает")
    if actual.unit != line.unit:
        blocked.append(f"Единица: нужно {line.unit}, предложено {actual.unit}")
    values = dict(actual.properties)
    for key, expected in required.properties:
        if not values[key]:
            missing.append(f"{key}: нет данных")
        elif expected != values[key]:
            blocked.append(f"{key}: нужно {expected}, предложено {values[key]}")
    return blocked, missing, []


def compare_specs(
    reference: Specification, offered: Specification
) -> tuple[list[str], list[str], list[str]]:
    blocked: list[str] = []
    missing: list[str] = []
    optional: list[str] = []
    for key, label in FIELDS.items():
        required = getattr(reference, key)
        actual = getattr(offered, key)
        if key in {"standard", "coating", "pitch"} and not required:
            continue
        if not required or not actual:
            missing.append(f"{label}: нет данных")
        elif actual != required:
            target = optional if key == "coating" else blocked
            target.append(f"{label}: нужно {required}, предложено {actual}")
    return blocked, missing, optional


def judge(
    line: Line, offer: Offer, decision: Verdict | None, model: str = "rules", score: float | None = None
) -> Pair:
    blocked, missing, optional = differences(line, offer)
    reasons = blocked + missing + optional
    if blocked or decision == Verdict.REJECT:
        status = Verdict.REJECT
    elif decision == Verdict.CLARIFY:
        status = Verdict.CLARIFY
    elif missing or optional and decision != Verdict.ANALOG:
        status = Verdict.REVIEW
    elif decision in {Verdict.EXACT, Verdict.ANALOG}:
        status = decision
    else:
        status = Verdict.REVIEW
    message = {
        Verdict.REVIEW: "Нужна проверка эксперта",
        Verdict.EXACT: "Подтверждена идентичность",
        Verdict.ANALOG: "Разовая замена",
        Verdict.REJECT: "Отказ эксперта",
        Verdict.CLARIFY: "Запрошены сведения",
    }
    return Pair(line.code, offer, status, ", ".join(reasons) or message[status], model, score)


def exclusion(request: Revision, line: Line, pair: Pair, today: date) -> str:
    offer = pair.offer
    checked = judge(line, offer, pair.verdict)
    if pair.code != line.code or checked.verdict not in {Verdict.EXACT, Verdict.ANALOG}:
        return checked.reason
    if offer.supplier not in request.suppliers or offer.warehouse != request.warehouse:
        return "Поставщик или склад вне заявки"
    if offer.valid < today:
        return "Цена просрочена"
    if offer.arrival > request.due or request.due < today:
        return "Не соблюдается срок поставки"
    if not offer.price:
        return "Нет цены"
    if request.currency != offer.price.currency:
        return "Валюта не совпадает"
    if offer.stock < offer.required(1):
        return "Недостаточно упаковок с учётом минимума и кратности"
    return ""
