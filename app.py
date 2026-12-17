import os
import modal

app = modal.App("moment-machine")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi[standard]", "uvicorn", "clickhouse-connect")
    .add_local_python_source("models")
)

ch_secret = modal.Secret.from_name("clickhouse")

_ch_client = None
_table_ready = False


def _get_ch_client():
    global _ch_client
    if _ch_client is None:
        import clickhouse_connect
        host = os.environ["CH_HOST"].strip()
        host = host.replace("https://", "").replace("http://", "")
        host = host.split("/")[0].split(":")[0]
        _ch_client = clickhouse_connect.get_client(
            host=host, port=8443,
            username=os.environ["CH_USER"],
            password=os.environ["CH_PASSWORD"],
            secure=True,
        )
    return _ch_client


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


def _log_to_clickhouse(row: dict) -> None:
    global _table_ready
    try:
        ch = _get_ch_client()
        if not _table_ready:
            ch.command("""
                CREATE TABLE IF NOT EXISTS default.moment_log (
                    ts DateTime DEFAULT now(),
                    match_id String, minute UInt8,
                    player String, team String,
                    fatigue Float32, injury_risk String,
                    zone String, moment String
                ) ENGINE = MergeTree() ORDER BY ts
            """)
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
            column_names=["match_id", "minute", "player", "team",
                          "fatigue", "injury_risk", "zone", "moment"],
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
        allow_origins=["http://localhost:8080", "http://127.0.0.1:8080", "null"],
        allow_credentials=False, allow_methods=["*"], allow_headers=["*"],
    )

    @web.get("/")
    def root():
        return {"service": "moment-machine", "status": "ok"}

    @web.get("/event")
    def event_info():
        return {"status": "ok", "hint": "POST an event JSON to this URL"}

    @web.post("/event")
    def ingest(event: dict):
        result = score_event.remote(event)
        _log_to_clickhouse(result)
        return result

    @web.get("/latest")
    def latest(limit: int = 20):
        try:
            rows = _get_ch_client().query(f"""
                SELECT minute, player, team, fatigue, injury_risk, zone, moment, ts
                FROM default.moment_log ORDER BY ts DESC LIMIT {int(limit)}
            """).result_rows
            return {"rows": [
                {"minute": r[0], "player": r[1], "team": r[2], "fatigue": r[3],
                 "injury_risk": r[4], "zone": r[5], "moment": r[6], "ts": str(r[7])}
                for r in rows
            ]}
        except Exception as e:
            return {"rows": [], "error": str(e)}

    @web.get("/state")
    def state():
        try:
            rows = _get_ch_client().query("""
                SELECT player, team,
                       maxMerge(max_fatigue)     AS peak_fatigue,
                       argMaxMerge(current_risk) AS injury_risk,
                       argMaxMerge(current_zone) AS zone,
                       argMaxMerge(current_min)  AS minute,
                       maxMerge(last_seen)       AS last_seen,
                       countMerge(event_count)   AS events
                FROM default.moment_state
                GROUP BY player, team
                ORDER BY peak_fatigue DESC LIMIT 20
            """).result_rows
            return {"source": "mv", "players": [
                {"player": r[0], "team": r[1], "fatigue": r[2],
                 "injury_risk": r[3], "zone": r[4], "minute": r[5],
                 "last_seen": str(r[6]), "events": int(r[7])}
                for r in rows
            ]}
        except Exception as e:
            return {"players": [], "error": str(e)}

    @web.get("/insight")
    def insight():
        try:
            rows = _get_ch_client().query("""
                WITH per_event AS (
                    SELECT player, team, minute, fatigue, injury_risk, zone, ts,
                        fatigue - lagInFrame(fatigue, 1, 0) OVER (
                            PARTITION BY player ORDER BY ts
                            ROWS BETWEEN 1 PRECEDING AND CURRENT ROW
                        ) AS jump,
                        quantile(0.95)(fatigue) OVER (PARTITION BY player) AS p95
                    FROM default.moment_log
                )
                SELECT player, team, minute,
                       round(fatigue, 1) AS fatigue,
                       round(jump, 1) AS jump,
                       round(p95, 1) AS p95,
                       round((fatigue - p95) / nullIf(p95, 0), 2) AS anomaly,
                       injury_risk, zone
                FROM per_event
                WHERE fatigue > p95 AND jump > 0
                ORDER BY anomaly DESC, jump DESC LIMIT 10
            """).result_rows
            return {"anomalies": [
                {"player": r[0], "team": r[1], "minute": r[2],
                 "fatigue": r[3], "jump": r[4], "p95": r[5],
                 "anomaly": r[6], "injury_risk": r[7], "zone": r[8]}
                for r in rows
            ]}
        except Exception as e:
            return {"anomalies": [], "error": str(e)}

    @web.get("/timeline")
    def timeline():
        try:
            rows = _get_ch_client().query("""
                SELECT toStartOfFiveMinute(ts) AS bucket,
                       count() AS events,
                       round(max(fatigue), 1) AS peak_fatigue,
                       countIf(injury_risk = 'high') AS high_risk_events,
                       uniqExact(player) AS players
                FROM default.moment_log
                WHERE ts > now() - INTERVAL 2 HOUR
                GROUP BY bucket ORDER BY bucket
                WITH FILL
                    FROM toStartOfFiveMinute(now() - INTERVAL 2 HOUR)
                    TO   toStartOfFiveMinute(now())
                    STEP INTERVAL 5 MINUTE
            """).result_rows
            return {"timeline": [
                {"bucket": str(r[0]), "events": int(r[1]),
                 "peak_fatigue": r[2], "high_risk_events": int(r[3]),
                 "players": int(r[4])}
                for r in rows
            ]}
        except Exception as e:
            return {"timeline": [], "error": str(e)}

    @web.get("/leaderboard")
    def leaderboard():
        try:
            rows = _get_ch_client().query("""
                SELECT player, team, count() AS events,
                       round(avg(fatigue), 1) AS avg_fatigue,
                       round(max(fatigue), 1) AS peak_fatigue,
                       round(quantile(0.9)(fatigue), 1) AS p90_fatigue,
                       countIf(injury_risk = 'high') AS high_risk_events,
                       topK(2)(zone) AS top_zones
                FROM default.moment_log
                GROUP BY player, team
                ORDER BY high_risk_events DESC, peak_fatigue DESC LIMIT 10
            """).result_rows
            return {"leaderboard": [
                {"player": r[0], "team": r[1], "events": int(r[2]),
                 "avg_fatigue": r[3], "peak_fatigue": r[4],
                 "p90_fatigue": r[5], "high_risk_events": int(r[6]),
                 "top_zones": list(r[7])}
                for r in rows
            ]}
        except Exception as e:
            return {"leaderboard": [], "error": str(e)}

    @web.get("/bench")
    def bench():
        try:
            ch = _get_ch_client()
            raw = ch.query("SELECT count() FROM default.moment_log").result_rows[0][0]
            mv = ch.query("SELECT count() FROM default.moment_state").result_rows[0][0]
            players = ch.query("SELECT uniqExact(player) FROM default.moment_log").result_rows[0][0]
            return {
                "raw_table_rows": int(raw),
                "mv_table_rows": int(mv),
                "players": int(players),
                "ratio": f"{int(raw) // max(int(mv), 1)}x fewer rows for the dashboard",
            }
        except Exception as e:
            return {"error": str(e)}

    return web