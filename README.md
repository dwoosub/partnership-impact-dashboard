# Uber Partnership Analysis: Partnership Impact Dashboard

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.50+-FF4B4B?logo=streamlit&logoColor=white)
![Snowflake SQL](https://img.shields.io/badge/SQL-Snowflake-29B5E8?logo=snowflake&logoColor=white)
![Data](https://img.shields.io/badge/data-100%25%20synthetic-lightgrey)

> **Is a ride-hail partnership bringing new business, or just moving existing customers onto a cheaper plan?**
> A Streamlit dashboard that measures an EV charging partnership end to end: new vs existing drivers, extra charging against similar customers, the discount given away, profit after energy costs, and whether regular customers are being crowded out.

> [!IMPORTANT]
> **All numbers are made up.** This is a portfolio version of a dashboard I built professionally. The layout, metrics and code match the original, but every site, driver, session, price and result comes from a synthetic data generator (`data/build_tables.py`). The numbers do not reflect the actual performance of Uber or any charging network.

![Program success](docs/01-program-success.png)

<details>
<summary>How net profit is built: with vs without Uber</summary>

![Profit with vs without Uber](docs/02-profit-with-vs-without.png)
</details>

---

## Contents
- [The business question](#the-business-question)
- [What the dashboard shows](#what-the-dashboard-shows)
- [Highlights](#highlights)
- [Methodology](#methodology)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Repository structure](#repository-structure)
- [Design decisions](#design-decisions)

---

## The business question

Uber drivers get an in-app charging plan at a set of partner stations, rolled out to drivers in steps. Leadership needs to know:

1. **Is it bringing new drivers?** Or mostly existing customers switching plans?
2. **Are existing drivers charging more?** And would they have anyway?
3. **What does the discount cost?** Existing drivers now pay less for charging they'd have done anyway.
4. **Is it profitable?** Once energy costs, which vary by hour and utility, are taken out.
5. **Is it crowding out regular customers?** At partner stations, in kWh, queues and charger capacity.

---

## What the dashboard shows

| Section | What it answers |
| --- | --- |
| **Program success** | Profit since launch as one running total: new drivers + extra charging − discount on usual charging = **net profit**. Includes a full with-vs-without-Uber table and a break-even tracker. |
| **1 · New drivers** | Share of drivers new to the network, plus winbacks (lapsed 180+ days). |
| **2 · Existing drivers' charging** | kWh per day before vs after joining, against 5 similar customers over the same dates. The difference is Uber's effect. An amber caveat appears while the windows are short. |
| **3 · Crowding out** | Times a regular driver likely waited for a charger an Uber driver was using, plus busy vs quiet sites. |
| **Daily Uber drivers** | First-day vs repeat drivers per day, stacked bars beside a day table, and how many came back. |
| **Existing drivers: cost and revenue** | $/kWh before vs after joining, the price cut by prior plan, and the revenue lift. |
| **Return curve** | How likely a driver is to come back after N days away; justifies the 180-day winback rule. |
| **Time of use** | When drivers charge, shaded by the plan's price periods, with profit per kWh in each. |
| **Volume vs crowding out** | Regular customers at partner sites vs matched sites and the same weeks last year. |
| **Charger capacity** | Full-house events and minutes, turnover gaps, and queues. |
| **Detail** | Sortable Metro / Site / Driver / Vehicle tables, downloadable as CSV. |

Sidebar filters: **metro** and **vehicle make**.

---

## Highlights

![New drivers, extra charging and crowding out](docs/03-drivers-and-effect.png)

<details>
<summary>How "Are existing drivers charging more?" is calculated</summary>

![Effect method](docs/04-effect-method.png)
</details>

![Daily Uber drivers](docs/05-daily-uber-drivers.png)

![Existing drivers: cost and revenue](docs/06-cost-and-revenue-breakdown.png)

![Return curve](docs/07-return-curve.png)

![Time of use](docs/08-time-of-use.png)

---

## Methodology

### Usual charging (existing drivers)
Each existing driver's usual pace is their kWh per calendar day before joining, using the **higher of** the 30-day and 180-day pace:
- 30 days alone misses infrequent chargers (someone who charges every 40 days can show 0).
- 180 days alone understates drivers who were ramping up.

**Winbacks** had no partner-site charge in the 180 days before joining, so all their charging counts as extra. The return curve shows why 180 days: past that point, fewer than 1 in 10 drivers come back in 30 days on their own.

### Similar customers
For each existing driver, the 5 customers who never used the Uber plan and were most alike before joining:
- **Same group:** same prior plan and same metro.
- **Closest match:** the sum of absolute log differences in charging days, kWh, and early-vs-late trend over the 30 days before joining.
- **Same dates:** each similar customer is measured over the driver's exact dates, so seasonality and holidays cancel out.

**Uber's effect = drivers' % change − similar customers' % change.**

### The joining-day caveat
Every driver charges on the day they join, but similar customers get no such guaranteed charge, so the effect runs high while windows are short. For example, a driver who charges 50 kWh every 10 days and doesn't change:

| Window | Charges | kWh per day | Looks like |
| --- | --- | --- | --- |
| Before (30 days) | 3 × 50 kWh | 150 ÷ 30 = **5.0** | |
| After, 12 days | 2 × 50 kWh (day 0 + day 10) | 100 ÷ 12 = **8.3** | **+67%** with no real change |
| After, 30 days | 3 × 50 kWh | 150 ÷ 30 = **5.0** | 0% |

The dashboard flags this ("Overstated for now") until drivers have 30 full days.

### Profit
Profit = what drivers paid − energy cost. Each charge is costed at its site's utility rate for its start hour, weekday/weekend and season. Net profit adds three things:
- **New drivers:** all their profit counts.
- **Extra charging:** profit on existing drivers' kWh above their usual pace.
- **Discount:** minus the lower price on charging they'd have done anyway, net of cheaper hours and Pass+ fees lost.

### Crowding out
- **Matched sites:** each partner site is matched to the 3 non-partner sites with the closest kWh per day and trend before launch (difference-in-differences). The same weeks last year are shown as a seasonality check.
- **Queues:** a session "likely made someone wait" if it filled a site's last free charger and a regular driver plugged into that charger within 5 minutes of it ending.

---

## Architecture

```mermaid
flowchart LR
    A[build_tables.py<br/>simulated sessions,<br/>chargers, plans, rates] --> B[(22 tables<br/>data/tables/*.csv)]
    B --> C[app/streamlit_app.py<br/>Uber Partnership Analysis]
    S[sql/*.sql<br/>core methods in Snowflake SQL] -.same logic.-> B
```

- **Production:** a Snowflake stored procedure rebuilt the 22 tables daily from charging sessions, and the Streamlit in Snowflake app read them.
- **This repo:** `build_tables.py` builds the same 22 tables, with the same columns and definitions, from a simulation, so the dashboard code runs unchanged. The simulation includes a staged rollout, plan mix, time-of-day patterns, charger queues at each site, and utility rates.
- **`sql/`:** shows the core methods (usual pace, look-alike matching, matched-site lift) as standalone Snowflake SQL.

### Why 22 CSV files?
In production, the dashboard reads 22 Snowflake tables rebuilt daily from live charging data. The real data can't be shared, so `data/tables/` holds synthetic stand-ins: one CSV per production table, with the same names and columns. To run on Snowflake instead, swap the CSV loader in `streamlit_app.py` for queries against those tables; nothing else changes.

| Group | Tables |
| --- | --- |
| Drivers and sessions | `uber_drivers`, `uber_sessions`, `uber_driver_trend` |
| Look-alike matching | `uber_lookalike_drivers`, `uber_lookalike180` |
| Plans and fees | `uber_existing_plan_mix`, `uber_existing_plan_mix180`, `uber_existing_post_plan`, `uber_passplus_fees` |
| Sites and crowding out | `uber_site_segments_daily`, `uber_site_daily`, `uber_matched_sites_daily`, `uber_site_metro` |
| Charger capacity | `uber_site_occupancy_daily`, `uber_turnover_daily`, `uber_crowding_daily` |
| Energy cost and time of use | `uber_site_util_rate`, `uber_site_util_source`, `uber_tou` |
| Return behavior | `uber_return_curve_2yr`, `uber_dormant_pool` |
| Refresh status | `uber_refresh_log` |

---

## Quick start

```bash
git clone https://github.com/dwoosub/partnership-impact-dashboard.git
cd partnership-impact-dashboard
pip install -r requirements.txt
streamlit run app/streamlit_app.py
```

The synthetic tables are included, so the app starts right away. To regenerate them (fixed seed, about 4 minutes and 2 GB of memory):

```bash
python data/build_tables.py
```

---

## Repository structure

```
├── app/
│   └── streamlit_app.py           # the dashboard
├── data/
│   ├── build_tables.py            # synthetic simulation → 22 dashboard tables
│   └── tables/*.csv               # generated tables (committed)
├── sql/
│   ├── 01_driver_baselines.sql    # usual pace (30/180 rule), winbacks, after pace
│   ├── 02_lookalike_matching.sql  # 5 similar customers per driver + Uber's effect
│   └── 03_site_market_lift.sql    # matched comparison sites + market lift
├── docs/                          # dashboard screenshots (01–08)
├── .streamlit/config.toml
└── requirements.txt
```

---

## Design decisions

| Decision | Why |
| --- | --- |
| kWh per **calendar** day, not per charging day | Revenue follows total energy. Per-charging-day hides drivers who charge more often. |
| Higher of 30/180-day usual pace | Credits Uber conservatively, catching both infrequent chargers and drivers who were ramping up. |
| Similar customers must stay active after | Every driver is active after joining by definition, so the comparison must be too. |
| Profit after hour-by-hour energy cost | A cheaper plan can still pay off if drivers shift out of peak hours. |
| Regular = never on the Uber plan | Otherwise drivers' pre-joining charges count as "regular", then vanish after they join, faking a crowding-out effect. |
| Early-estimate mode until 30 full days | Short windows overstate the effect, so the page says so and switches to final numbers automatically. |

---

<sub>**Data note:** every number in this repository is synthetic. No real company, partner or customer data is included. The project reflects analysis methods I developed professionally, rebuilt on simulated data.</sub>
