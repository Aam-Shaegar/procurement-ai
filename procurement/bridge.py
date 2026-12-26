import os
from contextlib import ExitStack

import httpx

from procurement.adapters.orders import DRAFT, RECEIPT, PartnerGateway
from procurement.domain.types import Failure
from procurement.service.access import split
from procurement.service.exchange import deliver


def synchronize(api: httpx.Client, partner: PartnerGateway, org: str) -> int:
    result = api.get("v1/connector/drafts")
    result.raise_for_status()
    confirmed = 0
    for raw in result.json():
        if (
            raw["schema_version"] != 1
            or raw["currency"] != "RUB"
            or raw["organization"] != org
            or type(raw["reconcile_only"]) is not bool
        ):
            raise Failure("Неожиданный формат или организация")
        draft = DRAFT.validate_python(raw)
        receipt = deliver(partner, draft, raw["reconcile_only"])
        reply = api.post("v1/connector/receipts", json=RECEIPT.dump_python(receipt, mode="json"))
        reply.raise_for_status()
        confirmed += 1
    return confirmed


def client(prefix: str) -> httpx.Client:
    url = httpx.URL(os.environ[prefix + "_URL"])
    credential = os.environ[prefix + "_TOKEN"]
    if (
        url.scheme != "https"
        or not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or not credential
    ):
        raise ValueError("Требуется адрес HTTPS и отдельный секрет обмена")
    return httpx.Client(
        base_url=url,
        headers={"Authorization": "Bearer " + credential, "X-Procurement": "1"},
        timeout=15,
        trust_env=False,
    )


def main():
    org, _ = split(os.environ["BRIDGE_TOKEN"])
    with ExitStack() as stack:
        api = stack.enter_context(client("BRIDGE"))
        partner = PartnerGateway(stack.enter_context(client("PARTNER")))
        print("Подтверждено заказов", synchronize(api, partner, org))


if __name__ == "__main__":
    main()
