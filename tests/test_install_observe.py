import json
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from secrets import token_urlsafe
from unittest.mock import Mock

import psycopg
import pytest
from psycopg.rows import dict_row

from procurement.repository.operations import OperationsRepository
from scripts.install import timestamp
from scripts.install_observe import probe, sample
from scripts.provision import grant_metrics, login_role
from tests.test_install import instance


def test_restricted_monitor_can_read_health_but_no_offer_members_or_writes(db, tenant):
    org = tenant[0].org
    with psycopg.connect(os.environ["TEST_ADMIN_DSN"]) as conn, conn.transaction(force_rollback=True):
        assert conn.info.dbname.endswith("_test")
        assert not conn.execute("SELECT FROM pg_roles WHERE rolname='procurement_monitor'").fetchall()
        secret = token_urlsafe(32)
        login_role(conn, "procurement_monitor", secret, False)
        login_role(conn, "procurement_monitor", secret, True)
        grant_metrics(conn)
        conn.execute("SET LOCAL ROLE procurement_monitor")
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        conn.row_factory = dict_row
        assert conn.execute("SELECT enabled FROM organizations").fetchone()["enabled"]
        assert OperationsRepository(conn, org).health()["queued"] == 0
        for sql in [
            "SELECT * FROM offers",
            "SELECT name FROM organizations",
            "SELECT * FROM members",
            "SELECT * FROM files",
            "UPDATE organizations SET enabled=false WHERE false",
            "DELETE FROM jobs WHERE false",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute(sql)


def setup_probe(path):
    app = instance(path)
    app.state.update(host="cabinet.example", port=443, org="secret-org")
    app.service_issues = Mock(return_value=([], []))
    app.probe_site = Mock(return_value=(200, True, 18))
    app.task = Mock(return_value=json.dumps({"company": "pending", "files_certificate_days": 29}))
    return app


def test_local_metric_alerts_are_data_minimized(tmp_path):
    app = setup_probe(tmp_path)
    ref = datetime.now(UTC) - timedelta(minutes=16)
    data = sample(app, durable=ref)
    assert data["alerts"] == ["recovery_stop", "site_certificate", "files_certificate"]
    assert data["recovery"] == "stop" and data["ready"]
    assert "secret-org" not in json.dumps(data) and "cabinet.example" not in json.dumps(data)
    app.task.side_effect = ValueError("private diagnostic")
    app.probe_site.side_effect = OSError("private diagnostic")
    failed = sample(app)
    assert not failed["ready"] and "private" not in json.dumps(failed)
    assert failed["alerts"] == ["unavailable", "metrics_unavailable"]
    app.probe_site.side_effect = None
    app.service_issues.return_value = (["worker"], ["api"])
    assert "services" in sample(app)["alerts"]


def test_local_monitor_refuses_bad_age_price_and_writing_to_credentials(tmp_path):
    app = setup_probe(tmp_path)
    assert timestamp("2026-03-30T12:00:00Z").tzinfo == UTC
    for invalid in [Decimal("NaN"), Decimal("-1")]:
        with pytest.raises(ValueError, match="ставку"):
            sample(app, invalid)
    with pytest.raises(ValueError, match="часовым поясом"):
        sample(app, durable=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="настроек"):
        probe(app, tmp_path / "keyring.json", None, None)
    assert not (tmp_path / "keyring.json").exists()
