import argparse
import json
import os
import secrets
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, dependencies
from procurement.domain.imports import ImportCommand, Layout, Terms
from procurement.domain.types import (
    Actor,
    Money,
    Organization,
    Policy,
    Revision,
    Role,
    Verdict,
    Warehouse,
)
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.ports import Calculation
from procurement.service.reviews import Review


def examples(services, actor, request_id: str, title: str = "Крепёж для сборочного цеха") -> None:
    deadline = services.today() + timedelta(days=14)

    def upload(name):
        file = services.imports.upload(actor, name, Path("examples", name).read_bytes())
        page = file["preview"][0]
        return file, Layout(page["sheet"], page["header"], page["mapping"])

    file, layout = upload("demand.csv")
    lines = services.imports.demand(actor, file["id"], layout)
    services.requests.create(
        actor,
        Revision(
            request_id, 1, "north", deadline, actor.user, lines, ("А", "Б", "В"), Money(Decimal(12000))
        ),
        title,
    )
    worker = ImportWorker(services.imports, SizeIndex)
    for n, (name, supplier) in enumerate(zip("abc", "АБВ", strict=True), 1):
        file, layout = upload(name + ".csv")
        terms = Terms(
            supplier,
            deadline,
            deadline - timedelta(days=5 - n),
            Money(Decimal(1800 if n == 1 else 0)),
            True,
            0,
        )
        job = services.imports.enqueue(
            actor, ImportCommand(request_id, n, file["id"], file["digest"], layout, terms)
        )
        worker.run(actor.org)
        if services.calculations.report(actor, job)["state"] != "done":
            raise RuntimeError("Импорт примера не завершился")
    version = 4
    for pair in services.reviews.match(actor, request_id, version, lines[0].code)["pairs"]:
        if pair.offer.supplier in {"А", "Б"} and pair.verdict != Verdict.EXACT:
            choice = Review(
                lines[0].code, pair.offer.id, Verdict.EXACT, "Проверена синтетическая спецификация"
            )
            version = services.reviews.review(actor, request_id, version, [choice])
    for key, policy in (
        ("current", Policy(objective="current")),
        ("exact", Policy(0)),
        ("few", Policy(objective="suppliers")),
        ("best", Policy()),
    ):
        job = services.calculations.enqueue(
            actor, Calculation(request_id, version, policy, request_id + "-" + key)
        )
        services.calculations.run(actor.org, services.today())
        if services.calculations.report(actor, job)["state"] != "done":
            raise RuntimeError("Расчёт примера не завершился")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", default="demo")
    parser.add_argument("--out", type=Path, default=Path(".local/demo.json"))
    start = parser.add_mutually_exclusive_group()
    start.add_argument("--empty", action="store_true")
    start.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    if os.getenv("APP_ENV") not in {"lab", "test"} or args.out.exists():
        raise SystemExit("Требуется учебная среда и новый путь для закрытого файла доступа")
    database, objects = dependencies()
    database.open()
    try:
        services = assemble(database, objects, RemoteRanker("", ""), os.environ["MFA_KEY"])
        accounts = {}
        owner = Actor(args.org, "admin", frozenset({Role.OWNER}), mfa=True)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x") as handle:
            os.fchmod(handle.fileno(), 0o600)
            for name, roles in [
                ("admin", owner.roles),
                ("buyer", {Role.BUYER, Role.EXPERT, Role.OPERATOR}),
                ("lead", {Role.MANAGER}),
                ("finance", {Role.ACCOUNTANT}),
                ("analyst", {Role.ANALYST}),
                ("support", {Role.SUPPORT}),
                ("bridge", {Role.CONNECTOR}),
            ]:
                actor = replace(
                    owner,
                    user=name,
                    roles=frozenset(roles),
                    limit=Decimal(500000 if name == "lead" else 0),
                )
                password = secrets.token_urlsafe(18)
                if name == "admin":
                    seed = services.access.provision(
                        Organization(args.org, "Северная мануфактура"),
                        Warehouse("north", "Северный склад", "Сборка"),
                        owner,
                        password,
                    )
                else:
                    seed = services.access.invite(owner, actor, password)
                accounts[name] = {"org": args.org, "login": name, "password": password, "seed": seed}
                handle.seek(0)
                json.dump(accounts, handle)
                handle.truncate()
                handle.flush()
        if not args.empty:
            with database.transaction(args.org) as store:
                actor = store.actor("buyer", True)
            if args.previous:
                examples(services, actor, "16", "Предыдущая закупка")
            examples(services, actor, "17")
        print("Учебная организация создана, учётные записи сохранены в закрытом файле")
    finally:
        database.close()


if __name__ == "__main__":
    main()
