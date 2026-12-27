from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Protocol

from procurement.domain.catalog import CATALOG_RULES, CatalogSpec
from procurement.domain.prices import Price, compare
from procurement.domain.quality import Trial
from procurement.domain.rules import judge
from procurement.domain.types import Actor, Failure, Line, Offer, Pair, Phase, Role, Verdict
from procurement.service.ports import PairRanker, RequestRepository, Snapshot


@dataclass(frozen=True)
class Review:
    code: str
    offer: str
    verdict: Verdict
    note: str


class Reviews(RequestRepository, Protocol):
    def line_pairs(self, snapshot: Snapshot, codes: list[str]) -> list[Pair]: ...
    def record_reviews(
        self, actor: Actor, snapshot: Snapshot, choices: list[tuple[Line, Offer, Review]]
    ) -> int: ...
    def prediction(
        self,
        actor: Actor,
        request_id: str,
        revision: int,
        code: str,
        model: str,
        scores: dict,
        monitoring: dict,
    ) -> None: ...
    def history_prices(self, request_id: str, warehouse: str, line: Line) -> dict[int, list[Price]]: ...
    def evidence(self, request_id: str, code: str, ids: list[str]) -> dict: ...


class ReviewDatabase(Protocol):
    def transaction(self, org: str) -> AbstractContextManager[Reviews]: ...


@dataclass(frozen=True)
class ReviewService:
    database: ReviewDatabase
    ranker: PairRanker
    relevance: Callable[[Line, Offer], float]
    trial: Trial | None = None

    def match(
        self, actor: Actor, request_id: str, revision: int, code: str, offer: str | None = None
    ) -> dict:
        actor.require(Role.EXPERT, Role.BUYER, Role.MANAGER)
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            snapshot = store.load_revision(request_id, revision)
            line = next((line for line in snapshot.revision.lines if line.code == code), None)
            if not line:
                raise Failure("Нет такой позиции", 404)
            pairs = store.line_pairs(snapshot, [code])
            custom = isinstance(line.spec, CatalogSpec)
            historical = snapshot.revision.pilot_date is not None
            if custom or historical:
                selected = sorted(
                    pairs,
                    key=lambda p: (
                        p.verdict == Verdict.REJECT,
                        p.offer.supplier,
                        p.offer.sku,
                        p.offer.id,
                    ),
                )[:100]
            else:
                selected = sorted(pairs, key=lambda p: (-self.relevance(line, p.offer), p.offer.id))[
                    :100
                ]
            if offer and not any(pair.offer.id == offer for pair in selected):
                requested = next((pair for pair in pairs if pair.offer.id == offer), None)
                if requested is None:
                    raise Failure("Нет такой пары в текущем снимке", 404)
                selected[-1] = requested
            evidence = store.evidence(request_id, code, [p.offer.id for p in selected])
            history = (
                {}
                if historical
                else store.history_prices(request_id, snapshot.revision.warehouse, line)
            )
        evidence["prices"] = {
            p.offer.id: compare(p.offer.cost(1).amount / p.offer.pack, history.get(p.offer.pack, []))
            for p in selected
            if p.offer.price and p.offer.price.currency == "RUB" and p.offer.spec == line.spec
        }
        started = monotonic()
        scores: dict[str, float]
        if custom:
            evidence["rules"] = CATALOG_RULES
            model, scores = CATALOG_RULES, {}
        elif historical:
            model, scores = evidence["rules"], {}
        else:
            model, scores = self.ranker.score(line, [p.offer for p in selected])
        elapsed = round((monotonic() - started) * 1000, 3)
        mode = "rules" if custom or historical else "shadow" if scores else model
        original = [p.offer.id for p in selected]
        ticket = None
        if scores and self.trial and self.trial.includes(actor.org, model, datetime.now(UTC)):
            mode = "trial"
            ticket = self.trial.ticket
            selected.sort(key=lambda pair: -scores[pair.offer.id])
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            store.load_revision(request_id, revision, True)
            store.prediction(
                actor,
                request_id,
                revision,
                code,
                model,
                scores,
                {
                    "mode": mode,
                    "ms": elapsed,
                    "catalog": snapshot.catalog,
                    "before": original,
                    "shown": [p.offer.id for p in selected],
                    "historical": historical,
                    "ticket": ticket,
                },
            )
        return {
            "line": line,
            "pairs": selected,
            "count": len(pairs),
            "evidence": evidence,
            "mode": mode,
            "model": model,
        }

    def review(self, actor: Actor, request_id: str, revision: int, choices: list[Review]) -> int:
        actor.require(Role.EXPERT, privileged=True)
        if not 1 <= len(choices) <= 100 or len({(c.code, c.offer) for c in choices}) != len(choices):
            raise Failure("Выберите от одной до ста разных пар")
        with self.database.transaction(actor.org) as store:
            store.check_actor(actor)
            snapshot = store.load_revision(request_id, revision, True)
            if snapshot.phase not in {Phase.REVIEW, Phase.READY, Phase.PENDING, Phase.APPROVED}:
                raise Failure("На этом этапе проверка недоступна", 409)
            lines = {line.code: line for line in snapshot.revision.lines}
            pairs = {
                (p.code, p.offer.id): p
                for p in store.line_pairs(snapshot, [choice.code for choice in choices])
            }
            updates = []
            for choice in choices:
                pair = pairs.get((choice.code, choice.offer))
                if not pair:
                    raise Failure("Нет такой пары в текущем снимке", 404)
                line = lines[choice.code]
                if not choice.note.strip() or choice.verdict == Verdict.REVIEW:
                    raise Failure("Укажите решение и обоснование")
                checked = judge(line, pair.offer, choice.verdict)
                if (
                    choice.verdict in {Verdict.EXACT, Verdict.ANALOG}
                    and checked.verdict != choice.verdict
                ):
                    raise Failure(checked.reason)
                if len(choices) > 1 and (
                    choice.verdict != Verdict.EXACT
                    or pair.verdict != Verdict.EXACT
                    or not pair.offer.price
                ):
                    raise Failure(
                        "Групповая операция разрешена только для проверенных точных пар с ценой"
                    )
                updates.append((line, pair.offer, choice))
            if (
                len(choices) > 1
                and len(
                    {
                        (line.spec, offer.supplier, offer.price.currency if offer.price else "")
                        for line, offer, _ in updates
                    }
                )
                > 1
            ):
                raise Failure("Выбранные строки неоднородны")
            return store.record_reviews(actor, snapshot, updates)
