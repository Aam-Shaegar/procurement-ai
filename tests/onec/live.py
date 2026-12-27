import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from fastapi import Response

from procurement.app import assemble, build
from procurement.ml.corpus import synthetic
from procurement.ml.train import train
from tests.onec.metadata import create
from tests.serve import local_api
from tests.test_domain import TODAY
from tests.test_exchange import accounts, split_purchase
from tests.test_journey import journey
from tests.test_model_flow import version as inference


def platform(root):
    exe = Path(os.environ["ONEC"])
    base = root / "base"
    source = root / "source"
    source.mkdir()

    def run(*cmd):
        log = root / "status.log"
        log.unlink(missing_ok=True)
        p = subprocess.run(
            [exe, *cmd, "/DisableStartupMessages", "/DisableStartupDialogs", "/Out", log],
            timeout=45,
            capture_output=True,
        )
        assert not p.returncode, log.read_text("utf-8-sig") if log.exists() else p.returncode

    def designer(*params):
        run("DESIGNER", "/F", base, *params)

    run("CREATEINFOBASE", f'File="{base}";')
    designer("/DumpConfigToFiles", source)
    designer("/LoadConfigFromFiles", create(root), "/UpdateDBCfg")
    if os.getenv("CFE"):
        designer("/LoadCfg", Path(os.environ["CFE"]).resolve(), "-Extension", "ProcurementAI")
    else:
        designer("/LoadConfigFromFiles", Path("extension").resolve(), "-Extension", "ProcurementAI")
    designer("/UpdateDBCfg", "-Extension", "ProcurementAI")
    designer("/CheckConfig", "-Server", "-ExtendedModulesCheck", "-ThinClient")

    def start(org, token, port, all_suppliers=True, receipt="", edit=""):
        settings = root / "input"
        output = root / "input.out"
        settings.write_text(
            f"{port}\n{token}\n{org}\n{'yes' if all_suppliers else 'no'}\n{receipt}\n{edit}\n"
        )
        output.unlink(missing_ok=True)
        run("ENTERPRISE", "/F", base, "/C", settings)
        assert output.is_file(), (root / "status.log").read_text("utf-8-sig")
        lines = output.read_text("utf-8-sig").splitlines()
        assert lines, "Пустой журнал 1С"
        return lines[0], {
            parts[2]: parts
            for line in lines
            if line.startswith("ORDER|")
            for parts in [line.split("|")]
        }

    return start


def test_platform_pr08(db, imports, tmp_path, monkeypatch):
    weights = tmp_path / "model"
    report = train(synthetic(), weights)
    with inference(weights, monkeypatch) as ranker:
        services = assemble(db, imports.objects, ranker, Fernet.generate_key().decode())
        buyer, token, version = journey(db, imports, services)
        with db.transaction(buyer.org) as store:
            saved = store.one("SELECT details FROM events WHERE subject='17' AND kind='prediction'")[
                "details"
            ]
            assert saved["model"] == report["model"] and len(saved["scores"]) == 4
    exchange = services.exchange
    app = build(db, imports.objects, services)
    intercepted = []

    @app.middleware("http")
    async def lose_first_receipt(request, call_next):
        if request.url.path == "/v1/connector/receipts" and not intercepted:
            intercepted.append(await request.json())
            return Response(status_code=503)
        return await call_next(request)

    params = (buyer, "17", version, "S8", "pr08", TODAY)
    (original,) = exchange.export(*params)
    with TemporaryDirectory(prefix="procurement-1c-") as work:
        root = Path(work)
        launch = platform(root)
        with local_api(root, app) as port:
            message, rows = launch(buyer.org, token, port)
            assert "503" in message, message
            assert len(intercepted) == len(rows) == 1, (intercepted, rows)
            first = rows[original["id"]]
            assert first[3:] == ["0", "10000", "Б"]
            assert first[1] == intercepted[0]["number"]
            assert exchange.export(*params) == [original]
            second, after = launch(buyer.org, token, port)
            assert second == "OK" and rows == after, (second, after)
            (item,) = exchange.status(buyer, "17")
            assert item["state"] == "received" and item["number"] == first[1]
            for edit in ("price", "contract", "tax", "after"):
                failure, modified = launch(buyer.org, token, port, receipt=original["id"], edit=edit)
                assert "измен" in failure.lower() and modified == rows, (edit, failure)
                assert not services.settlement.view(buyer, "17")["history"]
                print("Остановлена приёмка после изменения", edit)
            accepted, unchanged = launch(buyer.org, token, port, receipt=original["id"], edit="restore")
            assert accepted == "OK" and unchanged == rows, accepted
            comparison = services.settlement.view(buyer, "17")
            assert comparison["totals"]["savings"] == 800 and len(comparison["history"]) == 1
            print("S8 · 503 →", second, first[1], first[3:], "F1 × 2 →", comparison["totals"])
            from tests.conftest import setup_tenant

            accountant, _, v = split_purchase(db, setup_tenant(db), imports)
            other, _ = accounts(db, accountant.org)
            rotated = exchange.token(other, "bridge")
            part = (accountant, "17", v, "split", "pr08", TODAY)
            a, b = exchange.export(*part)
            third, partial = launch(accountant.org, rotated, port, False)
            assert third == "OK" and set(partial) == {original["id"], b["id"]}, (third, partial)
            rejected, done = exchange.status(accountant, "17")
            assert rejected["state"] == "failed" and done["state"] == "received"
            exchange.export(*part)
            last, documents = launch(accountant.org, rotated, port)
            assert last == "OK" and len(documents) == 3, (last, documents)
            assert documents[b["id"]] == partial[b["id"]]
            assert documents[a["id"]][3:] == ["0", "7050", "А"]
            assert documents[b["id"]][3:] == ["0", "4000", "Б"]
            assert all(d["state"] == "received" for d in exchange.status(accountant, "17"))
            print("Составной заказ", last, [doc[1:] for doc in documents.values()])
            if os.getenv("DRILL_RECOVERY") == "1":
                from tests.recovery_live import drill

                external = {buyer.org: [], accountant.org: []}
                for key, document in documents.items():
                    org = buyer.org if key == original["id"] else accountant.org
                    external[org].append(
                        {"key": key, "number": document[1], "posted": document[3] == "1"}
                    )
                assert drill(root, imports, external)["comparison"] == 3
