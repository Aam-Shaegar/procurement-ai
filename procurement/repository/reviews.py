from dataclasses import replace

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
        self, actor: Actor, request_id: str, revision: int, code: str, model: str, scores: dict
    ) -> None:
        self.event(
            actor.user,
            "prediction",
            request_id,
            {"revision": revision, "code": code, "model": model, "scores": scores, "rules": RULES},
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
