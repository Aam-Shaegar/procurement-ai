import argparse
import getpass
import os
from decimal import Decimal

from procurement.adapters.auth import Passwords
from procurement.domain.types import Actor, Organization, Role, Warehouse
from procurement.repository.base import Database
from procurement.repository.cabinet import CabinetRepository
from procurement.runtime import database_url
from procurement.service.access import Access


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--warehouse", required=True)
    parser.add_argument("--division", required=True)
    args = parser.parse_args()
    database = Database(database_url(os.environ["DATABASE_URL"]), CabinetRepository)
    database.open()
    try:
        access = Access(database, Passwords(os.environ["MFA_KEY"]))
        owner = Actor(args.org, args.owner, frozenset({Role.OWNER}), Decimal(0))
        password = getpass.getpass("Пароль владельца от 14 знаков: ")
        seed = access.provision(
            Organization(args.org, args.name),
            Warehouse(args.warehouse, args.warehouse, args.division),
            owner,
            password,
        )
        print("Добавьте в приложение TOTP и закройте терминал:", seed)
    finally:
        database.close()


if __name__ == "__main__":
    main()
