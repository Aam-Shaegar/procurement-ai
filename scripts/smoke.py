import json
import os
import sys
import time
from decimal import Decimal
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4


def run():
    if not __debug__:
        raise RuntimeError("Проверка поставки требует включённых проверок Python")
    base = "http://127.0.0.1:" + str(int(os.getenv("CABINET_PORT", "18767")))
    agent = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def request(path, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-Procurement": "1", "Content-Type": "application/json"}
        with agent.open(Request(base + path, data, headers, method=method), timeout=10) as result:
            return json.load(result) if result.status != 204 else None

    with agent.open(base + "/", timeout=10) as html:
        assert b'id="root"' in html.read()
    with agent.open(base + "/mark.svg", timeout=10) as icon:
        assert icon.headers.get_content_type() == "image/svg+xml"
        assert icon.read() == (Path(__file__).resolve().parents[1] / "web/public/mark.svg").read_bytes()
    notices = request("/third-party.json")
    assert {item["name"] for item in notices} >= {
        "@fontsource-variable/inter",
        "lucide-react",
        "qrcode.react",
        "react-dom",
        "react",
        "scheduler",
    }
    assert len({item["name"] for item in notices}) == len(notices)
    assert any("Project Nayuki" in item.get("bundled", "") for item in notices)
    assert all(item["version"] and item["identifier"] and item["text"].strip() for item in notices)
    assert request("/ready") == {"status": "ok"}
    org, login, password, otp = sys.stdin.read().strip().split()
    if org != "demo" or login != "buyer":
        raise RuntimeError("Нужна учебная запись demo buyer")
    request("/v1/sessions", {"org": org, "login": login, "password": password, "otp": otp})
    try:
        work = request("/v1/requests/17")
        version = work["request"]["number"]
        assert version == 6 and work["request"]["phase"] == "ready"
        assert work["summary"]["covered"] == 1 and len(work["attachments"]) == 4
        matches = request("/v1/matches", {"request_id": "17", "revision": version, "code": "M8-40"})
        assert any(
            p["offer"]["sku"] == "C-58" and p["verdict"] == "reject" and "5.8" in p["reason"]
            for p in matches["pairs"]
        )
        assert matches["mode"] == "shadow"
        for tolerance, supplier, packs, price, extra in [
            (5, "Б", 5, 10000, 50),
            (0, "А", 12, 10800, 0),
        ]:
            job = request(
                "/v1/scenarios",
                {
                    "request_id": "17",
                    "revision": version,
                    "policy": {"tolerance": tolerance},
                    "key": uuid4().hex,
                },
            )
            for _ in range(90):
                state = request(job["report"])["state"]
                if state not in {"queued", "running"}:
                    break
                time.sleep(0.5)
            assert state == "done", state
            scenarios = request("/v1/requests/17")["scenarios"]
            result = next(s["body"] for s in scenarios if s["id"] == job["job"])
            (row,) = result["rows"]
            assert (
                row["supplier"],
                row["packs"],
                Decimal(result["total"]["amount"]),
                result["extra"],
            ) == (supplier, packs, price, extra)
            print(tolerance, supplier, packs, price, extra)
        print("Проверены UI, API, БД, S3, очередь и модель", matches["model"])
    finally:
        request("/v1/sessions", method="DELETE")


if __name__ == "__main__":
    run()
