from datetime import datetime

from procurement.domain.company import Preferences
from procurement.domain.types import Actor, Failure, Organization, Warehouse
from procurement.repository.base import body
from procurement.repository.calculations import CalculationRepository


class AccessRepository(CalculationRepository):
    def lock_login(self, login: str, *others: str) -> None:
        for user in sorted({login, *others}):
            self.db.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,212))",
                (self.org + "/" + user,),
            )

    def authorize(self, member: Actor, issuer: Actor | None, hashed: str) -> datetime:
        if member.org != self.org:
            raise Failure("Укажите свою организацию", 403)
        if issuer is None:
            self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,211))", (self.org,))
            if self.db.execute("SELECT org FROM organizations").fetchone():
                raise Failure("Организация уже существует", 409)
            self.db.execute("DELETE FROM enrollments WHERE issuer IS NULL AND recovery_epoch IS NULL")
        else:
            self.lock_login(member.user)
            if self.db.execute("SELECT 1 FROM members WHERE login=%s", (member.user,)).fetchone():
                raise Failure("Такой логин уже существует", 409)
            self.db.execute("DELETE FROM enrollments WHERE expires<=clock_timestamp()")
        row = self.db.execute(
            """INSERT INTO enrollments(login,digest,issuer,issuer_epoch,roles,max_amount,category,expires)
            VALUES(%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+make_interval(mins=>%s))
            ON CONFLICT DO NOTHING RETURNING expires""",
            (
                member.user,
                hashed,
                issuer.user if issuer else None,
                issuer.epoch if issuer else None,
                sorted(member.roles),
                member.limit,
                member.category,
                1440 if issuer else 30,
            ),
        ).fetchone()
        if not row:
            raise Failure("Для этого логина уже есть приглашение. Отзовите его перед заменой", 409)
        if issuer:
            self.event(
                issuer.user,
                "invited",
                member.user,
                {
                    "roles": sorted(member.roles),
                    "category": member.category,
                    "limit": str(member.limit),
                },
            )
        return row["expires"]

    def recover(self, login: str, issuer: Actor | None, ticket: str, hashed: str) -> datetime:
        self.lock_login(login)
        row = self.db.execute(
            """SELECT m.roles,m.category,m.max_amount FROM members m JOIN organizations o USING(org)
            WHERE m.login=%s AND m.enabled AND o.enabled FOR UPDATE OF m FOR SHARE OF o""",
            (login,),
        ).fetchone()
        if not row or "connector" in row["roles"] or (issuer is None and "owner" not in row["roles"]):
            raise Failure("Уточните логин и полномочия действующего участника", 403)
        state = self.one(
            "UPDATE members SET epoch=epoch+1,second_factor=NULL WHERE login=%s RETURNING epoch",
            (login,),
        )
        self.revoke(login)
        created = self.one(
            """INSERT INTO enrollments(login,digest,issuer,issuer_epoch,roles,max_amount,category,expires,recovery_epoch)
            VALUES(%s,%s,%s,%s,%s,%s,%s,clock_timestamp()+interval '30 minutes',%s) RETURNING expires""",
            (
                login,
                hashed,
                issuer.user if issuer else None,
                issuer.epoch if issuer else None,
                row["roles"],
                row["max_amount"],
                row["category"],
                state["epoch"],
            ),
        )
        self.event(
            issuer.user if issuer else "system/operator", "recovery_issued", login, {"ticket": ticket}
        )
        return created["expires"]

    def enrollment(self, hashed: str) -> dict:
        row = self.db.execute(
            """SELECT login,issuer,issuer_epoch,roles,max_amount,category,expires,recovery_epoch
         FROM enrollments WHERE digest=%s AND expires>clock_timestamp()""",
            (hashed,),
        ).fetchone()
        if not row:
            raise Failure("Проверьте приглашение или запросите новое", 403)
        if row["issuer"]:
            self.lock_login(row["issuer"], row["login"])
            issuer = self.actor(row["issuer"])
            if issuer.epoch != row["issuer_epoch"] or "owner" not in issuer.roles:
                raise Failure("Проверьте приглашение или запросите новое", 403)
        elif row["recovery_epoch"] is not None:
            self.lock_login(row["login"])
        else:
            self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,211))", (self.org,))
        if (
            row["recovery_epoch"] is not None
            and not self.db.execute(
                """SELECT 1 FROM members m JOIN organizations o USING(org) WHERE m.login=%s AND m.epoch=%s
            AND m.enabled AND o.enabled AND m.second_factor IS NULL FOR UPDATE OF m FOR SHARE OF o""",
                (row["login"], row["recovery_epoch"]),
            ).fetchone()
        ):
            raise Failure("Запросите новый код восстановления", 403)
        if not self.db.execute(
            "SELECT 1 FROM enrollments WHERE digest=%s AND expires>clock_timestamp() FOR UPDATE",
            (hashed,),
        ).fetchone():
            raise Failure("Проверьте приглашение или запросите новое", 403)
        return row

    def consume(self, hashed: str) -> None:
        if not self.db.execute(
            "DELETE FROM enrollments WHERE digest=%s AND expires>clock_timestamp()", (hashed,)
        ).rowcount:
            raise Failure("Приглашение истекло", 403)

    def withdraw(self, actor: Actor, login: str) -> None:
        result = self.db.execute(
            "DELETE FROM enrollments WHERE login=%s AND (issuer IS NOT NULL OR recovery_epoch IS NOT NULL)",
            (login,),
        )
        if not result.rowcount:
            raise Failure("Приглашение уже использовано или отозвано", 409)
        self.event(actor.user, "invitation_revoked", login, {})

    def allow(self, key: str, limit: int) -> bool:
        row = self.one(
            """INSERT INTO access_windows(subject,minute_slot,hits) VALUES(%s,floor(extract(epoch from now())/60),1)
        ON CONFLICT(org,subject) DO UPDATE SET minute_slot=excluded.minute_slot,hits=CASE WHEN access_windows.minute_slot=excluded.minute_slot THEN access_windows.hits+1 ELSE 1 END RETURNING hits""",
            (key,),
        )
        return row["hits"] <= limit

    def bootstrap(self, organization: Organization, warehouse: Warehouse) -> None:
        self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,211))", (self.org,))
        result = self.db.execute(
            "INSERT INTO organizations(name,separate,quota,preferences) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (
                organization.name,
                organization.separate,
                organization.quota,
                body(Preferences(onec=organization.onec)),
            ),
        )
        if not result.rowcount:
            raise Failure("Организация уже существует", 409)
        self.db.execute("DELETE FROM enrollments WHERE issuer IS NULL")
        self.add_warehouse(warehouse, "bootstrap")

    def add_warehouse(self, warehouse: Warehouse, by: str) -> None:
        saved = self.db.execute(
            """INSERT INTO warehouses(id,name,division,preferred)
            VALUES(%s,%s,%s,NOT EXISTS (SELECT 1 FROM warehouses WHERE active))
            ON CONFLICT DO NOTHING""",
            (warehouse.id, warehouse.name, warehouse.division),
        )
        if not saved.rowcount:
            raise Failure("Такой склад уже добавлен", 409)
        self.event(by, "warehouse", warehouse.id, {})

    def locations(self) -> dict:
        rows = self.db.execute(
            """SELECT id,name,division,active FROM warehouses
            ORDER BY preferred DESC,name,id"""
        ).fetchall()
        active: list[dict[str, str]] = []
        archived: list[dict[str, str]] = []
        for row in rows:
            target = active if row.pop("active") else archived
            target.append(row)
        return {
            "warehouses": active,
            "default_warehouse": active[0]["id"] if active else None,
            "archived_warehouses": archived,
        }

    def save_warehouse(
        self, actor: Actor, warehouse: Warehouse, active: bool, preferred: bool, create: bool
    ) -> None:
        current = self.locations()["default_warehouse"]
        if not active and warehouse.id == current:
            raise Failure("Сначала выберите другой основной склад", 409)
        selected = warehouse.id if preferred or current is None else current
        if create:
            self.add_warehouse(warehouse, actor.user)
        else:
            previous = self.one(
                "SELECT name,division FROM warehouses WHERE id=%s FOR UPDATE",
                (warehouse.id,),
            )
            self.db.execute(
                """UPDATE requests SET warehouse_name=%s,warehouse_division=%s
                WHERE warehouse=%s AND warehouse_name IS NULL""",
                (previous["name"], previous["division"], warehouse.id),
            )
            self.db.execute(
                """UPDATE warehouses SET name=%s,division=%s,active=%s WHERE id=%s""",
                (warehouse.name, warehouse.division, active, warehouse.id),
            )
        self.db.execute("UPDATE warehouses SET preferred=false WHERE preferred AND id<>%s", (selected,))
        self.db.execute("UPDATE warehouses SET preferred=true WHERE id=%s", (selected,))
        updated = self.one(
            "UPDATE organizations SET config_version=config_version+1 RETURNING config_version"
        )
        self.event(
            actor.user,
            "warehouse_updated",
            warehouse.id,
            {"version": updated["config_version"], "active": active, "default": selected},
        )

    def set_rules(self, separate: bool, quota: int, by: str) -> None:
        active = self.plan(self.period())
        if quota > active["quota"] and active["allowance"] is not None and quota > active["allowance"]:
            raise Failure("Указанный лимит выше договора", 409)
        self.db.execute(
            "UPDATE organizations SET separate=%s,quota=%s,config_version=config_version+1",
            (separate, quota),
        )
        self.event(by, "rules_updated", self.org, {"separate": separate, "quota": quota})

    def add_member(
        self, member: Actor, password_hash: str, encrypted: str, by: str, enabled: bool = True
    ) -> None:
        self.lock_login(member.user)
        self.db.execute("DELETE FROM enrollments WHERE login=%s", (member.user,))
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
        self.db.execute("DELETE FROM enrollments WHERE issuer=%s OR login=%s", (login, login))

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
            "invitations": self.db.execute(
                """SELECT login,roles,category,max_amount,issuer,expires,recovery_epoch IS NOT NULL AS recovery
                FROM enrollments WHERE (issuer IS NOT NULL OR recovery_epoch IS NOT NULL)
                AND expires>clock_timestamp() ORDER BY login"""
            ).fetchall(),
            "organization": self.one("SELECT name,separate,quota,config_version FROM organizations"),
            "preferences": self.preferences(),
            "assortment": self.assortment(),
            "members": self.db.execute(
                "SELECT login,roles,max_amount,category,enabled,second_factor IS NULL AS needs_factor FROM members ORDER BY login"
            ).fetchall(),
            **self.locations(),
        }
