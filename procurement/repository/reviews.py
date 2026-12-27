from dataclasses import replace

from procurement.domain.catalog import CATALOG_RULES, CatalogSpec
from procurement.domain.prices import Price
from procurement.domain.rules import judge
from procurement.domain.types import RULES, Actor, Line, Offer, Pair, Phase, Verdict
from procurement.repository.base import body
from procurement.repository.imports import ImportRepository
from procurement.repository.requests import OFFERS
from procurement.service.ports import Snapshot
from procurement.service.reviews import Review


class ReviewRepository(ImportRepository):
    def line_pairs(self, snapshot: Snapshot, codes: list[str]) -> list[Pair]:
        lines = {line.code: line for line in snapshot.revision.lines}
        return [
            judge(
                lines[row["code"]],
                OFFERS.validate_python(row["body"]),
                Verdict(row["verdict"]),
                row["model"],
                row["score"],
            )
            for row in self.candidate_rows(
                snapshot.revision.id,
                snapshot.revision.number,
                snapshot.catalog,
                snapshot.batches.values(),
                codes,
            )
        ]

    def history_prices(self, request_id: str, warehouse: str, line: Line) -> dict[int, list[Price]]:
        rows = self.db.execute(
            """WITH ranked AS (
         SELECT (o.body->>'pack')::int pack, e.request_id,a.reference, r.goods/r.units amount,
         row_number() OVER(PARTITION BY o.body->>'pack' ORDER BY r.arrived DESC,a.id DESC) position
         FROM arrivals r JOIN acceptances a ON a.id=r.acceptance
         JOIN drafts d ON d.id=a.draft JOIN exports e ON e.id=d.export_id
         JOIN requests q ON q.id=e.request_id JOIN offers o ON o.id=r.offer
         WHERE e.request_id<>%s AND q.phase='received' AND o.body->'spec'=%s AND o.body->>'warehouse'=%s
         AND r.units>0 AND r.units*2>=%s AND r.units<=%s*2 AND r.arrived BETWEEN current_date-365 AND current_date
         AND NOT EXISTS(SELECT 1 FROM acceptances newer WHERE newer.draft=a.draft AND newer.version>a.version))
         SELECT * FROM ranked WHERE position<=30 ORDER BY pack,position""",
            (request_id, body(line.spec), warehouse, line.quantity, line.quantity),
        ).fetchall()
        prices: dict[int, list[Price]] = {}
        for row in rows:
            prices.setdefault(row["pack"], []).append(
                Price(row["request_id"] + " · " + row["reference"], row["amount"])
            )
        return prices

    def evidence(self, request_id: str, code: str, ids: list[str]) -> dict:
        rows = self.db.execute(
            """SELECT o.id,o.original,j.payload->'headers' AS headers,
        j.payload->'command'->'layout' AS layout,j.payload->'command'->>'file_id' AS file,o.ordinal
        FROM offers o JOIN jobs j ON (j.org,j.id)=(o.org,o.batch) WHERE o.id=ANY(%s)""",
            (ids,),
        ).fetchall()
        history = self.db.execute(
            "SELECT actor,revision,offer,verdict,note,created FROM reviews WHERE request_id=%s AND code=%s ORDER BY revision DESC LIMIT 100",
            (request_id, code),
        ).fetchall()
        return {"rows": rows, "history": history, "rules": RULES}

    def prediction(
        self,
        actor: Actor,
        request_id: str,
        revision: int,
        code: str,
        model: str,
        scores: dict,
        monitoring: dict,
    ) -> None:
        self.event(
            actor.user,
            "pilot_matches" if monitoring.get("historical") else "prediction",
            request_id,
            {
                "revision": revision,
                "code": code,
                "model": model,
                "scores": scores,
                "rules": CATALOG_RULES if model == CATALOG_RULES else RULES,
                "monitoring": monitoring,
            },
        )

    def record_reviews(
        self, actor: Actor, snapshot: Snapshot, choices: list[tuple[Line, Offer, Review]]
    ) -> int:
        old = snapshot.revision
        changed = replace(old, number=old.number + 1)
        self.record(
            changed,
            actor.user,
            snapshot.catalog,
            snapshot.batches,
            {
                "reviews": [
                    {"code": c.code, "offer": c.offer, "verdict": c.verdict} for _, _, c in choices
                ]
            },
            Phase.REVIEW,
        )
        for line, offer, choice in choices:
            self.db.execute(
                "INSERT INTO reviews(request_id,revision,code,offer,verdict,note,actor) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (old.id, changed.number, line.code, offer.id, choice.verdict, choice.note, actor.user),
            )
            if old.pilot_date or isinstance(line.spec, CatalogSpec):
                continue
            link = (line.code, body(line.spec), offer.supplier, offer.sku)
            if choice.verdict == Verdict.EXACT:
                self.db.execute(
                    "INSERT INTO identities(code,spec,supplier,sku,actor) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (*link, actor.user),
                )
            else:
                self.db.execute(
                    "DELETE FROM identities WHERE code=%s AND spec=%s AND supplier=%s AND sku=%s", link
                )
        return changed.number
