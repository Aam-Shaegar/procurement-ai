from dataclasses import dataclass
from datetime import date

from procurement.domain.rules import exclusion, move
from procurement.domain.types import Actor, Approval, Failure, Phase, Role
from procurement.service.ports import ApprovalCommand, Procurement, Snapshot, Transactions


def releasable(store: Procurement, snapshot: Snapshot, scenario: str, today: date):
    request = snapshot.revision
    result = store.scenario(request.id, request.number, scenario)
    if result.status not in {"optimal", "feasible", "current"} or result.uncovered or not result.rows:
        raise Failure("Нужна полная проверенная корзина", 409)
    lines = {line.code: line for line in request.lines}
    eligible = {
        (pair.code, pair.offer.id)
        for pair in store.for_snapshot(snapshot)
        if not exclusion(request, lines[pair.code], pair, today)
    }
    if any((row.code, row.offer) not in eligible for row in result.rows):
        raise Failure("Условия изменились или срок цены истёк", 409)
    return result


@dataclass(frozen=True)
class ApproveScenario:
    database: Transactions

    def execute(self, actor: Actor, command: ApprovalCommand, today: date) -> Phase:
        actor.require(Role.MANAGER, privileged=True)
        if not command.comment.strip():
            raise Failure("Нужно обоснование решения")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            snapshot = store.load_revision(command.request_id, command.revision, True)
            request = snapshot.revision
            if snapshot.separate and actor.user in {request.author, snapshot.submitter}:
                raise Failure("Инициатор не может согласовать заявку", 403)
            if snapshot.selected != command.scenario:
                raise Failure("Выбран другой расчёт", 409, scenario=snapshot.selected)
            if snapshot.phase == Phase.APPROVED and command.approve:
                return Phase.APPROVED
            phase = move(snapshot.phase, Phase.APPROVED if command.approve else Phase.REVIEW, actor)
            if command.approve:
                result = releasable(store, snapshot, command.scenario, today)
                if actor.limit < result.total.amount or actor.category != request.category:
                    raise Failure("Превышены полномочия по сумме или категории", 403)
            decision = Approval(command.scenario, command.revision, actor.user, command.comment)
            store.save(actor, request.id, decision, phase)
            return phase
