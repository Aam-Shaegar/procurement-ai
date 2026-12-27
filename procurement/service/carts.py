from dataclasses import dataclass, replace
from datetime import date

from procurement.domain.rules import exclusion
from procurement.domain.types import Actor, Failure, Phase, Role, Scenario
from procurement.service.ports import Calculation, CartSolver, Transactions


@dataclass(frozen=True)
class CalculateCart:
    database: Transactions
    solver: CartSolver

    def execute(
        self, actor: Actor, command: Calculation, today: date, *, attempt: int | None = None
    ) -> Scenario:
        actor.require(Role.BUYER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            snapshot = store.load_revision(command.request_id, command.revision)
            if snapshot.phase not in {Phase.REVIEW, Phase.READY}:
                raise Failure("Расчёт недоступен на этом этапе", 409)
            pairs = store.for_snapshot(snapshot)
        request = snapshot.revision
        lines = {line.code: line for line in request.lines}
        accepted = []
        reasons = {}
        for pair in pairs:
            reason = exclusion(request, lines[pair.code], pair, request.pilot_date or today)
            if reason:
                reasons[f"{pair.code} / {pair.offer.id}"] = reason
            else:
                accepted.append(pair)
        result = self.solver.solve(request, tuple(accepted), command.policy, reasons)
        details = dict(result.reasons)
        for pair in pairs:
            key = f"{pair.code} / {pair.offer.id}"
            if key in details:
                details[key] = f"{pair.offer.supplier} · {pair.offer.sku} · {details[key]}"
        result = replace(result, reasons=details)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.save_scenario(actor, command, result, attempt=attempt)
        return result
