from datetime import date

from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from procurement.domain.settlement import Acceptance, Arrival, Reconciliation
from procurement.domain.types import Actor, Draft, Failure
from procurement.repository.base import body
from procurement.repository.cabinet import BASELINE
from procurement.repository.operations import OperationsRepository

TOTALS = (
    """WITH estimates AS (
    SELECT e.request_id,e.id,e.scenario,(s.body->'total'->>'amount')::numeric planned,
    base.id reference_scenario,base.amount baseline
    FROM exports e JOIN scenarios s ON (e.org,e.scenario)=(s.org,s.id)
"""
    + BASELINE
    + ") "
)
LATEST = """LEFT JOIN LATERAL (SELECT * FROM acceptances a WHERE a.draft=d.id ORDER BY version DESC LIMIT 1) a ON true"""
FACT = TypeAdapter(Acceptance)
DRAFT = TypeAdapter(Draft)
ROWS = TypeAdapter(tuple[Arrival, ...])


class SettlementRepository(OperationsRepository):
    def receipt_for_update(self, key: str) -> dict:
        item = self.one(
            """SELECT e.request_id,e.created::date created,d.body,e.channel,r.number FROM receipts r
            JOIN drafts d ON (d.org,d.id)=(r.org,r.draft) JOIN exports e ON (e.org,e.id)=(d.org,d.export_id)
            WHERE d.id=%s AND NOT r.posted""",
            (key,),
        )
        head = self.head(item["request_id"], lock=True)
        latest = self.one(
            "SELECT coalesce(max(version),0) version FROM acceptances WHERE draft=%s", (key,)
        )
        return {**item, **latest, "draft": DRAFT.validate_python(item["body"]), "phase": head["phase"]}

    def acceptance(self, key: str) -> Acceptance | None:
        row = self.db.execute(
            "SELECT payload->'command' command FROM acceptances WHERE id=%s", (key,)
        ).fetchone()
        return FACT.validate_python(row["command"]) if row else None

    def save_fact(self, actor: Actor, command: Acceptance, result: Reconciliation) -> None:
        payload = Jsonb({"command": body(command).obj, "differences": body(result).obj["differences"]})
        inserted = self.db.execute(
            """INSERT INTO acceptances(id,draft,version,actor,note,reference,payload,actual,missing,excess,late)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (
                command.key,
                command.draft,
                command.previous + 1,
                actor.user,
                command.note,
                command.reference,
                payload,
                result.actual,
                result.missing,
                result.excess,
                result.late,
            ),
        )
        if not inserted.rowcount:
            raise Failure("Повтор ключа или версия приёмки изменилась", 409)
        self.db.execute(
            """INSERT INTO arrivals(acceptance,code,offer,units,goods,delivery,arrived)
           SELECT %s,code,offer,units,goods,delivery,arrived FROM jsonb_to_recordset(%s)
           t(code text,offer text,units bigint,goods numeric,delivery numeric,arrived date)""",
            (command.key, Jsonb(ROWS.dump_python(command.rows, mode="json"))),
        )

    def reconcile_request(self, request_id: str) -> dict:
        estimates = self.one(TOTALS + "SELECT * FROM estimates WHERE request_id=%s", (request_id,))
        rows = self.db.execute(
            """SELECT d.id,d.supplier,d.number,d.body->'rows' plan,a.version,a.actual,a.missing,a.excess,a.late,
            a.reference,a.note,a.payload,a.actor,a.recorded FROM drafts d """
            + LATEST
            + " WHERE d.export_id=%s ORDER BY d.supplier",
            (estimates["id"],),
        ).fetchall()
        history = self.db.execute(
            """SELECT d.supplier,a.version,a.actor,a.recorded,a.reference,a.note,a.actual
           FROM acceptances a JOIN drafts d ON d.id=a.draft WHERE d.export_id=%s
           ORDER BY a.recorded DESC LIMIT 100""",
            (estimates["id"],),
        ).fetchall()
        return {**estimates, "suppliers": rows, "history": history}

    def close_request(self, actor: Actor, request_id: str, command: Acceptance, complete: bool) -> None:
        self.db.execute(
            "UPDATE requests SET phase=CASE WHEN %s THEN 'received' ELSE phase END,updated=now() WHERE id=%s",
            (complete, request_id),
        )
        self.event(
            actor.user,
            "received" if complete else "arrival",
            request_id,
            {"draft": command.draft, "key": command.key, "version": command.previous + 1},
            max(r.arrived for r in command.rows),
        )

    def observations(self) -> dict:
        stats = self.one("""WITH live AS (
           SELECT id,phase FROM requests WHERE pilot_date IS NULL
         ), decisions AS (
           SELECT offer,code,verdict FROM reviews WHERE request_id IN (SELECT id FROM live)
         ) SELECT
         (SELECT count(*) FROM live) requests,
         (SELECT count(*) FROM live WHERE phase='sent') awaiting,
         (SELECT count(*) FROM (SELECT DISTINCT offer,code FROM decisions) reviewed) manual,
         (SELECT count(*) FROM (SELECT DISTINCT c.offer,c.code FROM candidates c JOIN jobs j ON j.id=c.batch
           WHERE j.state='done' AND j.request_id IN (SELECT id FROM live)) known) pairs,
         (SELECT count(*) FROM (SELECT offer,code FROM decisions GROUP BY offer,code HAVING count(DISTINCT verdict)>1 OR bool_or(verdict='undo')) changed) amended,
         (SELECT count(*) FROM decisions WHERE verdict='undo') corrections""")
        stats["orders"] = self.closed_orders(date.min, date.max)
        return stats

    def company_title(self) -> str:
        return self.one("SELECT name FROM organizations WHERE org=%s", (self.org,))["name"]

    def closed_orders(self, start: date, end: date) -> list[dict]:
        return self.db.execute(
            TOTALS
            + """SELECT max(f.recorded)::date closed,e.planned,e.baseline,
            coalesce(q.definition->>'unit','шт') unit,sum(a.actual) actual,sum(a.missing) missing,
            sum(a.excess) excess,sum(a.late) late FROM estimates e JOIN drafts d ON d.export_id=e.id """
            + LATEST
            + """ LEFT JOIN acceptances f ON f.draft=d.id AND f.version=1
            JOIN requests q ON q.id=e.request_id WHERE q.phase='received'
            GROUP BY e.id,e.planned,e.baseline,q.definition->>'unit'
            HAVING count(*)=count(a.id) AND count(*)=count(f.id)
            AND max(f.recorded)::date BETWEEN %s AND %s""",
            (start, end),
        ).fetchall()
