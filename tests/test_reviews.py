from dataclasses import replace
from pathlib import Path

import pytest

from procurement.adapters.ranking import RemoteRanker, relevance
from procurement.domain.types import Failure, Role, Verdict
from procurement.service.imports import ImportWorker
from procurement.service.matching import SizeIndex
from procurement.service.reviews import Review, ReviewService
from tests.test_imports import file_command
from tests.test_sheets import TERMS


def test_decision_scope(db, tenant, imports):
    buyer, _ = tenant
    with db.transaction(buyer.org) as store:
        store.db.execute("UPDATE members SET roles=ARRAY['buyer','expert'] WHERE login='buyer'")
        expert = store.actor("buyer", True)
    assert Role.EXPERT in expert.roles
    worker = ImportWorker(imports, SizeIndex)
    service = ReviewService(db, RemoteRanker("", ""), relevance)
    for version, name in enumerate(["a", "c"], 1):
        command = file_command(
            imports,
            expert,
            Path(f"examples/{name}.csv").read_bytes(),
            version,
            f"{name}.csv",
            replace(TERMS, supplier="А" if name == "a" else "В"),
        )
        imports.enqueue(expert, command)
        assert worker.run(expert.org)
    result = service.match(expert, "17", 3, "M8")
    assert result["count"] == 3 and result["mode"] == "rules"
    for pair in result["pairs"]:
        choice = Review("M8", pair.offer.id, Verdict.EXACT, "Спецификация проверена")
        if pair.offer.supplier == "А":
            valid = choice
        else:
            with pytest.raises(Failure):
                service.review(expert, "17", 3, [choice])
    assert service.review(expert, "17", 3, [valid]) == 4
    with db.transaction(buyer.org) as store:
        assert len(store.identities("А")) == 1
    assert service.review(expert, "17", 4, [replace(valid, verdict=Verdict.UNDO)]) == 5
    with db.transaction(buyer.org) as store:
        assert not store.identities("А")
        assert all(p.verdict != Verdict.EXACT for p in store.for_snapshot(store.load_revision("17", 5)))
    assert len(service.match(expert, "17", 5, "M8")["evidence"]["history"]) == 2


def test_selected_offer_outside_ranking_window(db, tenant, imports):
    buyer, _ = tenant
    data = (
        "Артикул;Название;Фасовка;Цена;Остаток\n"
        + "".join(f"A-{n};Болт М8×40 8.8;100;{n + 100};30\n" for n in range(101))
    ).encode()
    command = file_command(imports, buyer, data, name="offers.csv")
    imports.enqueue(buyer, command)
    assert ImportWorker(imports, SizeIndex).run(buyer.org)
    service = ReviewService(db, RemoteRanker("", ""), relevance)
    original = service.match(buyer, "17", 2, "M8")
    assert original["count"] == 101 and len(original["pairs"]) == 100
    with db.transaction(buyer.org) as store:
        options = store.for_snapshot(store.load_revision("17", 2))
    (key,) = {p.offer.id for p in options} - {p.offer.id for p in original["pairs"]}
    chosen = service.match(buyer, "17", 2, "M8", offer=key)
    assert chosen["count"] == 101 and len(chosen["pairs"]) == 100
    assert {p.offer.id for p in chosen["pairs"]} == {r["id"] for r in chosen["evidence"]["rows"]}
    assert key in {p.offer.id for p in chosen["pairs"]}
    with pytest.raises(Failure, match="Нет такой пары") as error:
        service.match(buyer, "17", 2, "M8", offer="unknown")
    assert error.value.status == 404
