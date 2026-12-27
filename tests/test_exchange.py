from dataclasses import replace
from io import BytesIO

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pydantic import TypeAdapter

from procurement.adapters.ranking import RemoteRanker
from procurement.adapters.spreadsheet import WorkbookExport
from procurement.app import assemble, build
from procurement.domain.types import Actor, Draft, Failure, Policy, Receipt, Role
from procurement.domain.verification import verify
from procurement.service.approval import ApproveScenario
from procurement.service.exchange import Exchange, deliver
from procurement.service.ports import ApprovalCommand, Calculation
from procurement.service.requests import RequestsService
from tests.test_cart_pipeline import calculated, prepared
from tests.test_domain import TODAY
from tests.wire import Wire


def accounts(db, org):
    with db.transaction(org) as store:
        for login, role in [("admin", Role.OWNER), ("bridge", Role.CONNECTOR)]:
            store.add_member(Actor(org, login, frozenset({role})), "disabled", "", "buyer")
        return store.actor("admin", True), store.actor("bridge")


def test_pr08_lost_receipt_via_http(db, tenant, imports):
    buyer, manager, version = calculated(db, tenant, imports)
    owner, bridge = accounts(db, buyer.org)
    services = assemble(db, imports.objects, RemoteRanker("", ""), Fernet.generate_key().decode())
    exchange = services.exchange
    token = exchange.token(owner, "bridge")
    assert exchange.authenticate(token) == bridge
    with pytest.raises(Failure, match="прав"):
        exchange.export(manager, "17", version, "S8", "attempt", TODAY)
    (original,) = exchange.export(buyer, "17", version, "S8", "attempt", TODAY)
    assert original["state"] == "pending"
    app = Wire(build(db, imports.objects, services))
    client = TestClient(app)
    path = "/v1/connector/drafts"
    reply = "/v1/connector/receipts"
    assert client.get(path).status_code == 401
    client.headers.update({"Authorization": "Bearer " + token, "X-Procurement": "1"})
    (payload,) = client.get(path).json()
    draft = TypeAdapter(Draft).validate_python(payload)
    assert payload["schema_version"] == 1 and payload["organization"] == buyer.org
    assert draft.key == original["id"] and draft.rows[0].packs == 5
    assert draft.rows[0].goods == 10000 and draft.supplier == "Б"

    class Interrupted:
        writes = 0
        records = {}

        def lookup(self, key):
            return self.records.get(key)

        def submit(self, draft):
            self.writes += 1
            self.records[draft.key] = Receipt(draft.key, "УТ-00001")
            raise TimeoutError

    gateway = Interrupted()
    with pytest.raises(TimeoutError):
        deliver(gateway, draft)
    assert exchange.export(buyer, "17", version, "S8", "attempt", TODAY) == [original]
    (again,) = client.get(path).json()
    assert again == payload
    receipt = deliver(gateway, draft, True)
    assert gateway.writes == len(gateway.records) == 1
    assert receipt.number == "УТ-00001" and not receipt.posted
    data = TypeAdapter(Receipt).dump_python(receipt, mode="json")
    for _ in range(2):
        assert client.post(reply, json=data).json() == {"state": "received", "number": "УТ-00001"}
    assert client.post(reply, json={**data, "number": "другой"}).status_code == 409
    assert not client.get(path).json()
    with db.transaction(buyer.org) as store:
        assert store.head("17")["phase"] == "sent"
        assert store.one("SELECT count(*) n FROM receipts")["n"] == 1
    order_path = "/v1/connector/orders/" + draft.key
    order = client.get(order_path).json()
    assert order["version"] == 0 and order["draft"]["supplier"] == "Б"
    assert order["number"] == "УТ-00001"
    row = draft.rows[0]
    fact = {
        "key": "F1",
        "draft": draft.key,
        "reference": "Д-17",
        "previous": 0,
        "rows": [
            {
                "code": row.code,
                "offer": row.offer,
                "units": row.units,
                "goods": str(row.goods),
                "delivery": str(row.delivery),
                "arrived": services.today().isoformat(),
            }
        ],
    }
    for _ in range(2):
        assert client.post("/v1/connector/acceptances", json=fact).json() == {"key": "F1", "version": 1}
    assert client.get(order_path).json()["version"] == 1
    updated = exchange.token(owner, "bridge")
    assert updated != token
    assert client.get(path).status_code == 401
    with db.transaction(buyer.org) as store:
        store.add_member(replace(bridge, user="replacement"), "disabled", "", "admin")
    assert exchange.authenticate(exchange.token(owner, "replacement")).user == "replacement"
    with pytest.raises(Failure, match="отозван"):
        exchange.authenticate(updated)
    client.close()


