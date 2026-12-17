# models.py
def fatigue_score(event: dict, state: dict) -> float:
    """0-100 fatigue from minutes + recent action density."""
    minutes = event.get("minute", 0)
    actions_last_10 = state.get("actions_last_10", 0)
    pressures = state.get("pressures_last_10", 0)
    raw = (minutes / 90) * 40 + (actions_last_10 / 20) * 30 + (pressures / 10) * 30
    return round(min(100, raw), 1)

def injury_risk(event: dict, fatigue: float, state: dict) -> str:
    """low / medium / high from fatigue + age + prior load."""
    age = state.get("age", 26)
    prior_minutes = state.get("minutes_last_7_days", 0)
    score = fatigue * 0.6 + (age - 25) * 2 + prior_minutes * 0.1
    if score > 70:
        return "high"
    if score > 45:
        return "medium"
    return "low"

def tactics_state(event: dict, state: dict) -> dict:
    """Rule-based tactical snapshot from pitch zones."""
    x = (event.get("location") or [50, 50])[0]
    zone = "defensive_third" if x < 40 else "middle_third" if x < 80 else "final_third"
    return {"zone": zone, "team": event.get("team", "")}

def explain(event: dict, fatigue: float, risk: str, tactics: dict) -> str:
    """One readable sentence per event. Swap for an LLM call later."""
    player = event.get("player", "Player")
    minute = event.get("minute", 0)
    return (
        f"{minute}': {player} — fatigue {fatigue}, injury risk {risk}, "
        f"active in {tactics['zone'].replace('_', ' ')}."
    )