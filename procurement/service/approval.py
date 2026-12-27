from dataclasses import dataclass
from datetime import date

from procurement.domain.rules import exclusion, move
from procurement.domain.types import Actor, Approval, Failure, Phase, Role
from procurement.domain.verification import verify
from procurement.service.ports import ApprovalCommand, Procurement, Snapshot, Transactions


def releasable(store: Procurement, snapshot: Snapshot, scenario: str, today: date):
    request = snapshot.revision
    if request.pilot_date:
        raise Failure("Разбор закрытой закупки нельзя согласовать или передать в заказ", 409)
    policy, result = store.scenario(request.id, request.number, scenario)
    if result.status not in {"optimal", "feasible", "current"} or result.uncovered or not result.rows:
        raise Failure("Нужна полная проверенная корзина", 409)
    lines = {line.code: line for line in request.lines}
    eligible = {
        (pair.code, pair.offer.id): pair
        for pair in store.for_snapshot(snapshot)
        if not exclusion(request, lines[pair.code], pair, today)
    }
    keys = [(row.code, row.offer) for row in result.rows]
    if len(set(keys)) != len(keys) or any(key not in eligible for key in keys):
        raise Failure("Условия изменились или срок цены истёк", 409)
    try:
        checked = verify(
            request,
            tuple(eligible[key] for key in keys),
            [row.packs for row in result.rows],
            policy,
            result.reasons,
            result.status,
            result.bound,
        )
    except Failure as error:
        raise Failure("Корзина не прошла повторную проверку", 409, reason=str(error)) from error
    if checked != result:
        raise Failure("Корзина не прошла повторную проверку", 409)
    return checked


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
            repeated = snapshot.phase == Phase.APPROVED and command.approve
            if actor.category not in {request.category, "all"}:
                raise Failure("Категория выходит за пределы полномочий", 403)
            phase = (
                Phase.APPROVED
                if repeated
                else move(snapshot.phase, Phase.APPROVED if command.approve else Phase.REVIEW, actor)
            )
            if command.approve and not repeated:
                result = releasable(store, snapshot, command.scenario, today)
            else:
                _, result = store.scenario(request.id, request.number, command.scenario)
            if actor.limit < result.total.amount:
                raise Failure("Сумма превышает лимит согласования", 403)
            if repeated:
                return Phase.APPROVED
            decision = Approval(command.scenario, command.revision, actor.user, command.comment)
            store.save(actor, request.id, decision, phase)
            return phase
