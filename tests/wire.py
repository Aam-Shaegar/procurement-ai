import json
import os
from pathlib import Path

from procurement.app import create as application
from scripts.contracts import checked


class Wire:
    def __init__(self, app, audit: Path | None = None):
        self.app = app
        self.schema = app.openapi()
        self.surface = "ml" if "/ml/v1/score-pairs" in self.schema["paths"] else "http"
        self.audit = audit or (
            Path(os.environ["TEST_HTTP_AUDIT"]) if os.getenv("TEST_HTTP_AUDIT") else None
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith(("/v1/", "/ml/", "/live", "/ready")):
            return await self.app(scope, receive, send)
        code = 0
        data = bytearray()

        async def capture(message):
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
            if message["type"] == "http.response.body":
                data.extend(message.get("body", b""))
                if not message.get("more_body"):
                    self.inspect(scope, code, data)
            await send(message)

        await self.app(scope, receive, capture)

    def inspect(self, scope, code, data):
        if "route" not in scope:
            return
        path = scope["route"].path
        method = scope["method"].lower()
        name = f"{self.surface} {method.upper()} {path} {code}"
        try:
            responses = self.schema["paths"][path][method]["responses"]
            content = responses[str(code)].get("content", {})
            if "application/json" in content:
                checked(self.schema, content["application/json"]["schema"], json.loads(data), name)
            elif code == 204:
                if data:
                    raise ValueError(f"{name} · ожидалось пустое тело")
            elif not data.startswith(b"PK"):
                raise ValueError(f"{name} · ожидалась книга XLSX")
        except (ValueError, KeyError) as error:
            self.event(f"fail {name}")
            raise ValueError(f"Контракт {name} нарушен") from error
        self.event(f"checked {name}")

    def event(self, value):
        if self.audit:
            with self.audit.open("a") as out:
                print(value, file=out)


def create():
    return Wire(application(), Path(os.environ["E2E_AUDIT"]))
