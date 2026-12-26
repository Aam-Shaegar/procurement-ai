import json
from uuid import uuid4

import httpx
import pytest

from procurement.adapters.orders import PartnerGateway
from procurement.bridge import client, synchronize
from procurement.domain.types import Failure


def test_partner_lost_ack_and_conflict():
    key = str(uuid4())
    packet = {
        "key": key,
        "schema_version": 1,
        "organization": "org",
        "currency": "RUB",
        "scenario": "S8",
        "revision": 4,
        "supplier": "Б",
        "warehouse": "Центр",
        "reconcile_only": False,
        "rows": [
            {
                "code": "X",
                "offer": "X1",
                "supplier": "Б",
                "sku": "B-88",
                "units": 1250,
                "packs": 5,
                "arrival": "2027-01-01",
                "goods": "10000",
                "delivery": "0",
            }
        ],
    }
    receipt = {"key": key, "number": "FILE-001", "posted": False}
    writes = []
    confirmations = []

    def partner(req):
        assert req.url.path == "/drafts/" + key
        if req.method == "GET":
            if writes:
                return httpx.Response(200, json=receipt)
            return httpx.Response(404, json={"key": key, "status": "absent"})
        assert req.method == "PUT" and req.headers["If-None-Match"] == "*"
        assert req.headers["Idempotency-Key"] == key
        writes.append(json.loads(req.content))
        return httpx.Response(412)

    def application(req):
        if req.method == "GET":
            return httpx.Response(200, json=[packet])
        assert json.loads(req.content) == receipt
        confirmations.append(req.url.path)
        if len(confirmations) == 1:
            raise httpx.ReadTimeout("interrupted")
        return httpx.Response(200, json={"state": "received"})

    with (
        httpx.Client(
            base_url="https://partner.invalid", transport=httpx.MockTransport(partner)
        ) as remote,
        httpx.Client(base_url="https://api.invalid", transport=httpx.MockTransport(application)) as api,
    ):
        gateway = PartnerGateway(remote)
        with pytest.raises(Failure, match="организация"):
            synchronize(api, gateway, "different")
        packet["reconcile_only"] = True
        with pytest.raises(Failure, match="только сверка"):
            synchronize(api, gateway, "org")
        assert not writes
        packet["reconcile_only"] = False
        with pytest.raises(httpx.ReadTimeout):
            synchronize(api, gateway, "org")
        assert synchronize(api, gateway, "org") == 1
        assert len(writes) == 1 and writes[0]["key"] == key
        assert confirmations == ["/v1/connector/receipts"] * 2


def test_partner_requires_https_and_not_found_contract(monkeypatch):
    monkeypatch.setenv("PARTNER_URL", "http://partner.invalid")
    monkeypatch.setenv("PARTNER_TOKEN", uuid4().hex)
    with pytest.raises(ValueError):
        client("PARTNER")

    def missing(req):
        return httpx.Response(404, json={"detail": "not found"})

    with (
        httpx.Client(
            base_url="https://partner.invalid", transport=httpx.MockTransport(missing)
        ) as remote,
        pytest.raises(httpx.HTTPStatusError),
    ):
        PartnerGateway(remote).lookup(str(uuid4()))
