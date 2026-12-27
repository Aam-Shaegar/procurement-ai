import argparse
import os

from procurement.domain.types import Failure
from procurement.repository.access import AccessRepository
from procurement.repository.base import Database
from procurement.runtime import database_url
from procurement.service.enrollment import authorize_company, recover_account


def main():
    parser = argparse.ArgumentParser(description="Подключение владельца новой организации")
    parser.add_argument("--org", required=True)
    parser.add_argument("--login", required=True)
    parser.add_argument("--recover-owner", metavar="TICKET")
    parser.add_argument("--identity-checked", action="store_true")
    args = parser.parse_args()
    if (args.recover_owner is not None) != args.identity_checked:
        parser.error("Восстановление требует номера обращения и подтверждения проверки личности")
    database = Database(database_url(os.environ["DATABASE_URL"]), AccessRepository)
    database.open()
    try:
        with database.transaction(args.org) as store:
            if args.identity_checked:
                code = recover_account(store, args.org, args.login, args.recover_owner)["code"]
            else:
                code = authorize_company(store, args.org, args.login)
        print(code)
    except Failure as error:
        parser.error(str(error))
    finally:
        database.close()


if __name__ == "__main__":
    main()
