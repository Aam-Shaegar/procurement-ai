from psycopg import sql

from procurement.domain.rules import judge
from procurement.domain.types import RULES, Actor, Role, Verdict
from procurement.repository.access import AccessRepository
from procurement.repository.requests import LINES, OFFERS

BASELINE = """ LEFT JOIN LATERAL (
     SELECT c.id,(c.body->'total'->>'amount')::numeric amount FROM scenarios c
     WHERE c.org=s.org AND c.request_id=s.request_id AND c.revision=s.revision
      AND (c.created::date=s.created::date OR EXISTS (
          SELECT 1 FROM requests z WHERE (z.org,z.id)=(s.org,s.request_id) AND z.pilot_date IS NOT NULL
      )) AND c.policy->>'objective'='current'
      AND (c.policy-'objective'-'seconds'-'penalty')=(s.policy-'objective'-'seconds'-'penalty')
      AND (c.policy->>'penalty')::numeric=(s.policy->>'penalty')::numeric
      AND c.body->>'status'='current' AND c.body->'uncovered'='{}'::jsonb
      ORDER BY c.created DESC,c.id LIMIT 1
    ) base ON true """

SUMMARY = """WITH matrix AS (
 SELECT i.ordinal,i.code,i.body,t.offers,coalesce(t.covered,false) covered,
 coalesce(t.disputed,false) disputed,coalesce(t.missing_price,false) missing_price,t.expired
 FROM items i CROSS JOIN LATERAL (
   SELECT count(*) AS offers,
   bool_or(verdict IN ('exact','analog') AND amount IS NOT NULL AND NOT expired AND on_time AND in_stock AND currency='RUB') AS covered,
   bool_or(verdict IN ('review','clarify','undo')) AS disputed,
   bool_or(amount IS NULL) AS missing_price,
   count(*) FILTER(WHERE expired) AS expired
   FROM (
     SELECT coalesce(l.verdict,c.verdict) AS verdict, o.body->'price'->>'amount' AS amount,
     (o.body->>'valid')::date < coalesce(%(pilot_date)s::date,current_date) AS expired,
     coalesce(%(pilot_date)s::date,current_date)<=%(due)s AND (o.body->>'arrival')::date<=%(due)s AS on_time,
     (o.body->>'stock')::int / (o.body->>'step')::int * (o.body->>'step')::int
        >= (o.body->>'minimum')::int AS in_stock,
     o.body->'price'->>'currency' AS currency
     FROM candidates c JOIN offers o ON (o.org,o.id)=(c.org,c.offer)
     LEFT JOIN LATERAL (
       SELECT verdict FROM reviews r WHERE r.org=c.org AND r.request_id=%(id)s
       AND r.code=c.code AND r.offer=c.offer AND r.revision<=%(rev)s
       ORDER BY r.revision DESC LIMIT 1
     ) l ON true
     WHERE (c.org,c.catalog,c.code)=(i.org,i.catalog,i.code) AND c.batch=ANY(%(batches)s)
   ) active
 ) t WHERE i.catalog=%(catalog)s
) """


def parameters(head):
    return {
        "id": head["id"],
        "rev": head["number"],
        "due": head["due"],
        "pilot_date": head.get("pilot_date"),
        "catalog": head["catalog"],
        "batches": list(head["batches"].values()),
    }


