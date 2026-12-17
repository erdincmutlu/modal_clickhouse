# replay.py
import time, requests, os
from statsbombpy import sb
import pandas as pd

URL = os.environ.get("MOMENT_URL",
    "https://erdincmutlu--moment-machine-api-dev.us-east.modal.run/event")

# Euro 2024, first match
matches = sb.matches(competition_id=55, season_id=282)
match_id = int(matches.iloc[0]["match_id"])
events = sb.events(match_id=match_id).sort_values("index").reset_index(drop=True)

# Player ages from lineups — needed by injury_risk
lineups = sb.lineups(match_id=match_id)
ages = {}
for team, df in lineups.items():
    for _, row in df.iterrows():
        ages[row["player_name"]] = row.get("age", 26)

# Rolling state per player — this is what makes models "live"
state = {}

def update_state(ev):
    p = ev.get("player")
    if not p:
        return {}
    s = state.setdefault(p, {
        "actions_last_10": 0,
        "pressures_last_10": 0,
        "age": ages.get(p, 26),
        "minutes_last_7_days": 0,
    })
    minute = int(ev.get("minute", 0))
    # reset rolling window every 10 minutes
    if minute % 10 == 0:
        s["actions_last_10"] = 0
        s["pressures_last_10"] = 0
    s["actions_last_10"] += 1
    if ev.get("type") == "Pressure":
        s["pressures_last_10"] += 1
    return s

for _, ev in events.iterrows():
    if pd.isna(ev.get("player")):     # skip non-player events (halftime etc.)
        continue
    minute = int(ev.get("minute", 0))
    if minute < 60:                    # jump to second half for a shorter demo
        continue

    payload = {
        "match_id": str(match_id),
        "minute": minute,
        "team": ev.get("team", ""),
        "player": ev.get("player", ""),
        "type": ev.get("type", ""),
        "location": ev.get("location") if isinstance(ev.get("location"), list) else [50, 50],
        "state": update_state(ev),
    }
    try:
        r = requests.post(URL, json=payload, timeout=10).json()
        print(f"{minute:>3}'  {r['player']:<18} F={r['fatigue']:>5}  R={r['injury_risk']:<6}  {r['moment']}")
    except Exception as e:
        print(f"  ! {e}")
    time.sleep(0.3)                      # 1 event every 2s