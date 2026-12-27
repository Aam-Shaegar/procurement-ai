import json
from copy import deepcopy
from pathlib import Path

import pytest

from scripts.contracts import checked, compatible, coverage


def test_http_changes_and_response_shape():
    spec = json.loads(Path("docs/api/http.openapi.json").read_text())
    path = "/v1/scenarios"
    compatible(spec, spec)
    changed = deepcopy(spec)
    changed["paths"][path]["post"]["responses"].pop("202")
    with pytest.raises(ValueError, match="202"):
        compatible(spec, changed)
    changed = deepcopy(spec)
    changed["components"]["schemas"]["Ticket"]["properties"]["job"]["type"] = "integer"
    with pytest.raises(ValueError, match=r"Ticket\.job"):
        compatible(spec, changed)
    ticket = spec["paths"][path]["post"]["responses"]["202"]["content"]["application/json"]["schema"]
    checked(spec, ticket, {"job": "S8", "report": "/v1/jobs/S8"}, "ticket")
    with pytest.raises(ValueError, match="required"):
        checked(spec, ticket, {"job": "S8"}, "ticket")


def test_no_credit_for_error_only(tmp_path):
    path = tmp_path / "report"
    path.write_text("checked http GET /v1/me 401\n")
    with pytest.raises(ValueError, match="/v1/me"):
        coverage(path)
    path.write_text("fail http GET /v1/me 200\n")
    with pytest.raises(ValueError, match="Ошибка контракта"):
        coverage(path)
