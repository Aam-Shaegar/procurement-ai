from procurement.domain.types import Actor, Failure, Organization, Warehouse
from procurement.repository.calculations import CalculationRepository


class AccessRepository(CalculationRepository):
    def allow(self, key: str, limit: int) -> bool:
        row = self.one(
            """INSERT INTO access_windows(subject,minute_slot,hits) VALUES(%s,floor(extract(epoch from now())/60),1)
        ON CONFLICT(org,subject) DO UPDATE SET minute_slot=excluded.minute_slot,hits=CASE WHEN access_windows.minute_slot=excluded.minute_slot THEN access_windows.hits+1 ELSE 1 END RETURNING hits""",
            (key,),
        )
        return row["hits"] <= limit

    def bootstrap(self, organization: Organization, warehouse: Warehouse) -> None:
        result = self.db.execute(
            "INSERT INTO organizations(name,separate,quota) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (organization.name, organization.separate, organization.quota),
        )
        if not result.rowcount:
            raise Failure("Организация уже существует", 409)
        self.add_warehouse(warehouse, "bootstrap")

    def add_warehouse(self, warehouse: Warehouse, by: str) -> None:
        saved = self.db.execute(
            "INSERT INTO warehouses(id,name,division) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (warehouse.id, warehouse.name, warehouse.division),
        )
        if not saved.rowcount:
            raise Failure("Такой склад уже добавлен", 409)
        self.event(by, "warehouse", warehouse.id, {})

    def set_rules(self, separate: bool, quota: int, by: str) -> None:
        active = self.plan(self.period())
        if quota > active["quota"] and active["allowance"] is not None and quota > active["allowance"]:
            raise Failure("Указанный лимит выше договора", 409)
        self.db.execute("UPDATE organizations SET separate=%s,quota=%s", (separate, quota))
        self.event(by, "rules_updated", self.org, {"separate": separate, "quota": quota})

    def add_member(
        self, member: Actor, password_hash: str, encrypted: str, by: str, enabled: bool = True
    ) -> None:
        result = self.db.execute(
            "INSERT INTO members(login,roles,max_amount,category,password_hash,second_factor,enabled) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (
                member.user,
                list(member.roles),
                member.limit,
                member.category,
                password_hash,
                encrypted,
                enabled,
            ),
        )
        if not result.rowcount:
            raise Failure("Участник уже существует", 409)
        self.event(
            by, "member_created", member.user, {"roles": sorted(member.roles), "enabled": enabled}
        )

    def rotate_credentials(self, login: str, password_hash: str, encrypted: str, by: str) -> None:
        self.one(
            "UPDATE members SET password_hash=%s,second_factor=%s,epoch=epoch+1,last_counter=-1 WHERE login=%s RETURNING login",
            (password_hash, encrypted, login),
        )
        self.revoke(login)
        self.event(by, "credentials_rotated", login, {})

    def revoke(self, login: str) -> None:
        self.db.execute("DELETE FROM sessions WHERE login=%s", (login,))
        self.db.execute("DELETE FROM connectors WHERE login=%s", (login,))

    def credentials(self, login: str) -> dict | None:
        return self.db.execute(
            "SELECT password_hash,second_factor,last_counter,epoch FROM members JOIN organizations USING(org) WHERE login=%s AND members.enabled AND organizations.enabled",
            (login,),
        ).fetchone()

    def start_session(self, login: str, digest: str, counter: int, epoch: int) -> None:
        result = self.db.execute(
            "UPDATE members SET last_counter=%s WHERE login=%s AND enabled AND epoch=%s AND last_counter<%s",
            (counter, login, epoch, counter),
        )
        if not result.rowcount:
            raise Failure("Код уже использован или права изменены", 401)
        self.db.execute("DELETE FROM sessions WHERE expires<now()")
        self.db.execute(
            "INSERT INTO sessions(login,digest,epoch,expires,mfa) VALUES(%s,%s,%s,now()+interval '8 hours',true)",
            (login, digest, epoch),
        )
        self.event(login, "login", login, {})

    def resolve(self, digest: str) -> Actor:
        row = self.db.execute(
            """SELECT m.login,m.roles,m.max_amount,m.category,m.epoch,s.mfa
            FROM organizations o JOIN members m USING(org) JOIN sessions s USING(org,login,epoch)
            WHERE o.enabled AND m.enabled AND s.digest=%s AND s.expires>clock_timestamp()
            FOR SHARE""",
            (digest,),
        ).fetchone()
        if not row:
            raise Failure("Сессия истекла или отозвана", 401)
        return self.member_actor(row, row["mfa"])

    def logout(self, digest: str) -> None:
        row = self.db.execute(
            "DELETE FROM sessions WHERE digest=%s RETURNING login", (digest,)
        ).fetchone()
        if row:
            self.event(row["login"], "logout", row["login"], {})

    def change_access(self, by: Actor, member: Actor, enabled: bool) -> None:
        self.one(
            "UPDATE members SET roles=%s,max_amount=%s,category=%s,enabled=%s,epoch=epoch+1 WHERE login=%s RETURNING login",
            (list(member.roles), member.limit, member.category, enabled, member.user),
        )
        self.revoke(member.user)
        self.event(
            by.user,
            "rights",
            member.user,
            {"enabled": enabled, "roles": sorted(member.roles), "limit": str(member.limit)},
        )

    def settings(self) -> dict:
        return {
            "organization": self.one("SELECT name,separate,quota FROM organizations"),
            "members": self.db.execute(
                "SELECT login,roles,max_amount,category,enabled FROM members ORDER BY login"
            ).fetchall(),
            "warehouses": self.db.execute(
                "SELECT id,name,division FROM warehouses ORDER BY name"
            ).fetchall(),
        }
