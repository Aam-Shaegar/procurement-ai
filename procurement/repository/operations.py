from psycopg.types.json import Jsonb

from procurement.repository.exchange import ExchangeRepository


class OperationsRepository(ExchangeRepository):
    def distribute(self, groups: dict) -> bool:
        rows = self.db.execute(
            """WITH locked AS (
            SELECT event FROM outbox WHERE sent IS NULL AND EXISTS (SELECT 1 FROM organizations WHERE enabled) ORDER BY event FOR UPDATE SKIP LOCKED LIMIT 200
        ), batch AS (
            UPDATE outbox SET sent=clock_timestamp() FROM locked WHERE outbox.event=locked.event RETURNING outbox.event
        ), recipients AS (
            SELECT key kind,ARRAY(SELECT jsonb_array_elements_text(value)) roles FROM jsonb_each(%s)
        ), published AS (
            INSERT INTO notices(login,event)
            SELECT m.login,b.event FROM batch b JOIN events e ON e.id=b.event JOIN recipients r USING(kind)
            JOIN members m ON m.enabled AND m.roles && r.roles ON CONFLICT DO NOTHING
        ) SELECT count(*) n FROM batch""",
            (Jsonb(groups),),
        ).fetchone()
        return bool(rows and rows["n"])

    def messages(self, login: str, kinds: list[str]) -> dict:
        items = self.db.execute(
            """SELECT e.id,e.kind,e.subject,e.recorded,n.seen,e.details->>'state' state
         FROM notices n JOIN events e ON (e.org,e.id)=(n.org,n.event)
         WHERE n.login=%s AND e.kind=ANY(%s) ORDER BY e.id DESC LIMIT 50""",
            (login, kinds),
        ).fetchall()
        unread = self.one(
            """SELECT count(*) n FROM notices n JOIN events e ON (e.org,e.id)=(n.org,n.event)
         WHERE n.login=%s AND e.kind=ANY(%s) AND n.seen IS NULL""",
            (login, kinds),
        )
        return {"items": items, "unread": unread["n"]}

    def read(self, login: str, through: int) -> None:
        self.db.execute(
            "UPDATE notices SET seen=now() WHERE login=%s AND seen IS NULL AND event<=%s",
            (login, through),
        )

    def health(self) -> dict:
        return self.one("""SELECT
         (SELECT count(*) FROM jobs WHERE state='queued') queued,
         (SELECT count(*) FROM jobs WHERE state='running') running,
         (SELECT count(*) FROM jobs WHERE state='running' AND lease<now()) abandoned,
         (SELECT count(*) FROM jobs WHERE state='failed' AND updated>now()-interval '24 hours') failed,
         (SELECT coalesce(extract(epoch FROM now()-min(created))::int,0) FROM jobs WHERE state IN ('queued','running')) age,
         (SELECT coalesce(percentile_disc(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM updated-created))::float8,0) FROM jobs WHERE kind='calculate' AND state='done' AND updated>now()-interval '24 hours') solver_p95,
         (SELECT coalesce(sum(processed),0) FROM jobs WHERE kind='import' AND state='done' AND updated>now()-interval '24 hours') processed,
         (SELECT coalesce(sum(errors),0) FROM jobs WHERE kind='import' AND state='done' AND updated>now()-interval '24 hours') errors,
         (SELECT count(*) FROM outbox WHERE sent IS NULL) backlog,
         (SELECT count(*) FROM drafts WHERE state IN ('posted','failed')) reconciliation,
         (SELECT max(created) FROM receipts) last_receipt,
         (SELECT to_timestamp(max(minute_slot)*60) FROM access_windows WHERE starts_with(subject,'bridge:')) last_contact,
         (SELECT max(recorded) FROM events WHERE kind='prediction') last_prediction,
         (SELECT count(*) FROM events WHERE kind='prediction' AND details->>'model'='unavailable' AND recorded>now()-interval '24 hours') model_failures,
         (SELECT count(*) FROM events WHERE kind='prediction' AND recorded>now()-interval '24 hours') predictions,
         (SELECT coalesce(sum(length),0) FROM files) object_bytes""")
