import logging
import os
import signal
from datetime import datetime
from pathlib import Path
from threading import Event
from time import monotonic
from zoneinfo import ZoneInfo

from psycopg import Error
from psycopg_pool import PoolTimeout

from procurement.adapters.files import SheetReader
from procurement.adapters.solver import IntegerCart
from procurement.app import dependencies
from procurement.service.calculations import Calculations
from procurement.service.carts import CalculateCart
from procurement.service.imports import Imports, ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.operations import Operations


def run() -> None:
    stop = Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    organizations = os.environ["WORKER_ORGS"].split(",")
    database, objects = dependencies()
    zone = ZoneInfo(os.getenv("APP_ZONE", "Europe/Moscow"))
    notices = Operations(database)
    worker = ImportWorker(Imports(database, objects, SheetReader()), SizeIndex)
    calculations = Calculations(database, CalculateCart(database, IntegerCart()))
    database.open()
    heartbeat = 0.0
    try:
        while not stop.is_set():
            if os.environ.get("WORKER_HEALTH") == "1" and monotonic() >= heartbeat:
                Path("/tmp/worker-alive").touch()
                heartbeat = monotonic() + 10
            active = False
            for org in organizations:
                try:
                    active |= worker.run(org)
                    active |= calculations.run(org, datetime.now(zone).date())
                    active |= notices.publish(org)
                except (Error, PoolTimeout) as exc:
                    logging.error("База недоступна или транзакция отклонена, %s", type(exc).__name__)
                    stop.wait(3)
            if not active:
                stop.wait(0.5)
    finally:
        database.close()


if __name__ == "__main__":
    run()
