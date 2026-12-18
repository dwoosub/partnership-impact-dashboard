-- Site-level market lift: regular customers' charging at partner sites vs
-- matched comparison sites (difference-in-differences crowding-out check).
-- Snowflake SQL. Mirrors metrics.site_market_lift() in app/metrics.py.

SET LAUNCH = '2025-05-05'::DATE;
SET AS_OF = (SELECT MAX(session_date) FROM sessions);

CREATE OR REPLACE TABLE site_market_lift_daily AS
-- Regular = customers who NEVER use the plan. Filtering on the session flag
-- instead would count future drivers' pre-joining charges as regular and then
-- drop them after they join, faking a crowding-out effect.
WITH regular_daily AS (
    SELECT s.site_id, st.is_partner, s.session_date, SUM(s.kwh) AS kwh
    FROM sessions AS s
    INNER JOIN sites AS st ON s.site_id = st.site_id
    WHERE s.customer_id NOT IN (SELECT customer_id FROM sessions WHERE is_partner_plan)
        AND s.session_date >= DATEADD('day', -30, $LAUNCH)
        AND s.session_date <= $AS_OF
    GROUP BY s.site_id, st.is_partner, s.session_date
)

-- Pre-launch profile: kWh per day and trend (late vs early half of the 30 days)
, pre AS (
    SELECT
        site_id,
        is_partner,
        SUM(kwh) / 30 AS kwh_day,
        LN(1 + SUM(IFF(session_date >= DATEADD('day', -15, $LAUNCH), kwh, 0)))
        - LN(1 + SUM(IFF(session_date < DATEADD('day', -15, $LAUNCH), kwh, 0))) AS trend
    FROM regular_daily
    WHERE session_date < $LAUNCH
    GROUP BY site_id, is_partner
    HAVING SUM(kwh) > 0
)

-- Each partner site's 3 closest comparison sites
, matches AS (
    SELECT p.site_id AS partner_site, c.site_id AS match_site
    FROM pre AS p
    INNER JOIN pre AS c ON NOT c.is_partner
    WHERE p.is_partner
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY p.site_id
        ORDER BY ABS(LN(p.kwh_day) - LN(c.kwh_day)) + ABS(p.trend - c.trend), c.site_id
    ) <= 3
)

-- A comparison site matched to several partner sites counts several times
, weights AS (
    SELECT match_site AS site_id, COUNT(*) / 3 AS weight FROM matches GROUP BY match_site
)

SELECT
    d.session_date,
    'Partner sites' AS site_group,
    SUM(d.kwh) AS regular_kwh
FROM regular_daily AS d
WHERE d.site_id IN (SELECT partner_site FROM matches)
GROUP BY d.session_date

UNION ALL

SELECT
    d.session_date,
    'Matched sites' AS site_group,
    SUM(d.kwh * w.weight) AS regular_kwh
FROM regular_daily AS d
INNER JOIN weights AS w ON d.site_id = w.site_id
GROUP BY d.session_date;


-- Lift = partner sites' after/before change divided by matched sites' change, minus 1
WITH period_avg AS (
    SELECT
        site_group,
        AVG(IFF(session_date < $LAUNCH, regular_kwh, NULL)) AS before_kwh_day,
        AVG(IFF(session_date >= $LAUNCH, regular_kwh, NULL)) AS after_kwh_day
    FROM site_market_lift_daily
    GROUP BY site_group
)

SELECT
    MAX(IFF(site_group = 'Partner sites', after_kwh_day / before_kwh_day, NULL))
    / MAX(IFF(site_group = 'Matched sites', after_kwh_day / before_kwh_day, NULL)) - 1 AS market_lift
FROM period_avg;
