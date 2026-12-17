# burst.py — run in a second terminal mid-demo
import requests
URL = "https://erdincmutlu--moment-machine-api-dev.us-east.modal.run/event"

for i in range(6):
    payload = {
        "match_id": "FUL-2026-01", "minute": 65,
        "team": "Fulham", "player": "Wilson",
        "type": "sprint", "location": [80, 30],
        "state": {
            "actions_last_10": 20 + i * 3,
            "pressures_last_10": 8 + i,
            "age": 29, "minutes_last_7_days": 270,
        },
    }
    r = requests.post(URL, json=payload).json()
    print(f"F={r['fatigue']} R={r['injury_risk']}  {r['moment']}")