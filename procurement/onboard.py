import argparse
import os

from procurement.domain.types import Failure
from procurement.repository.access import AccessRepository
from procurement.repository.base import Database
from procurement.runtime import database_url
from procurement.service.enrollment import authorize_company


def main():
    parser = argparse.ArgumentParser(description="Подключение владельца новой организации")
    parser.add_argument("--org", required=True)
    parser.add_argument("--login", required=True)
    args = parser.parse_args()
    database = Database(database_url(os.environ["DATABASE_URL"]), AccessRepository)
    database.open()
    try:
        with database.transaction(args.org) as store:
            code = authorize_company(store, args.org, args.login)
        print(code)
    except Failure as error:
        parser.error(str(error))
    finally:
        database.close()


if __name__ == "__main__":
    main()
