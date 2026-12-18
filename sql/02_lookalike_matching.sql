-- Look-alike matching: for each existing driver, the 5 most similar customers
-- who never used the partner plan, measured over that driver's exact dates.
-- Snowflake SQL. Requires driver_paces (01_driver_baselines.sql).
-- Mirrors metrics.match_lookalikes() in app/metrics.py.

SET AS_OF = (SELECT MAX(session_date) FROM sessions);

CREATE OR REPLACE TABLE lookalike_pairs AS
WITH partner_sessions AS (
    SELECT s.customer_id, s.session_date, s.kwh, st.metro
    FROM sessions AS s
    INNER JOIN sites AS st ON s.site_id = st.site_id
    WHERE st.is_partner
)

, plan_users AS (
    SELECT DISTINCT customer_id FROM sessions WHERE is_partner_plan
)

, first_seen AS (
    SELECT customer_id, MIN(session_date) AS first_seen FROM sessions GROUP BY customer_id
)

-- Existing drivers with 30+ days of history and 7+ days since joining
, targets AS (
    SELECT customer_id, join_date, days_after
    FROM driver_paces
    WHERE driver_type = 'Existing' AND history_days >= 30 AND measurable
)

, anchors AS (
    SELECT DISTINCT join_date, days_after FROM targets
)

-- Pool: partner-site customers who never used the plan
, pool AS (
    SELECT ps.*
    FROM partner_sessions AS ps
    LEFT JOIN plan_users AS pu ON ps.customer_id = pu.customer_id
    WHERE pu.customer_id IS NULL
)

-- Features for every (anchor date, customer): 30 days before vs the after window.
-- Candidates are scored on each driver's joining date, so both sides of every
-- comparison cover exactly the same calendar days.
, features AS (
    SELECT
        a.join_date,
        x.customer_id,
        COUNT(DISTINCT IFF(x.day_offset < 0, x.session_date, NULL)) AS pre_cdays,
        SUM(IFF(x.day_offset < 0, x.kwh, 0)) AS pre_kwh,
        SUM(IFF(x.day_offset < -15, x.kwh, 0)) AS pre_kwh_early,
        SUM(IFF(x.day_offset >= 1 AND x.day_offset <= a.days_after, x.kwh, 0)) AS post_kwh,
        COUNT_IF(x.day_offset >= 1 AND x.day_offset <= a.days_after) AS post_sessions,
        MODE(x.metro) AS metro,
        LN(1 + pre_kwh_early) - LN(1 + pre_kwh - pre_kwh_early) AS trend
    FROM anchors AS a
    INNER JOIN (
        SELECT
            a2.join_date,
            p.customer_id,
            p.session_date,
            p.kwh,
            p.metro,
            DATEDIFF('day', a2.join_date, p.session_date) AS day_offset
        FROM partner_sessions AS p
        INNER JOIN anchors AS a2
            ON p.session_date >= DATEADD('day', -30, a2.join_date)
            AND p.session_date <= DATEADD('day', a2.days_after, a2.join_date)
    ) AS x ON a.join_date = x.join_date
    GROUP BY a.join_date, x.customer_id
)

, driver_features AS (
    SELECT f.*, t.days_after
    FROM features AS f
    INNER JOIN targets AS t ON f.customer_id = t.customer_id AND f.join_date = t.join_date
    WHERE f.pre_cdays > 0
)

, candidate_features AS (
    SELECT f.*
    FROM features AS f
    INNER JOIN (SELECT DISTINCT customer_id FROM pool) AS p ON f.customer_id = p.customer_id
    INNER JOIN first_seen AS fs ON f.customer_id = fs.customer_id
    WHERE fs.first_seen <= DATEADD('day', -30, f.join_date)  -- on the network 30+ days
        AND f.pre_cdays > 0
        AND f.post_sessions > 0  -- active after, like every driver (otherwise churn biases the comparison)
)

SELECT
    d.customer_id AS driver_id,
    c.customer_id AS lookalike_id,
    d.join_date,
    d.days_after,
    d.pre_kwh / 30 AS driver_pre_pace,
    c.pre_kwh / 30 AS lookalike_pre_pace,
    c.post_kwh / d.days_after AS lookalike_post_pace,
    -- Distance: absolute log differences in charging days, kWh and trend
    ABS(LN(1 + d.pre_cdays) - LN(1 + c.pre_cdays))
    + ABS(LN(1 + d.pre_kwh) - LN(1 + c.pre_kwh))
    + ABS(d.trend - c.trend) AS distance
FROM driver_features AS d
INNER JOIN candidate_features AS c
    ON d.join_date = c.join_date
    AND d.metro = c.metro
QUALIFY ROW_NUMBER() OVER (PARTITION BY d.customer_id ORDER BY distance, c.customer_id) <= 5;


-- Summary: plan effect = drivers' % change minus look-alikes' % change
WITH per_driver AS (
    SELECT
        lp.driver_id,
        ANY_VALUE(lp.driver_pre_pace) AS driver_pre_pace,
        ANY_VALUE(dp.after_pace) AS driver_post_pace,
        AVG(lp.lookalike_pre_pace) AS lookalike_pre_pace,
        AVG(lp.lookalike_post_pace) AS lookalike_post_pace
    FROM lookalike_pairs AS lp
    INNER JOIN driver_paces AS dp ON lp.driver_id = dp.customer_id
    GROUP BY lp.driver_id
)

SELECT
    COUNT(*) AS n_drivers,
    SUM(driver_post_pace) / SUM(driver_pre_pace) - 1 AS driver_change,
    SUM(lookalike_post_pace) / SUM(lookalike_pre_pace) - 1 AS lookalike_change,
    driver_change - lookalike_change AS plan_effect
FROM per_driver;
