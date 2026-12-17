import clickhouse_connect, os

client = clickhouse_connect.get_client(
    host=os.environ["CH_HOST"],
    port=8443,
    username=os.environ["CH_USER"],
    password=os.environ["CH_PASSWORD"],
    secure=True,
)

client.command("""
CREATE TABLE IF NOT EXISTS match_events (
  match_id UInt64, idx UInt32, minute UInt8, second UInt8,
  team String, player String, event_type String,
  outcome String, x Float32, y Float32, xg Nullable(Float32),
  under_pressure Bool, possession UInt32, zone String
) ENGINE = MergeTree() ORDER BY (match_id, idx)
""")

rows = [
    [
        match_id,
        int(r["index"]),
        int(r["minute"]),
        int(r["second"]),
        str(r.get("team", "")),
        str(r.get("player", "")),
        str(r["type"]),
        str(r.get("pass_outcome", "") or r.get("shot_outcome", "")),
        float((r.get("location") or [0, 0])[0]),
        float((r.get("location") or [0, 0])[1]),
        r.get("shot_statsbomb_xg"),
        bool(r.get("under_pressure", False)),
        int(r.get("possession", 0)),
        zone_from_xy(r.get("location")),
    ]
    for _, r in events.iterrows()
]
client.insert("match_events", rows, column_names=[...])
