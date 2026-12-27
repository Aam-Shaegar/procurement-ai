from pydantic import TypeAdapter

from procurement.domain.catalog import Assortment
from procurement.domain.company import Preferences
from procurement.domain.types import Actor, Failure
from procurement.repository.base import Base, body

PREFERENCES = TypeAdapter(Preferences)
ASSORTMENT = TypeAdapter(Assortment)


class CompanyRepository(Base):
    def assortment(self) -> Assortment:
        return ASSORTMENT.validate_python(
            self.one("SELECT assortment FROM organizations")["assortment"]
        )

    def save_assortment(self, actor: Actor, assortment: Assortment) -> None:
        row = self.one(
            """UPDATE organizations SET assortment=%s,config_version=config_version+1
            RETURNING config_version""",
            (body(assortment),),
        )
        self.event(
            actor.user,
            "assortment_updated",
            actor.org,
            {
                "version": row["config_version"],
                "default": assortment.default,
                "active": list(assortment.active),
            },
        )

    def preferences(self) -> Preferences:
        row = self.one("SELECT preferences FROM organizations")
        return PREFERENCES.validate_python(row["preferences"])

    def lock_company(self, actor: Actor, version: int | None) -> None:
        row = self.one("SELECT config_version FROM organizations FOR UPDATE")
        self.check_actor(actor)
        if version is not None and version != row["config_version"]:
            raise Failure(
                "Настройки уже изменились. Обновите данные и сверьте изменения",
                409,
                current=row["config_version"],
            )

    def save_preferences(self, actor: Actor, name: str, preferences: Preferences) -> None:
        previous = self.preferences()
        if previous.onec and not preferences.onec:
            if self.db.execute(
                """SELECT 1 FROM exports e JOIN requests q ON (e.org,e.request_id)=(q.org,q.id)
                WHERE e.channel='onec' AND q.phase='exporting' LIMIT 1"""
            ).fetchone():
                raise Failure("Сначала сверьте незавершённые заказы 1С и получите квитанции", 409)
            self.db.execute("DELETE FROM connectors")
        self.db.execute(
            """UPDATE requests q SET company_name=o.name FROM organizations o
            WHERE q.org=o.org AND q.company_name IS NULL AND o.name<>%s""",
            (name,),
        )
        row = self.one(
            """UPDATE organizations SET name=%s,preferences=%s,config_version=config_version+1
            RETURNING config_version""",
            (name, body(preferences)),
        )
        self.event(
            actor.user,
            "company_updated",
            actor.org,
            {
                "version": row["config_version"],
                "onec": preferences.onec,
                "restricted": preferences.restricted,
                "suppliers": len(preferences.suppliers),
            },
        )

    def require_onec(self) -> None:
        if not self.preferences().onec:
            raise Failure("В настройках компании отключён обмен с 1С", 403)
