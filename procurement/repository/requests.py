from dataclasses import replace
from uuid import uuid4

from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from procurement.domain.catalog import Category
from procurement.domain.rules import judge
from procurement.domain.types import (
    Actor,
    Approval,
    Failure,
    Line,
    Money,
    Offer,
    Pair,
    Phase,
    Policy,
    Revision,
    Scenario,
    Verdict,
)
from procurement.repository.base import body
from procurement.repository.company import CompanyRepository
from procurement.service.ports import Calculation, Snapshot

LINES = TypeAdapter(Line)
OFFERS = TypeAdapter(Offer)
RESULT = TypeAdapter(Scenario)
POLICY = TypeAdapter(Policy)
DEFINITION = TypeAdapter(Category)


class Requests(CompanyRepository):
    def write_catalog(self, request: Revision) -> str:
        catalog = uuid4().hex
        self.db.execute("INSERT INTO catalogs(id,request_id) VALUES(%s,%s)", (catalog, request.id))
        items = Jsonb([LINES.dump_python(line, mode="json") for line in request.lines])
        self.db.execute(
            "INSERT INTO items(catalog,code,ordinal,body) SELECT %s,item->>'code',n,item FROM jsonb_array_elements(%s) WITH ORDINALITY t(item,n)",
            (catalog, items),
        )
        return catalog

    def create(self, request: Revision, title: str) -> None:
        if request.pilot_date and request.pilot_date > self.one("SELECT current_date today")["today"]:
            raise Failure("Для разбора закрытой закупки выберите дату не позже сегодняшнего дня")
        location = self.db.execute(
            "SELECT name,division FROM warehouses WHERE id=%s AND active FOR SHARE",
            (request.warehouse,),
        ).fetchone()
        if not location:
            raise Failure("Укажите действующий склад своей организации")
        inserted = self.db.execute(
            """INSERT INTO requests(id,title,author,warehouse,number,phase,category,definition,
            company_name,warehouse_name,warehouse_division,pilot_date)
            VALUES(%s,%s,%s,%s,1,'import',%s,%s,(SELECT name FROM organizations),%s,%s,%s)
            ON CONFLICT DO NOTHING""",
            (
                request.id,
                title,
                request.author,
                request.warehouse,
                request.category,
                body(request.definition) if request.definition else None,
                location["name"],
                location["division"],
                request.pilot_date,
            ),
        )
        if not inserted.rowcount:
            raise Failure("Код заявки уже занят", 409)
        self.record(
            request, request.author, self.write_catalog(request), {}, {"created": title}, Phase.IMPORT
        )

    def record(
        self, request: Revision, editor: str, catalog: str, batches: dict, changes: dict, phase: Phase
    ) -> None:
        self.db.execute(
            "INSERT INTO revisions(request_id,number,catalog,due,suppliers,budget,batches,changes,editor) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                request.id,
                request.number,
                catalog,
                request.due,
                list(request.suppliers),
                request.budget.amount if request.budget else None,
                Jsonb(batches),
                Jsonb(changes),
                editor,
            ),
        )
        self.db.execute(
            "UPDATE requests SET number=%s,phase=%s,selected=NULL,updated=now() WHERE id=%s",
            (request.number, phase, request.id),
        )
        self.event(editor, "revision", request.id, {"revision": request.number, "changes": changes})

    def head(self, request_id: str, revision: int | None = None, lock: bool = False):
        query = sql.SQL(
            "SELECT q.*,v.catalog,v.due,v.suppliers,v.budget,v.batches,o.separate,(SELECT actor FROM decisions d WHERE d.request_id=q.id AND d.revision=q.number AND d.scenario=q.selected AND d.phase='pending' ORDER BY created DESC LIMIT 1) submitter FROM requests q JOIN revisions v ON (q.org,q.id,q.number)=(v.org,v.request_id,v.number) JOIN organizations o ON q.org=o.org WHERE q.id=%s"
        )
        if lock:
            self.one("SELECT id FROM requests WHERE id=%s FOR UPDATE", (request_id,))
        row = self.one(query, (request_id,))
        if revision is not None and row["number"] != revision:
            changes = self.db.execute(
                "SELECT number,changes FROM revisions WHERE request_id=%s AND number>%s ORDER BY number LIMIT 100",
                (request_id, revision),
            ).fetchall()
            raise Failure(
                "Заявка изменилась. Обновите версию", 409, current=row["number"], changes=changes
            )
        return row

    def load_revision(self, request_id: str, revision: int, lock: bool = False) -> Snapshot:
        row = self.head(request_id, revision, lock)
        lines = tuple(
            LINES.validate_python(item["body"])
            for item in self.db.execute(
                "SELECT body FROM items WHERE catalog=%s ORDER BY ordinal", (row["catalog"],)
            )
        )
        request = Revision(
            request_id,
            row["number"],
            row["warehouse"],
            row["due"],
            row["author"],
            lines,
            tuple(row["suppliers"]),
            Money(row["budget"]) if row["budget"] is not None else None,
            category=row["category"],
            definition=DEFINITION.validate_python(row["definition"]) if row["definition"] else None,
            pilot_date=row["pilot_date"],
        )
        return Snapshot(
            request,
            Phase(row["phase"]),
            row["selected"],
            row["batches"],
            row["catalog"],
            row["separate"],
            row["submitter"],
        )

    def update_quantity(self, actor: Actor, snapshot: Snapshot, code: str, quantity: int) -> int:
        old = snapshot.revision
        changed = replace(
            old,
            number=old.number + 1,
            lines=tuple(
                replace(line, quantity=quantity) if line.code == code else line for line in old.lines
            ),
        )
        catalog = self.write_catalog(changed)
        self.db.execute(
            "INSERT INTO candidates(batch,catalog,code,offer,verdict,reason,score,model,rules) SELECT batch,%s,code,offer,verdict,reason,score,model,rules FROM candidates WHERE catalog=%s AND batch=ANY(%s)",
            (catalog, snapshot.catalog, list(snapshot.batches.values())),
        )
        previous = next(line.quantity for line in old.lines if line.code == code)
        self.record(
            changed,
            actor.user,
            catalog,
            snapshot.batches,
            {
                "code": code,
                "quantity": {"before": previous, "after": quantity},
                **({"unit": old.definition.unit} if old.definition else {}),
            },
            Phase.REVIEW if snapshot.batches else Phase.IMPORT,
        )
        return changed.number

    def candidate_rows(self, request_id, revision, catalog, batches, codes=None):
        return self.db.execute(
            """SELECT c.code,c.model,c.score,c.reason,c.verdict AS original_verdict,
        coalesce(r.verdict,c.verdict) AS verdict, o.body
        FROM candidates c JOIN offers o ON (o.org,o.id)=(c.org,c.offer)
        LEFT JOIN LATERAL (SELECT verdict FROM reviews x WHERE x.org=c.org AND x.request_id=%s AND x.code=c.code AND x.offer=c.offer AND x.revision<=%s ORDER BY x.revision DESC LIMIT 1) r ON true
        WHERE c.catalog=%s AND c.batch=ANY(%s) AND (%s::text[] IS NULL OR c.code=ANY(%s))
        ORDER BY c.code,c.offer""",
            (request_id, revision, catalog, list(batches), codes, codes),
        )

    def for_snapshot(self, snapshot: Snapshot) -> tuple[Pair, ...]:
        revision = snapshot.revision
        lines = {line.code: line for line in revision.lines}
        return tuple(
            judge(
                lines[row["code"]],
                OFFERS.validate_python(row["body"]),
                Verdict(row["verdict"]),
                row["model"],
                row["score"],
            )
            for row in self.candidate_rows(
                revision.id, revision.number, snapshot.catalog, snapshot.batches.values()
            )
        )

    def save_scenario(self, actor: Actor, command: Calculation, result: Scenario) -> None:
        head = self.head(command.request_id, command.revision, True)
        saved = self.db.execute(
            "SELECT request_id,revision,policy FROM scenarios WHERE id=%s", (command.key,)
        ).fetchone()
        if saved:
            if (saved["request_id"], saved["revision"], saved["policy"]) != (
                command.request_id,
                command.revision,
                body(command.policy).obj,
            ):
                raise Failure("Ключ другого расчёта", 409)
            return
        if head["phase"] not in (Phase.READY, Phase.REVIEW):
            raise Failure("Состояние изменилось во время расчёта", 409)
        self.db.execute(
            "INSERT INTO scenarios(id,request_id,revision,policy,body,creator) VALUES(%s,%s,%s,%s,%s,%s)",
            (
                command.key,
                command.request_id,
                command.revision,
                body(command.policy),
                body(result),
                actor.user,
            ),
        )
        self.db.execute(
            "UPDATE requests SET phase='ready',updated=now() WHERE id=%s", (command.request_id,)
        )
        self.event(
            actor.user,
            "calculated",
            command.request_id,
            {"scenario": command.key, "revision": command.revision, "status": result.status},
        )

    def scenario(self, request_id: str, revision: int, key: str) -> tuple[Policy, Scenario]:
        row = self.one(
            "SELECT policy,body FROM scenarios WHERE request_id=%s AND revision=%s AND id=%s",
            (request_id, revision, key),
        )
        return POLICY.validate_python(row["policy"]), RESULT.validate_python(row["body"])

    def save(self, actor: Actor, request_id: str, decision: Approval, phase: Phase) -> None:
        self.db.execute(
            "INSERT INTO decisions(request_id,revision,scenario,actor,phase,note) VALUES(%s,%s,%s,%s,%s,%s)",
            (request_id, decision.revision, decision.scenario, actor.user, phase, decision.comment),
        )
        self.db.execute(
            "UPDATE requests SET phase=%s,selected=%s,updated=now() WHERE id=%s",
            (phase, decision.scenario, request_id),
        )
        self.event(
            actor.user,
            phase,
            request_id,
            {"revision": decision.revision, "scenario": decision.scenario},
        )