def split_purchase(db, tenant, imports):
    buyer, manager, version = prepared(db, tenant, imports)
    policy = Policy(0, True)
    with db.transaction(buyer.org) as store:
        snapshot = store.load_revision("17", version)
        pairs = tuple(p for p in store.for_snapshot(snapshot) if p.offer.supplier in {"А", "Б"})
        result = verify(
            snapshot.revision,
            pairs,
            [7 if p.offer.supplier == "А" else 2 for p in pairs],
            policy,
            {},
            "feasible",
        )
        store.save_scenario(buyer, Calculation("17", version, policy, "split"), result)
    RequestsService(db).submit(buyer, "17", version, "split", "Два поставщика", TODAY)
    ApproveScenario(db).execute(
        manager, ApprovalCommand("17", version, "split", "Разрешено", True), TODAY
    )
    return buyer, manager, version


def test_partial_only_failed_part_is_retried(db, tenant, imports):
    buyer, manager, version = split_purchase(db, tenant, imports)
    _, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    params = (buyer, "17", version, "split", "E1", TODAY)
    a, b = exchange.export(*params)
    exchange.confirm(bridge, Receipt(a["id"], "А1"))
    exchange.confirm(bridge, Receipt(b["id"], ""), "Не настроен склад")
    assert exchange.pending(bridge) == []
    with pytest.raises(Failure, match="уже есть"):
        exchange.export(buyer, "17", version, "split", "E2", TODAY)
    first, second = exchange.export(*params)
    assert first["number"] == "А1" and second["state"] == "pending"
    (retry,) = exchange.pending(bridge)
    assert retry["key"] == b["id"]
    exchange.confirm(bridge, Receipt(b["id"], "Б1", True))
    assert exchange.status(manager, "17")[1]["state"] == "posted"
    assert exchange.pending(bridge) == []
    with db.transaction(buyer.org) as store:
        assert store.head("17")["phase"] == "exporting"
        assert len(store.workspace("17", "buyer")["attachments"]) == 3


def test_file_orders_and_untrusted_cells(db, tenant, imports):
    buyer, manager, version = calculated(db, tenant, imports)
    _, bridge = accounts(db, buyer.org)
    exchange = Exchange(db, WorkbookExport())
    book = load_workbook(BytesIO(exchange.download(manager, "17", version, "S8", TODAY, "Б")))
    assert book.active["K3"].value == 10000 and book.active["H2"].value == 1250
    with pytest.raises(Failure, match="только"):
        exchange.download(manager, "17", version, "S9", TODAY)
    (packet,) = exchange.export(buyer, "17", version, "S8", "F1", TODAY, "file")
    assert not exchange.pending(bridge)
    doc = Receipt(packet["id"], "Внешний-101")
    with pytest.raises(Failure, match="не найден"):
        exchange.confirm(bridge, doc)
    exchange.confirm_file(buyer, doc)
    assert exchange.confirm_file(buyer, doc)["state"] == "received"
    with db.transaction(buyer.org) as store:
        row = store.scenario("17", version, "S8")[1].rows[0]
    malicious = replace(row, sku="=1+1")
    raw = WorkbookExport().generate("17", version, "S8", (malicious,))
    cell = load_workbook(BytesIO(raw)).active["F2"]
    assert cell.value == "=1+1" and cell.data_type == "s"


def test_submitter_cannot_approve_someone_elses_request(db, tenant, imports):
    buyer, manager, version = prepared(db, tenant, imports)
    from procurement.adapters.solver import IntegerCart
    from procurement.service.carts import CalculateCart

    with db.transaction(buyer.org) as store:
        dual = replace(manager, roles=frozenset({Role.BUYER, Role.MANAGER}))
        store.change_access(buyer, dual, True)
        dual = store.actor(dual.user, True)
    CalculateCart(db, IntegerCart()).execute(
        buyer, Calculation("17", version, Policy(), "price"), TODAY
    )
    RequestsService(db).submit(dual, "17", version, "price", "Закупка", TODAY)
    with pytest.raises(Failure, match="Инициатор"):
        ApproveScenario(db).execute(dual, ApprovalCommand("17", version, "price", "Сам", True), TODAY)