class CabinetRepository(AccessRepository):
    def profile(self, actor: Actor) -> dict:
        organization = self.one("SELECT name,config_version FROM organizations")
        settings = (
            self.preferences()
            if actor.roles.intersection(
                {Role.OWNER, Role.OPERATOR, Role.BUYER, Role.ACCOUNTANT, Role.MANAGER, Role.EXPERT}
            )
            else None
        )
        return {
            "actor": actor,
            **organization,
            **({"preferences": settings, "assortment": self.assortment()} if settings else {}),
            **self.locations(),
            "rules": RULES,
        }

    def queue(self, login: str, warehouse: str, phase: str, search: str, offset: int) -> list[dict]:
        rows = self.db.execute(
            """SELECT q.id,q.title,q.author,q.warehouse,q.warehouse_name,q.warehouse_division,
        q.phase,q.number,q.updated,q.category,q.definition,q.pilot_date,r.due,r.batches,r.catalog,
        (s.updated IS NULL OR s.updated<q.updated) unread FROM requests q
        JOIN revisions r ON (q.org,q.id,q.number)=(r.org,r.request_id,r.number)
        LEFT JOIN seen s ON (q.org,q.id)=(s.org,s.request_id) AND s.login=%s
        WHERE (%s='' OR warehouse=%s) AND (%s='' OR phase=%s) AND
        (%s='' OR strpos(lower(q.title || ' ' || q.id),lower(%s))>0)
        ORDER BY q.updated DESC,q.id LIMIT 50 OFFSET %s""",
            (login, warehouse, warehouse, phase, phase, search, search, offset),
        ).fetchall()
        for row in rows:
            row.update(self.summary(row))
        return rows

    def summary(self, head: dict) -> dict:
        return self.one(
            SUMMARY
            + """SELECT count(*) AS total,count(*) FILTER(WHERE covered) AS covered,
        count(*) FILTER(WHERE disputed) AS disputed,count(*) FILTER(WHERE NOT covered) AS remaining,
        count(*) FILTER(WHERE missing_price OR offers=0) AS missing_price,coalesce(sum(expired),0)::int AS expired FROM matrix""",
            parameters(head),
        )

    def workspace(self, request_id: str, login: str) -> dict:
        head = self.head(request_id)
        summary = self.summary(head)
        jobs = self.db.execute(
            """SELECT id,kind,state,processed,errors,attempt,result,updated,
        payload->'command'->'terms'->>'supplier' AS supplier,
        payload->'command'->>'file_id' AS file_id FROM jobs WHERE request_id=%s ORDER BY created DESC LIMIT 50""",
            (request_id,),
        ).fetchall()
        scenarios = self.db.execute(
            """WITH recent AS (
             SELECT * FROM scenarios WHERE request_id=%s ORDER BY (id=%s) DESC,created DESC,id LIMIT 30
            )
            SELECT s.id,s.revision,s.policy,s.body,s.creator,s.created,base.id reference_scenario,base.amount baseline,
            v.due>=coalesce(q.pilot_date,current_date) AND NOT EXISTS (
              SELECT 1 FROM jsonb_array_elements(s.body->'rows') line JOIN offers o ON o.org=s.org AND o.id=line->>'offer'
              WHERE (o.body->>'valid')::date<coalesce(q.pilot_date,current_date)
            ) active
            FROM recent s JOIN revisions v ON (v.org,v.request_id,v.number)=(s.org,s.request_id,s.revision)
            JOIN requests q ON (q.org,q.id)=(s.org,s.request_id)"""
            + BASELINE
            + " ORDER BY (s.id=%s) DESC,s.created DESC,s.id",
            (request_id, head["selected"], head["selected"]),
        ).fetchall()
        decisions = self.db.execute(
            "SELECT actor,phase,note,revision,scenario,created FROM decisions WHERE request_id=%s ORDER BY created DESC LIMIT 30",
            (request_id,),
        ).fetchall()
        history = self.db.execute(
            "SELECT number,changes,editor,created FROM revisions WHERE request_id=%s ORDER BY number DESC LIMIT 30",
            (request_id,),
        ).fetchall()
        attachments = self.db.execute(
            """WITH refs AS (
        SELECT payload->'command'->>'file_id' id, payload->'command'->'terms'->>'supplier' label
        FROM jobs WHERE request_id=%s AND id=ANY(%s) AND state='done'
        UNION SELECT split_part(body->>'source','/',1),'Потребность' FROM items WHERE catalog=%s AND ordinal=1)
        SELECT f.original,f.digest,f.length,f.preview,r.label FROM refs r JOIN files f ON f.id=r.id ORDER BY r.label""",
            (request_id, list(head["batches"].values()), head["catalog"]),
        ).fetchall()
        self.db.execute(
            "INSERT INTO seen(login,request_id,updated) VALUES(%s,%s,%s) ON CONFLICT(org,login,request_id) DO UPDATE SET updated=excluded.updated",
            (login, request_id, head["updated"]),
        )
        return {
            "request": head,
            "summary": summary,
            "jobs": jobs,
            "scenarios": scenarios,
            "decisions": decisions,
            "history": history,
            "attachments": attachments,
        }

    def matrix(
        self,
        request_id: str,
        revision: int,
        search: str,
        scope: str,
        order: str,
        offset: int,
        limit: int,
    ) -> dict:
        head = self.head(request_id, revision)
        filters = {
            "all": "true",
            "review": "disputed",
            "uncovered": "NOT covered",
            "missing": "missing_price OR offers=0",
            "covered": "covered",
            "expired": "expired>0",
        }
        orders = {
            "line": "ordinal",
            "name": "body->>'name',ordinal",
            "quantity": "(body->>'quantity')::int DESC,ordinal",
            "offers": "offers DESC,ordinal",
        }
        query = sql.SQL(
            SUMMARY
            + """SELECT *,count(*) OVER() AS filtered FROM matrix WHERE ({}) AND
        strpos(lower(code||' '||(body->>'name')),lower(%(search)s))>0
        ORDER BY {} LIMIT %(limit)s OFFSET %(offset)s"""
        ).format(sql.SQL(filters[scope]), sql.SQL(orders[order]))
        rows = self.db.execute(
            query, {**parameters(head), "search": search, "offset": offset, "limit": limit}
        ).fetchall()
        lines = {row["code"]: LINES.validate_python(row["body"]) for row in rows}
        cells: dict[str, list] = {key: [] for key in lines}
        if lines:
            for candidate in self.candidate_rows(
                request_id, revision, head["catalog"], head["batches"].values(), list(lines)
            ):
                code = candidate["code"]
                offer = OFFERS.validate_python(candidate["body"])
                cells[code].append(judge(lines[code], offer, Verdict(candidate["verdict"])))
        return {
            "count": rows[0]["filtered"] if rows else 0,
            "rows": [{**row, "pairs": cells[row["code"]]} for row in rows],
        }

    def recent_jobs(self) -> list[dict]:
        return self.db.execute(
            "SELECT id,kind,state,processed,errors,updated,attempt,created FROM jobs ORDER BY updated DESC LIMIT 100"
        ).fetchall()
