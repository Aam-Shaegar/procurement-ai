from datetime import date
from decimal import Decimal

from procurement.domain.types import Failure
from procurement.repository.base import Base


class Accounts(Base):
    def period(self) -> date:
        return self.one("SELECT date_trunc('month',current_date)::date period")["period"]

    def plan(self, period: date) -> dict:
        return self.one(
            """SELECT coalesce(c.name,'Без договора') name,
        coalesce(c.monthly,0) monthly,CASE WHEN c.effective=%s THEN c.setup ELSE 0 END setup,
        c.allowance,o.quota,least(o.quota,c.allowance) capacity,
        coalesce((SELECT sum(lines) FROM usage_entries WHERE period=%s),0) used
        FROM organizations o LEFT JOIN LATERAL
        (SELECT * FROM contracts WHERE effective<=%s ORDER BY effective DESC LIMIT 1) c ON true""",
            (period, period, period),
        )

    def account_usage(self, job: str, login: str, processed: int, errors: int) -> None:
        self.db.execute("SELECT pg_advisory_xact_lock(hashtext(tenant()),hashtext('usage'))")
        period = self.period()
        plan = self.plan(period)
        quantity = processed - errors
        room = plan["capacity"] - plan["used"]
        if quantity > max(0, room):
            raise Failure(
                "Исчерпан месячный лимит. Измените лимит или повторите в новом периоде",
                409,
                available=max(0, room),
                required=quantity,
            )
        self.db.execute(
            "INSERT INTO usage_entries(job,period,lines) VALUES(%s,%s,%s)", (job, period, quantity)
        )
        self.event(login, "usage", job, {"lines": quantity, "period": period.isoformat()})
        if plan["used"] * 10 < plan["capacity"] * 9 <= (plan["used"] + quantity) * 10:
            self.event(login, "limit", job, {"lines": plan["used"] + quantity})

    def billing(self) -> dict:
        period = self.period()
        active = self.plan(period)
        return {
            **active,
            "period": period,
            "currency": "RUB",
            "amount": Decimal(active["monthly"]) + Decimal(active["setup"]),
            "entries": self.db.execute(
                "SELECT job,lines,recorded FROM usage_entries WHERE period=%s ORDER BY recorded DESC LIMIT 100",
                (period,),
            ).fetchall(),
            "months": self.db.execute(
                "SELECT period,sum(lines) lines FROM usage_entries GROUP BY period ORDER BY period DESC LIMIT 12"
            ).fetchall(),
        }
