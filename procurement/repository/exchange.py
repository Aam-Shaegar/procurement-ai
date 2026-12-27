from procurement.domain.types import Actor, Draft, Failure, Receipt, Role
from procurement.repository.base import body
from procurement.repository.cabinet import BASELINE, CabinetRepository


class ExchangeRepository(CabinetRepository):
    def study_inputs(self, request_id: str, revision: int, scenario: str, batches: list[str]) -> dict:
        info = self.one(
            """SELECT base.id reference,base.amount baseline,f.digest demand_digest FROM scenarios s
            JOIN revisions v ON (v.org,v.request_id,v.number)=(s.org,s.request_id,s.revision)
            JOIN items i ON i.org=v.org AND i.catalog=v.catalog AND i.ordinal=1
            JOIN files f ON f.org=i.org AND f.id=split_part(i.body->>'source','/',1)"""
            + BASELINE
            + " WHERE s.request_id=%s AND s.revision=%s AND s.id=%s",
            (request_id, revision, scenario),
        )
        info["prices"] = self.db.execute(
            """SELECT payload->'command'->>'digest' digest,payload->'command'->'terms' terms,
            payload->'command'->'layout' layout,processed,errors FROM jobs
            WHERE kind='import' AND state='done' AND request_id=%s AND id=ANY(%s)""",
            (request_id, batches),
        ).fetchall()
        if len(info["prices"]) != len(batches):
            raise Failure("Нет полного набора исходных файлов", 409)
        return info

    def workbook_info(self, request_id: str) -> dict:
        return self.one(
            """SELECT coalesce(q.company_name,o.name) company,q.title,
            coalesce(q.warehouse_name,w.name) warehouse,coalesce(q.warehouse_division,w.division) division
            FROM requests q JOIN organizations o USING(org)
            JOIN warehouses w ON (w.org,w.id)=(q.org,q.warehouse) WHERE q.id=%s""",
            (request_id,),
        )

    def register_connector(self, actor: Actor, login: str, secret: str) -> None:
        member = self.actor(login)
        if member.roles != {Role.CONNECTOR}:
            raise Failure("Нужна отдельная учётная запись коннектора")
        self.db.execute(
            """INSERT INTO connectors(login,digest,epoch) SELECT login,%s,epoch FROM members WHERE login=%s
        ON CONFLICT(org) DO UPDATE SET login=excluded.login,digest=excluded.digest,epoch=excluded.epoch,created=now()""",
            (secret, login),
        )
        self.event(actor.user, "connector_rotated", login, {})

    def connector(self, hashed: str) -> Actor:
        row = self.db.execute(
            """SELECT m.login,m.roles,m.max_amount,m.category,m.epoch
            FROM organizations o JOIN members m USING(org) JOIN connectors c USING(org,login,epoch)
            WHERE o.enabled AND m.enabled AND c.digest=%s FOR SHARE""",
            (hashed,),
        ).fetchone()
        if not row:
            raise Failure("Доступ коннектора отозван", 401)
        return self.member_actor(row, False)

    def existing(self, scenario: str) -> dict | None:
        return self.db.execute(
            "SELECT id,channel FROM exports WHERE scenario=%s", (scenario,)
        ).fetchone()

    def create_export(
        self, actor: Actor, key: str, request_id: str, drafts: list[Draft], channel: str
    ) -> None:
        first = drafts[0]
        saved = self.db.execute(
            "INSERT INTO exports(id,request_id,revision,scenario,actor,channel) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (key, request_id, first.revision, first.scenario, actor.user, channel),
        )
        if not saved.rowcount:
            raise Failure("Ключ повторной отправки занят", 409)
        for draft in drafts:
            self.db.execute(
                "INSERT INTO drafts(id,export_id,supplier,body,state) VALUES(%s,%s,%s,%s,'pending')",
                (draft.key, key, draft.supplier, body(draft)),
            )
        self.db.execute(
            "UPDATE requests SET phase='exporting',updated=now() WHERE id=%s", (request_id,)
        )
        self.event(actor.user, "exporting", request_id, {"key": key, "drafts": [d.key for d in drafts]})

    def restart(self, actor: Actor, key: str) -> None:
        count = self.db.execute(
            "UPDATE drafts SET state='pending',issue=NULL,updated=now() WHERE export_id=%s AND state='failed'",
            (key,),
        ).rowcount
        if count:
            self.event(actor.user, "retry", key, {"count": count})

    def list_drafts(self, request_id: str) -> list[dict]:
        return self.db.execute(
            """SELECT d.id,d.supplier,d.state,d.number,d.issue,d.updated,d.export_id,e.scenario,e.revision,e.channel
        FROM drafts d JOIN exports e ON (e.org,e.id)=(d.org,d.export_id) WHERE e.request_id=%s ORDER BY d.supplier""",
            (request_id,),
        ).fetchall()

    def outstanding(self) -> list[dict]:
        rows = self.db.execute("""SELECT d.body,e.request_id,tenant() organization,1 schema_version,'RUB' currency,
        (v.due<current_date OR EXISTS(SELECT 1 FROM jsonb_array_elements(d.body->'rows') line JOIN offers o ON o.id=line->>'offer'
        WHERE (o.body->>'valid')::date<current_date)) AS reconcile_only
        FROM drafts d JOIN exports e ON (e.org,e.id)=(d.org,d.export_id)
        JOIN requests q ON (q.org,q.id,q.number,q.selected)=(e.org,e.request_id,e.revision,e.scenario)
        JOIN revisions v ON (v.org,v.request_id,v.number)=(e.org,e.request_id,e.revision)
        WHERE e.channel='onec' AND d.state='pending' AND q.phase='exporting' ORDER BY d.updated LIMIT 50""").fetchall()
        return [{**row.pop("body"), **row} for row in rows]

    def acknowledge(self, actor: Actor, receipt: Receipt, error: str, channel: str) -> dict:
        info = self.one(
            """SELECT e.request_id,e.id FROM exports e JOIN drafts d ON (e.org,e.id)=(d.org,d.export_id)
        WHERE d.id=%s AND e.channel=%s""",
            (receipt.key, channel),
        )
        request = self.head(info["request_id"], lock=True)
        old = self.one("SELECT state,number FROM drafts WHERE id=%s FOR UPDATE", (receipt.key,))
        if old["state"] in {"received", "posted"}:
            if old["number"] != receipt.number or (old["state"] == "posted") != receipt.posted:
                raise Failure("Уже зарегистрирована другая квитанция", 409)
            return old
        if old["state"] == "failed" and error:
            return old
        if request["phase"] != "exporting":
            raise Failure("Передача остановлена", 409)
        state = "failed" if error else "posted" if receipt.posted else "received"
        self.db.execute(
            "UPDATE drafts SET state=%s,number=%s,issue=%s,updated=now() WHERE id=%s",
            (state, receipt.number or None, error or None, receipt.key),
        )
        if not error:
            self.db.execute(
                "INSERT INTO receipts(draft,number,posted,actor) VALUES(%s,%s,%s,%s)",
                (receipt.key, receipt.number, receipt.posted, actor.user),
            )
        self.event(actor.user, "receipt", request["id"], {"key": receipt.key, "state": state})
        pending = self.one(
            "SELECT count(*) n FROM drafts WHERE export_id=%s AND state<>'received'", (info["id"],)
        )
        if not pending["n"]:
            self.db.execute(
                "UPDATE requests SET phase='sent',updated=now() WHERE id=%s", (request["id"],)
            )
            self.event(actor.user, "sent", request["id"], {"export": info["id"]})
        return {"state": state, "number": receipt.number or None}
