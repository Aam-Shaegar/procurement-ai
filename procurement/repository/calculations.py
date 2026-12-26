from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from procurement.domain.types import Actor, Failure, Scenario
from procurement.repository.base import body
from procurement.repository.reviews import ReviewRepository
from procurement.service.ports import Calculation


class CalculationRepository(ReviewRepository):
    def schedule(self, actor: Actor, command: Calculation) -> str:
        key = command.key
        payload = body(command)
        inserted = self.db.execute(
            "INSERT INTO jobs(id,kind,request_id,revision,source,actor,payload) VALUES(%s,'calculate',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (key, command.request_id, command.revision, key, actor.user, payload),
        )
        if not inserted.rowcount:
            row = self.one("SELECT payload FROM jobs WHERE id=%s", (key,))
            if row["payload"] != payload.obj:
                raise Failure("Ключ другого задания", 409)
        else:
            self.event(actor.user, "calculation_queued", command.request_id, {"job": key})
        return key

    def take_calculation(self) -> tuple[str, int, Calculation] | None:
        row = self.claim("calculate")
        if not row:
            return None
        return row["actor"], row["attempt"], TypeAdapter(Calculation).validate_python(row["payload"])

    def save_scenario(self, actor: Actor, command: Calculation, result: Scenario) -> None:
        task = self.db.execute(
            "SELECT state,payload FROM jobs WHERE id=%s FOR UPDATE", (command.key,)
        ).fetchone()
        if task and (task["state"] not in {"running", "done"} or task["payload"] != body(command).obj):
            raise Failure("Задание изменено или отменено", 409)
        super().save_scenario(actor, command, result)
        if task:
            self.db.execute(
                "UPDATE jobs SET state='done',updated=now(),result=%s WHERE id=%s",
                (Jsonb({"scenario": command.key, "status": result.status}), command.key),
            )

    def change_job(self, actor: Actor, key: str, action: str) -> None:
        states = ["queued", "running"] if action == "cancel" else ["failed", "cancelled"]
        target = "cancelled" if action == "cancel" else "queued"
        if action not in {"cancel", "retry"}:
            raise Failure("Неизвестная операция")
        changed = self.db.execute(
            "UPDATE jobs SET state=%s,updated=now(),result='{}' WHERE id=%s AND actor=%s AND state=ANY(%s)",
            (target, key, actor.user, states),
        )
        if not changed.rowcount:
            raise Failure("Задание недоступно или уже завершено", 409)
        self.event(actor.user, "job_" + action, key, {})
