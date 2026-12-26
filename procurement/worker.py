import logging
import os
import signal
from threading import Event

from psycopg import Error
from psycopg_pool import PoolTimeout

from procurement.adapters.ranking import RemoteRanker
from procurement.app import assemble, dependencies
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex


def run() -> None:
    stop = Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    organizations = os.environ["WORKER_ORGS"].split(",")
    database, objects = dependencies()
    services = assemble(database, objects, RemoteRanker("", ""), os.environ["MFA_KEY"])
    worker = ImportWorker(services.imports, SizeIndex)
    database.open()
    try:
        while not stop.is_set():
            active = False
            for org in organizations:
                try:
                    active |= worker.run(org)
                    active |= services.calculations.run(org, services.today())
                except (Error, PoolTimeout) as exc:
                    logging.error("База недоступна или транзакция отклонена, %s", type(exc).__name__)
                    stop.wait(3)
            if not active:
                stop.wait(0.5)
    finally:
        database.close()


if __name__ == "__main__":
    run()
