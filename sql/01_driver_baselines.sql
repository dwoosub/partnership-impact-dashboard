-- Driver baselines: usual charging before joining vs charging after joining.
-- Snowflake SQL. Generic schema (see README "Data model"):
--   sessions(session_id, customer_id, site_id, session_date, kwh, revenue, is_partner_plan)
--   sites(site_id, site_name, metro, is_partner)
-- Mirrors metrics.driver_paces() in app/metrics.py.

SET AS_OF = (SELECT MAX(session_date) FROM sessions);

CREATE OR REPLACE TABLE driver_paces AS
WITH partner_sessions AS (
    SELECT s.*
    FROM sessions AS s
    INNER JOIN sites AS st ON s.site_id = st.site_id
    WHERE st.is_partner
)

, drivers AS (
    -- Join date = first partner-plan charge. "New" if it was their first charge anywhere
    SELECT
        p.customer_id,
        MIN(p.session_date) AS join_date,
        ANY_VALUE(fs.first_seen) AS first_seen,
        DATEDIFF('day', ANY_VALUE(fs.first_seen), MIN(p.session_date)) AS history_days
    FROM sessions AS p
    INNER JOIN (
        SELECT customer_id, MIN(session_date) AS first_seen FROM sessions GROUP BY customer_id
    ) AS fs ON p.customer_id = fs.customer_id
    WHERE p.is_partner_plan
    GROUP BY p.customer_id
)

, windows AS (
    SELECT
        d.customer_id,
        d.join_date,
        d.history_days,
        IFF(d.history_days > 0, 'Existing', 'New') AS driver_type,
        -- After window: day after joining (the joining-day charge is guaranteed for
        -- every driver, so counting it inflates lift) up to 30 days, through AS_OF
        LEAST(DATEDIFF('day', d.join_date, $AS_OF) + 1, 30) - 1 AS days_after,
        SUM(IFF(o.day_offset BETWEEN -30 AND -1, o.kwh, 0)) AS kwh_pre30,
        SUM(IFF(o.day_offset BETWEEN -180 AND -1, o.kwh, 0)) AS kwh_pre180,
        SUM(IFF(o.day_offset >= 1 AND o.day_offset < LEAST(DATEDIFF('day', d.join_date, $AS_OF) + 1, 30), o.kwh, 0))
            AS kwh_after
    FROM drivers AS d
    LEFT JOIN (
        SELECT ps.customer_id, ps.kwh, DATEDIFF('day', dr.join_date, ps.session_date) AS day_offset
        FROM partner_sessions AS ps
        INNER JOIN drivers AS dr ON ps.customer_id = dr.customer_id
    ) AS o ON d.customer_id = o.customer_id
    GROUP BY d.customer_id, d.join_date, d.history_days
)

SELECT
    customer_id,
    join_date,
    driver_type,
    history_days,
    days_after,
    -- Paces divide by the days of history a driver actually had (max 30 / 180)
    kwh_pre30 / NULLIF(LEAST(GREATEST(history_days, 1), 30), 0) AS pace_30,
    kwh_pre180 / NULLIF(LEAST(GREATEST(history_days, 1), 180), 0) AS pace_180,
    -- Winback: existing driver with no charge in the 180 days before joining
    driver_type = 'Existing' AND kwh_pre180 = 0 AS is_winback,
    -- Usual = higher of the 30- and 180-day pace (30 misses infrequent chargers,
    -- 180 understates drivers who were ramping up). New drivers' usual is 0.
    IFF(driver_type = 'New', 0, GREATEST(pace_30, pace_180)) AS usual_pace,
    kwh_after / NULLIF(days_after, 0) AS after_pace,
    after_pace - usual_pace AS lift_pace,
    days_after >= 7 AS measurable
FROM windows;
