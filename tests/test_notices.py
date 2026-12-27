from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from procurement.domain.types import Failure, Role
from procurement.service.operations import Operations
from tests.test_exchange import accounts


def test_outbox_dedup_rights_and_redaction(db, tenant):
    buyer, manager = tenant
    owner, bridge = accounts(db, buyer.org)
    service = Operations(db)
    with db.transaction(buyer.org) as store:
        for i in range(250):
            store.event(buyer.user, "pending", str(i), {"private": "not for notifications"})
        store.event(buyer.user, "prediction", "17", {"model": "unavailable"})
        support = replace(buyer, user="support", roles=frozenset({Role.SUPPORT}))
        store.add_member(support, "disabled", "", buyer.user)
    with ThreadPoolExecutor(3) as pool:
        assert any(pool.map(service.publish, [buyer.org] * 3))
    assert not service.publish(buyer.org)
    assert service.inbox(bridge) == {"items": [], "unread": 0}
    assert service.inbox(support) == {"items": [], "unread": 0}
    inbox = service.inbox(manager)
    assert inbox["unread"] == 251
    assert len(inbox["items"]) == 50
    assert "private" not in str(inbox)
    assert service.inbox(manager, inbox["items"][0]["id"])["unread"] == 0
    assert service.billing(owner)["used"] == 0
    with pytest.raises(Failure):
        service.billing(manager)
    metrics = service.health(support)
    assert metrics["backlog"] == 0 and metrics["model_failures"] == 1
    assert not {"prices", "errors_detail", "original", "warehouse"} & set(metrics)
    with pytest.raises(Failure):
        service.health(buyer)
    with db.transaction(buyer.org) as store:
        reduced = replace(manager, roles=frozenset({Role.ANALYST}))
        store.change_access(owner, reduced, True)
        reduced = store.actor(reduced.user, True)
    with pytest.raises(Failure, match="Права изменились"):
        service.inbox(manager)
    assert not service.inbox(reduced)["items"]
