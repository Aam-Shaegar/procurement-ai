from dataclasses import dataclass
from uuid import UUID

import httpx
from pydantic import TypeAdapter

from procurement.domain.types import Draft, Failure, Receipt

DRAFT = TypeAdapter(Draft)
RECEIPT = TypeAdapter(Receipt)


@dataclass(frozen=True)
class PartnerGateway:
    client: httpx.Client

    def lookup(self, key: str) -> Receipt | None:
        reply = self.client.get(f"drafts/{UUID(key)}")
        if reply.status_code == 404 and reply.json() == {"key": key, "status": "absent"}:
            return None
        reply.raise_for_status()
        return RECEIPT.validate_python(reply.json(), strict=False)

    def submit(self, draft: Draft) -> Receipt:
        reply = self.client.put(
            f"drafts/{UUID(draft.key)}",
            headers={"If-None-Match": "*", "Idempotency-Key": draft.key},
            json={"schema_version": 1, "currency": "RUB", **DRAFT.dump_python(draft, mode="json")},
        )
        if reply.status_code == 412:
            known = self.lookup(draft.key)
            if known is None:
                raise Failure("Заказ не подтверждён целевой системой", 409)
            return known
        reply.raise_for_status()
        return RECEIPT.validate_python(reply.json())
