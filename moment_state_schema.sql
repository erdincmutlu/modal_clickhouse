CREATE TABLE IF NOT EXISTS default.moment_state
(
    player       String,
    team         String,
    max_fatigue  AggregateFunction(max, Float32),
    current_risk AggregateFunction(argMax, String, DateTime),
    current_zone AggregateFunction(argMax, String, DateTime),
    current_min  AggregateFunction(argMax, UInt8, DateTime),
    last_seen    AggregateFunction(max, DateTime),
    event_count  AggregateFunction(count)
)
ENGINE = AggregatingMergeTree()
ORDER BY (player, team);

CREATE MATERIALIZED VIEW IF NOT EXISTS default.moment_state_mv
TO default.moment_state
AS
SELECT
    player,
    team,
    maxState(fatigue)            AS max_fatigue,
    argMaxState(injury_risk, ts) AS current_risk,
    argMaxState(zone, ts)        AS current_zone,
    argMaxState(minute, ts)      AS current_min,
    maxState(ts)                 AS last_seen,
    countState()                 AS event_count
FROM default.moment_log
GROUP BY player, team;