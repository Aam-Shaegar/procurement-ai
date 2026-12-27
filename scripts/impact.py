import argparse
import json
import os
import re
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from procurement.runtime import database_url


def impact(dsn: str, org: str, model: str, output: Path) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", org) or not re.fullmatch(r"rank-[a-f0-9]{12}", model):
        raise ValueError("Укажите организацию и версию весов")
    totals = {"predictions": 0, "trial": 0, "reordered": 0}
    with psycopg.connect(database_url(dsn), row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SELECT set_config('app.org',%s,true)", (org,))
        with conn.cursor(name="model_impact") as records, output.open("x") as handle:
            os.fchmod(handle.fileno(), 0o600)
            records.execute(
                """SELECT e.id,e.subject AS request_id,e.details->>'code' AS code,e.details->>'revision' AS revision,
                e.details->'monitoring'->>'mode' AS mode,e.details->'monitoring'->>'ticket' AS ticket,
                e.details->'monitoring'->'shown' IS DISTINCT FROM e.details->'monitoring'->'before' AS reordered,
                e.recorded::text AS recorded,
                (SELECT count(*) FROM reviews r WHERE r.org=e.org AND r.request_id=e.subject
                  AND r.code=e.details->>'code' AND r.revision>(e.details->>'revision')::int AND r.created>=e.recorded) AS later_reviews,
                (SELECT count(*) FROM exports x WHERE x.org=e.org AND x.request_id=e.subject AND x.created>=e.recorded) AS later_exports
                FROM events e WHERE e.org=%s AND e.kind='prediction' AND e.details->>'model'=%s ORDER BY e.id""",
                (org, model),
            )
            for row in records:
                print(json.dumps({**row, "model": model}, ensure_ascii=False), file=handle)
                totals["predictions"] += 1
                totals["trial"] += int(row["mode"] == "trial")
                totals["reordered"] += int(row["reordered"])
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", required=True, type=Path)
    print(json.dumps(impact(os.environ["AUDIT_DSN"], **vars(parser.parse_args()))))
