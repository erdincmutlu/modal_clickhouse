import os
import modal

app = modal.App("moment-machine")

# ---------------------------------------------------------------------------
# Image: Python + FastAPI + ClickHouse client + your local models.py
# ---------------------------------------------------------------------------
image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "fastapi[standard]",
        "uvicorn",
        "clickhouse-connect",
    )
    .add_local_python_source("models")   # ships models.py into the container
)

ch_secret = modal.Secret.from_name("clickhouse")


# ---------------------------------------------------------------------------
# Shared ClickHouse client factory (per-container, lazy)
# ---------------------------------------------------------------------------
_ch_client = None
_table_ready = False


def _get_ch_client():
    """Return a cached clickhouse-connect client. Host is sanitised so a
    secret like 'https://xxx.clickhouse.cloud:8443' still works."""
    global _ch_client
    if _ch_client is None:
        import clickhouse_connect

        host = os.environ["CH_HOST"].strip()
        host = host.replace("https://", "").replace("http://", "")
        host = host.split("/")[0].split(":")[0]

        _ch_client = clickhouse_connect.get_client(
            host=host,
            port=8443,
            username=os.environ["CH_USER"],
            password=os.environ["CH_PASSWORD"],
            secure=True,
        )
    return _ch_client


# ---------------------------------------------------------------------------
# Model function — three models + explanation for one match event
# ---------------------------------------------------------------------------
@app.function(image=image, secrets=[ch_secret])
def score_event(event: dict) -> dict:
    from models import fatigue_score, injury_risk, tactics_state, explain

    state = event.get("state", {})
    fatigue = fatigue_score(event, state)
    risk = injury_risk(event, fatigue, state)
    tactics = tactics_state(event, state)
    moment = explain(event, fatigue, risk, tactics)

    return {
        "match_id": event.get("match_id"),
        "minute": event.get("minute"),
        "player": event.get("player"),
        "team": event.get("team"),
        "fatigue": fatigue,
        "injury_risk": risk,
        "tactics": tactics,
        "moment": moment,
    }


# ---------------------------------------------------------------------------
# ClickHouse logging — best effort, never breaks the request
# ---------------------------------------------------------------------------
def _log_to_clickhouse(row: dict) -> None:
    global _table_ready
    try:
        ch = _get_ch_client()

        if not _table_ready:
            ch.command(
                """
                CREATE TABLE IF NOT EXISTS default.moment_log (
                    ts DateTime DEFAULT now(),
                    match_id String,
                    minute UInt8,
                    player String,
                    team String,
                    fatigue Float32,
                    injury_risk String,
                    zone String,
                    moment String
                ) ENGINE = MergeTree() ORDER BY ts
                """
            )
            _table_ready = True

        ch.insert(
            "moment_log",
            [[
                str(row.get("match_id") or ""),
                int(row.get("minute") or 0),
                str(row.get("player") or ""),
                str(row.get("team") or ""),
                float(row.get("fatigue") or 0),
                str(row.get("injury_risk") or ""),
                str((row.get("tactics") or {}).get("zone") or ""),
                str(row.get("moment") or ""),
            ]],
            column_names=[
                "match_id", "minute", "player", "team",
                "fatigue", "injury_risk", "zone", "moment",
            ],
        )
    except Exception as exc:
        print(f"[clickhouse] skipped: {exc}")


# ---------------------------------------------------------------------------
# Web API — FastAPI + CORS + POST /event, GET /latest, GET /state
# ---------------------------------------------------------------------------
@app.function(image=image, secrets=[ch_secret])
@modal.asgi_app()
def api():
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    web = FastAPI()
    web.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:8080",
            "http://127.0.0.1:8080",
            "null",               # for file:// page.html
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- health / info -----------------------------------------------------
    @web.get("/")
    def root():
        return {"service": "moment-machine", "status": "ok"}

    @web.get("/event")
    def event_info():
        return {
            "status": "ok",
            "hint": "POST an event JSON to this URL",
            "example": {
                "match_id": "FUL-2026-01",
                "minute": 65,
                "team": "Fulham",
                "player": "Wilson",
                "type": "sprint",
                "location": [72, 34],
                "state": {
                    "actions_last_10": 14,
                    "pressures_last_10": 6,
                    "age": 28,
                    "minutes_last_7_days": 180,
                },
            },
        }

    # ---- ingest ------------------------------------------------------------
    @web.post("/event")
    def ingest(event: dict):
        result = score_event.remote(event)
        _log_to_clickhouse(result)
        return result

    # ---- feed: last N moments, newest first --------------------------------
    @web.get("/latest")
    def latest(limit: int = 20):
        try:
            rows = _get_ch_client().query(
                f"""
                SELECT minute, player, team, fatigue, injury_risk, zone, moment, ts
                FROM default.moment_log
                ORDER BY ts DESC
                LIMIT {int(limit)}
                """
            ).result_rows
            return {"rows": [
                {
                    "minute": r[0], "player": r[1], "team": r[2],
                    "fatigue": r[3], "injury_risk": r[4],
                    "zone": r[5], "moment": r[6], "ts": str(r[7]),
                }
                for r in rows
            ]}
        except Exception as e:
            return {"rows": [], "error": str(e)}

    # ---- state: latest row per player --------------------------------------
    @web.get("/state")
    def state():
        try:
            rows = _get_ch_client().query(
                """
                SELECT player, team,
                       argMax(fatigue, ts)     AS fatigue,
                       argMax(injury_risk, ts) AS injury_risk,
                       argMax(zone, ts)        AS zone,
                       argMax(minute, ts)      AS minute,
                       argMax(moment, ts)      AS moment
                FROM default.moment_log
                GROUP BY player, team
                ORDER BY fatigue DESC
                LIMIT 20
                """
            ).result_rows
            return {"players": [
                {
                    "player": r[0], "team": r[1], "fatigue": r[2],
                    "injury_risk": r[3], "zone": r[4],
                    "minute": r[5], "moment": r[6],
                }
                for r in rows
            ]}
        except Exception as e:
            return {"players": [], "error": str(e)}

    return web