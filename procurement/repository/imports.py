import hashlib
import json
from dataclasses import replace
from datetime import date
from uuid import uuid4

from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from procurement.domain.catalog import CATALOG_RULES, Category
from procurement.domain.imports import ImportCommand, Parsed
from procurement.domain.types import RULES, Actor, Failure, Phase, Specification
from procurement.repository.accounts import Accounts
from procurement.repository.base import body
from procurement.repository.requests import DEFINITION, OFFERS, Requests
from procurement.service.imports import Job
from procurement.service.ports import Snapshot

IMPORT = TypeAdapter(ImportCommand)
SPEC = TypeAdapter(Specification)


class ImportRepository(Requests, Accounts):
    def register_file(
        self, actor: Actor, digest: str, name: str, size: int, sheets: list[dict]
    ) -> dict:
        saved = self.db.execute(
            "INSERT INTO files(id,digest,original,length,preview,creator) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(org,digest) DO NOTHING RETURNING *",
            (uuid4().hex, digest, name, size, Jsonb(sheets), actor.user),
        ).fetchone()
        if saved:
            self.event(actor.user, "uploaded", saved["id"], {"bytes": size})
            return saved
        return self.one("SELECT * FROM files WHERE digest=%s", (digest,))

    def file(self, file_id: str) -> dict:
        return self.one("SELECT * FROM files WHERE id=%s", (file_id,))

    def import_profile(self, request_id: str) -> tuple[Category | None, date | None]:
        row = self.one("SELECT definition,pilot_date FROM requests WHERE id=%s", (request_id,))
        definition = DEFINITION.validate_python(row["definition"]) if row["definition"] else None
        return definition, row["pilot_date"]

    def template(self, supplier: str, category: str = "fasteners") -> dict | None:
        return self.db.execute(
            "SELECT version,headers,mapping FROM templates WHERE supplier=%s AND category=%s ORDER BY version DESC LIMIT 1",
            (supplier, category),
        ).fetchone()

    def queue_import(
        self, actor: Actor, command: ImportCommand, headers: list[str], template_version: int
    ) -> str:
        payload = body(command).obj
        fingerprint = {key: payload[key] for key in ("digest", "layout", "terms")}
        source = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
        head = self.head(command.request_id, lock=True)
        supplier = command.terms.supplier
        existing = self.db.execute(
            """SELECT id,actor,state,result FROM jobs WHERE kind='import' AND request_id=%s
            AND source=%s AND (revision=%s OR id=%s OR state IN ('queued','running'))
            LIMIT 1 FOR UPDATE""",
            (command.request_id, source, command.revision, head["batches"].get(supplier)),
        ).fetchone()
        if existing and not (
            existing["state"] == "failed" and existing["result"].get("template_changed")
        ):
            return existing["id"]
        self.head(command.request_id, command.revision)
        if supplier not in head["suppliers"] or head["phase"] in {"exporting", "sent", "received"}:
            raise Failure("Импорт для этого поставщика недоступен", 409)
        if existing:
            if existing["actor"] != actor.user:
                raise Failure("Вернуться к заданию может его автор", 403)
            self.db.execute(
                """UPDATE jobs SET state='queued',updated=now(),lease=NULL,result='{}',
                max_attempt=attempt+3,payload=payload || %s WHERE id=%s""",
                (Jsonb({"template_version": template_version, "command": payload}), existing["id"]),
            )
            self.event(actor.user, "template_reviewed", existing["id"], {"version": template_version})
            return existing["id"]
        key = uuid4().hex
        self.db.execute(
            "INSERT INTO jobs(id,kind,request_id,revision,source,actor,payload) VALUES(%s,'import',%s,%s,%s,%s,%s)",
            (
                key,
                command.request_id,
                command.revision,
                source,
                actor.user,
                Jsonb(
                    {
                        "command": payload,
                        "catalog": head["catalog"],
                        "headers": headers,
                        "template_version": template_version,
                        "previous": head["batches"].get(supplier),
                    }
                ),
            ),
        )
        self.event(actor.user, "import_queued", command.request_id, {"job": key})
        return key

    def claim(self, kind: str) -> dict | None:
        abandoned = self.db.execute(
            """SELECT id,attempt FROM jobs WHERE kind=%s AND state='running' AND lease<now() AND attempt>=max_attempt
            AND EXISTS (SELECT 1 FROM organizations WHERE enabled)
            ORDER BY lease FOR UPDATE SKIP LOCKED LIMIT 20""",
            (kind,),
        ).fetchall()
        for row in abandoned:
            self.fail_job(
                row["id"],
                row["attempt"],
                Failure(
                    "После трёх прерываний автоматический повтор остановлен. Проверьте задание", 503
                ),
            )
        return self.db.execute(
            """WITH picked AS (SELECT id FROM jobs WHERE kind=%s AND attempt<max_attempt AND EXISTS (SELECT 1 FROM organizations WHERE enabled) AND
        (state='queued' OR (state='running' AND lease<now())) ORDER BY created FOR UPDATE SKIP LOCKED LIMIT 1)
        UPDATE jobs j SET state='running',attempt=attempt+1,lease=now()+interval '3 minutes',updated=now()
        FROM picked WHERE j.id=picked.id RETURNING j.*""",
            (kind,),
        ).fetchone()

    def claim_import(self) -> Job | None:
        row = self.claim("import")
        if not row:
            return None
        return Job(
            row["id"],
            row["actor"],
            row["processed"],
            row["attempt"],
            IMPORT.validate_python(row["payload"]["command"]),
            row["payload"]["catalog"],
        )

    def current(self, request_id: str) -> Snapshot:
        head = self.head(request_id, lock=True)
        return self.load_revision(request_id, head["number"])

    def identities(self, supplier: str) -> list[dict]:
        return [
            {**row, "spec": SPEC.validate_python(row["spec"])}
            for row in self.db.execute(
                "SELECT code,sku,spec FROM identities WHERE supplier=%s", (supplier,)
            )
        ]

    def checkpoint(self, job: Job, rows: list[Parsed], custom: bool = False) -> None:
        errors = [{"n": r.ordinal, "detail": r.issues} for r in rows if r.issues]
        updated = self.db.execute(
            """UPDATE jobs SET processed=processed+%s,errors=errors+%s,updated=now(),lease=now()+interval '3 minutes'
        WHERE id=%s AND attempt=%s AND state='running' AND processed=%s""",
            (
                len(rows),
                len(errors),
                job.id,
                job.attempt,
                rows[0].ordinal - job.command.layout.header - 1,
            ),
        )
        if not updated.rowcount:
            raise Failure("Задание отменено или передано другому процессу", 409)
        offers = [
            {"n": r.ordinal, "body": OFFERS.dump_python(r.offer, mode="json"), "cells": r.cells}
            for r in rows
            if r.offer
        ]
        pairs = [
            {
                "code": p.code,
                "offer": p.offer.id,
                "verdict": p.verdict,
                "reason": p.reason,
                "score": p.score,
                "model": p.model,
            }
            for r in rows
            for p in r.pairs
        ]
        self.db.execute(
            """INSERT INTO offers(batch,ordinal,id,sku,body,original)
        SELECT %s,n,body->>'id',body->>'sku',body,cells FROM jsonb_to_recordset(%s) t(n int,body jsonb,cells jsonb)""",
            (job.id, Jsonb(offers)),
        )
        self.db.execute(
            """INSERT INTO candidates(batch,catalog,code,offer,verdict,reason,score,model,rules)
        SELECT %s,%s,code,offer,verdict,reason,score,model,%s FROM jsonb_to_recordset(%s)
        t(code text,offer text,verdict text,reason text,score real,model text)""",
            (job.id, job.catalog, CATALOG_RULES if custom else RULES, Jsonb(pairs)),
        )
        if errors:
            self.db.execute(
                "INSERT INTO errors(batch,ordinal,detail) SELECT %s,n,detail FROM jsonb_to_recordset(%s) t(n int,detail jsonb)",
                (job.id, Jsonb(errors)),
            )

    def fail_job(self, key: str, attempt: int, error: Failure) -> None:
        row = self.db.execute(
            "UPDATE jobs SET state='failed',updated=now(),result=%s WHERE id=%s AND attempt=%s AND state='running' RETURNING actor,request_id",
            (Jsonb({"message": str(error), "status": error.status, **error.details}), key, attempt),
        ).fetchone()
        if row:
            self.event(
                row["actor"], "job_failed", row["request_id"], {"job": key, "status": error.status}
            )

    def register_template(self, job: Job, current: Snapshot, row: dict) -> int:
        supplier = job.command.terms.supplier
        self.db.execute("SELECT pg_advisory_xact_lock(hashtext(tenant()),hashtext(%s))", (supplier,))
        category = current.revision.category
        old = self.template(supplier, category)
        headers = row["payload"]["headers"]
        mapping = job.command.layout.mapping
        if not old or old["headers"] != headers or old["mapping"] != mapping:
            if old and row["payload"].get("template_version") != old["version"]:
                raise Failure(
                    "Шаблон поставщика изменился во время импорта. Откройте «Колонки» и проверьте схему",
                    409,
                    template_changed=True,
                )
            version = old["version"] + 1 if old else 1
            self.db.execute(
                "INSERT INTO templates(supplier,version,headers,mapping,category) VALUES(%s,%s,%s,%s,%s)",
                (supplier, version, Jsonb(headers), Jsonb(mapping), category),
            )
        else:
            version = old["version"]
        return version

    def complete_import(self, job: Job, current: Snapshot) -> None:
        row = self.one(
            "SELECT * FROM jobs WHERE id=%s AND state='running' AND attempt=%s FOR UPDATE",
            (job.id, job.attempt),
        )
        supplier = job.command.terms.supplier
        if current.batches.get(supplier) != row["payload"]["previous"]:
            raise Failure("Другой прайс поставщика уже заменил исходный", 409)
        self.account_usage(job.id, job.actor, row["processed"], row["errors"])
        version = 0 if current.revision.pilot_date else self.register_template(job, current, row)
        new = replace(current.revision, number=current.revision.number + 1)
        self.record(
            new,
            job.actor,
            current.catalog,
            {**current.batches, supplier: job.id},
            {"supplier": supplier, "batch": job.id, "template": version},
            Phase.REVIEW,
        )
        self.db.execute(
            "UPDATE jobs SET state='done',updated=now(),result=%s WHERE id=%s",
            (Jsonb({"revision": new.number, "template": version, "supplier": supplier}), job.id),
        )

    def job_report(self, key: str, offset: int = 0) -> dict:
        report = self.one(
            "SELECT id,kind,request_id,revision,state,processed,errors,attempt,result,created,updated FROM jobs WHERE id=%s",
            (key,),
        )
        report["issues"] = self.db.execute(
            "SELECT ordinal,detail FROM errors WHERE batch=%s ORDER BY ordinal LIMIT 100 OFFSET %s",
            (key, offset),
        ).fetchall()
        return report
