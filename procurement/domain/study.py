import hashlib
import json
from dataclasses import asdict, dataclass
from decimal import Decimal

from procurement.domain.errors import Failure
from procurement.domain.types import Policy, Revision, Scenario


@dataclass(frozen=True)
class Study:
    scope: str
    scenario: str
    policy: Policy
    result: Scenario
    baseline: Decimal | None
    reference: str | None
    difference: Decimal | None
    demand_digest: str
    prices: tuple[dict, ...]
    missing: tuple[str, ...]


def study(
    request: Revision,
    scenario: str,
    policy: Policy,
    result: Scenario,
    baseline: Decimal | None,
    reference: str | None,
    demand_digest: str,
    prices: list[dict],
) -> Study:
    if not request.pilot_date:
        raise Failure("Укажите историческую заявку", 409)
    sources = {price["terms"]["supplier"]: price for price in prices}
    if (
        not demand_digest
        or not sources
        or len(sources) != len(prices)
        or sources.keys() - set(request.suppliers)
    ):
        raise Failure("Не удалось сверить состав исходных данных", 409)
    ordered = tuple(sources[name] for name in request.suppliers if name in sources)
    missing = tuple(name for name in request.suppliers if name not in sources)
    scope = {
        "format": 1,
        "demand": demand_digest,
        "day": request.pilot_date,
        "due": request.due,
        "category": request.category,
        "definition": asdict(request.definition) if request.definition else None,
        "warehouse": request.warehouse,
        "currency": request.currency,
        "budget": request.budget.amount if request.budget else None,
        "lines": [{k: v for k, v in asdict(line).items() if k != "source"} for line in request.lines],
        "suppliers": request.suppliers,
        "prices": [{k: price[k] for k in ("digest", "layout", "terms")} for price in ordered],
        "tolerance": policy.tolerance,
        "split": policy.split,
        "penalty": policy.penalty.normalize(),
    }
    encoded = json.dumps(
        scope, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    ).encode()
    identifier = hashlib.sha256(encoded).hexdigest()
    difference = None
    if (
        baseline is not None
        and not missing
        and all(not row["errors"] for row in ordered)
        and result.rows
        and not result.uncovered
        and result.status in {"optimal", "feasible", "current"}
    ):
        difference = baseline - result.total.amount
    return Study(
        identifier,
        scenario,
        policy,
        result,
        baseline,
        reference,
        difference,
        demand_digest,
        ordered,
        missing,
    )
