import modal

app = modal.App("moment-machine")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "fastapi[standard]",
        "uvicorn",
        "clickhouse-connect",
        "pandas",
    )
    .add_local_python_source("models")
)

ch_secret = modal.Secret.from_name("clickhouse")


@app.function(image=image, secrets=[ch_secret])
def score_event(event: dict) -> dict:
    """Run the three models + explanation for one match event."""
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


def _log_to_clickhouse(row: dict) -> None:
    """Best-effort insert; never breaks the request."""
    import os
    try:
        import clickhouse_connect

        client = clickhouse_connect.get_client(
            host=os.environ["CH_HOST"],
            port=8443,
            username=os.environ["CH_USER"],
            password=os.environ["CH_PASSWORD"],
            secure=True,
        )
        client.command(
            """
            CREATE TABLE IF NOT EXISTS moment_log (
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
        client.insert(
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
            "null",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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

    @web.post("/event")
    def ingest(event: dict):
        result = score_event.remote(event)
        _log_to_clickhouse(result)
        return result

    return web

def _ch():
    import os, clickhouse_connect
    return clickhouse_connect.get_client(
        host=os.environ["CH_HOST"].strip().replace("https://", "").replace("http://", "").split("/")[0].split(":")[0],
        port=8443,
        username=os.environ["CH_USER"],
        password=os.environ["CH_PASSWORD"],
        secure=True,
    )

@web.get("/latest")
def latest(limit: int = 20):
    """Last N moments, newest first — for the feed."""
    try:
        rows = _ch().query(
            f"""
            SELECT minute, player, team, fatigue, injury_risk, zone, moment, ts
            FROM default.moment_log
            ORDER BY ts DESC
            LIMIT {int(limit)}
            """
        ).result_rows
        return {"rows": [
            {"minute": r[0], "player": r[1], "team": r[2],
                "fatigue": r[3], "injury_risk": r[4],
                "zone": r[5], "moment": r[6], "ts": str(r[7])}
            for r in rows
        ]}
    except Exception as e:
        return {"rows": [], "error": str(e)}

@web.get("/state")
def state():
    """Latest known state per player — for the cards."""
    try:
        rows = _ch().query(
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
            {"player": r[0], "team": r[1], "fatigue": r[2],
                "injury_risk": r[3], "zone": r[4],
                "minute": r[5], "moment": r[6]}
            for r in rows
        ]}
    except Exception as e:
        return {"players": [], "error": str(e)}