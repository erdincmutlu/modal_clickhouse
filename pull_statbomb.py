from statsbombpy import sb

matches = sb.matches(competition_id=55, season_id=282)
match_id = matches.iloc[0]["match_id"]

events = sb.events(match_id=match_id)
# CRITICAL: statsbombpy returns events TYPE-GROUPED, not match order.
events = events.sort_values("index").reset_index(drop=True)