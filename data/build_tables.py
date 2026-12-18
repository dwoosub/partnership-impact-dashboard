"""Build every table the dashboard reads, from a synthetic charging simulation.

All numbers are made up. The simulation mimics an early partnership launch:
a ride-hail partner gives its drivers an in-app charging plan at a set of
partner sites, rolled out to drivers in three steps. Each output table has the
same columns and definitions as the production refresh procedure, so the
dashboard code runs unchanged on top of it.

Run:  python data/build_tables.py      (writes data/tables/*.csv)
"""

import heapq
from pathlib import Path

import numpy as np
import pandas as pd

OUT_DIR = Path(__file__).resolve().parent / "tables"
SEED = 20251117

# ── Timeline ─────────────────────────────────────────────────
LAUNCH = pd.Timestamp("2025-11-17")
AS_OF = pd.Timestamp("2025-12-19")  # last full day of data
TODAY = AS_OF + pd.Timedelta(days=1)  # plays the role of current_date()
HIST_START = LAUNCH - pd.Timedelta(days=215)  # partner metros: enough for 180-day look-backs
REST_START = LAUNCH - pd.Timedelta(days=95)  # comparison sites: 90-day segment history
# Rollout: share of drivers with the plan in their app, by date
ROLLOUT = [(LAUNCH, 0.04), (LAUNCH + pd.Timedelta(days=18), 0.50), (LAUNCH + pd.Timedelta(days=21), 1.00)]
PT_TO_UTC = pd.Timedelta(hours=8)  # winter (PST)

# ── Network ──────────────────────────────────────────────────
METRO_SITES = {"Los Angeles / OC": 70, "SF Bay Area": 45, "San Diego": 35}
N_REST_SITES = 90
CITIES = {
    "Los Angeles / OC": ["Irvine", "Pasadena", "Torrance", "Long Beach", "Anaheim", "Burbank", "Santa Monica", "Glendale"],
    "SF Bay Area": ["Oakland", "San Jose", "Fremont", "Hayward", "San Mateo", "Walnut Creek", "Palo Alto", "Alameda"],
    "San Diego": ["San Diego", "Chula Vista", "Carlsbad", "Escondido", "Oceanside", "La Mesa"],
    "Rest of CA": ["Fresno", "Bakersfield", "Sacramento", "Stockton", "Modesto", "Santa Barbara", "Redding", "Visalia"],
}
UTILITIES = {
    "Los Angeles / OC": [("Southern California Edison", 0.72), ("Los Angeles Dept of Water & Power", 0.18),
                         ("Burbank Water and Power", 0.05), ("Pasadena Water and Power", 0.05)],
    "SF Bay Area": [("Pacific Gas & Electric", 0.9), ("City of Palo Alto Utilities, CA", 0.05), ("Alameda Municipal Power", 0.05)],
    "San Diego": [("San Diego Gas & Electric", 1.0)],
}
# Illustrative energy cost $/kWh by window: (peak 4-9pm, low-cost hours, other), winter weekday
UTIL_WINDOWS = {
    "Los Angeles / OC": (range(16, 21), range(8, 16), 0.31, 0.13, 0.20),
    "SF Bay Area": (range(16, 21), range(9, 14), 0.38, 0.18, 0.24),
    "San Diego": (range(16, 21), [*range(0, 6), *range(10, 14)], 0.37, 0.21, 0.27),
}

# ── Plans: (plan_group, charge_plan label, $/kWh). Placeholder prices, not real tariffs ──
PLANS = {
    "Walkup": ("Walkup", "Walkup", 0.64),
    "Pass": ("Pass", "Pass", 0.56),
    "Pass+": ("Pass+", "Pass+", 0.44),
    "Fixed": ("Fixed", "Fixed", 0.49),
    "Unlimited": ("Unlimited", "Unlimited", 0.0),
    "OEM": ("Freevend/Testing", "OEM / free plans", 0.0),
    "Ridehail": ("Pass", "Ridehail (fleet)", 0.47),
}
REGULAR_MIX = {"Walkup": 0.38, "Pass": 0.34, "Pass+": 0.14, "Fixed": 0.03, "Unlimited": 0.02, "OEM": 0.09}
DRIVER_MIX = {"Walkup": 0.22, "Pass": 0.33, "Pass+": 0.22, "Ridehail": 0.12, "Fixed": 0.04, "Unlimited": 0.02, "OEM": 0.05}
# Partner plan price by period (illustrative)
PARTNER_PRICE = {"Overnight": 0.30, "Daytime": 0.35, "Peak": 0.53, "Late evening": 0.33}
PASSPLUS_FEE = 7.0

MAKES = [("Tesla Model 3", 0.2), ("Tesla Model Y", 0.17), ("Hyundai Ioniq 5", 0.09), ("Kia EV6", 0.07),
         ("Chevy Bolt EUV", 0.08), ("Ford Mustang Mach-E", 0.07), ("Nissan Leaf", 0.05), ("VW ID.Buzz", 0.03),
         ("Rivian R1S", 0.03), ("BMW i4", 0.03), ("Kia Niro EV", 0.04), ("Hyundai Kona Electric", 0.04),
         ("Polestar 2", 0.02), ("Mercedes EQE", 0.02), ("Toyota bZ4X", 0.03), ("Audi Q4 e-tron", 0.03)]

# Hour-of-day profiles (Pacific): regular customers, drivers on their old plan, drivers on the partner plan
_h = np.arange(24)
HOUR_REGULAR = np.exp(-0.5 * ((_h - 15) / 4.5) ** 2) + 0.15
HOUR_DRIVER = np.exp(-0.5 * ((_h - 13) / 5.0) ** 2) + 0.25
HOUR_PLAN = HOUR_DRIVER * np.where((_h >= 16) & (_h < 21), 0.55, 1.0) * np.where((_h < 8) | (_h >= 22), 1.5, 1.0)


def _p(v):
    v = np.asarray(v, float)
    return v / v.sum()


def tou_period(hr):
    return np.select([hr < 8, hr < 14, hr < 22], ["Overnight", "Daytime", "Peak"], "Late evening")


# ─────────────────────────────────────────────────────────────
# 1. Sites
# ─────────────────────────────────────────────────────────────
def make_sites(rng):
    rows, sid = [], 200100
    for metro, n in [*METRO_SITES.items(), ("Rest of CA", N_REST_SITES)]:
        for i in range(n):
            sid += int(rng.integers(3, 40))
            city = rng.choice(CITIES[metro])
            rows.append((str(sid), f"Station {i + 1:03d} ({city}, CA)", city, metro))
    sites = pd.DataFrame(rows, columns=["site_id", "site_name", "city", "metro"])
    sites["is_partner"] = sites["metro"] != "Rest of CA"
    sites["chargers"] = np.where(sites["is_partner"], rng.choice([6, 6, 8, 8, 8, 10], len(sites)), rng.choice([6, 8, 8, 10], len(sites)))
    sites["demand"] = rng.lognormal(0, 0.45, len(sites)) * sites["chargers"] / 6
    util = []
    for metro in sites["metro"]:
        opts = UTILITIES.get(metro)
        util.append(rng.choice([u for u, _ in opts], p=_p([w for _, w in opts])) if opts else None)
    sites["utility"] = util
    return sites


# ─────────────────────────────────────────────────────────────
# 2. Customers
# ─────────────────────────────────────────────────────────────
def make_customers(rng, sites):
    partner = sites[sites["is_partner"]]
    rest = sites[~sites["is_partner"]]
    groups = [("regular_partner", 52000), ("regular_rest", 30000), ("driver_existing", 640), ("driver_new", 270)]
    rows = []
    for kind, n in groups:
        pool = rest if kind == "regular_rest" else partner
        home = rng.choice(pool["site_id"].to_numpy(), n, p=_p(pool["demand"]))
        mix = DRIVER_MIX if kind.startswith("driver") else REGULAR_MIX
        plan = rng.choice(list(mix), n, p=_p(list(mix.values())))
        is_drv = kind.startswith("driver")
        rows.append(
            pd.DataFrame(
                {
                    "kind": kind,
                    "home_site": home,
                    "plan": plan,
                    "interval": rng.lognormal(np.log(4.2 if is_drv else 9.0), 0.55, n),
                    "kwh_mean": rng.lognormal(np.log(36 if is_drv else 31), 0.28, n),
                    "make": rng.choice([m for m, _ in MAKES], n, p=_p([w for _, w in MAKES])),
                }
            )
        )
    c = pd.concat(rows, ignore_index=True)
    c["customer_id"] = [f"V{i:06d}" for i in range(len(c))]
    c["metro"] = c["home_site"].map(sites.set_index("site_id")["metro"])
    # Same arrival pattern everywhere (comparison-site sessions are trimmed to REST_START later)
    start = np.full(len(c), HIST_START)
    n = len(c)
    # Most customers were on the network long before the window; some arrive during it
    late = rng.random(n) < np.where(c["kind"].str.startswith("regular"), 0.22, 0.10)
    window_days = (TODAY - pd.to_datetime(start)).days
    c["active_from"] = pd.to_datetime(start) + pd.to_timedelta(np.where(late, rng.integers(0, window_days), 0), unit="D")
    c["first_seen"] = np.where(late, c["active_from"], pd.to_datetime(start) - pd.to_timedelta(rng.integers(30, 1500, n), unit="D"))
    c["first_seen"] = pd.to_datetime(c["first_seen"])

    # Partner drivers: access date from the rollout, then a short delay before their first plan charge
    drv = c["kind"].str.startswith("driver").to_numpy()
    shares = np.array([s for _, s in ROLLOUT])
    wave = np.searchsorted(shares, rng.random(n))
    access = pd.to_datetime([ROLLOUT[min(w, len(ROLLOUT) - 1)][0] for w in wave])
    join = access + pd.to_timedelta(rng.geometric(0.22, n) - 1, unit="D")
    takes_up = drv & (rng.random(n) < 0.93) & (join <= AS_OF)
    c["join_date"] = pd.NaT
    c.loc[takes_up, "join_date"] = join[takes_up]
    new = (c["kind"] == "driver_new").to_numpy()
    c.loc[new, "active_from"] = c.loc[new, "join_date"]
    c.loc[new, "first_seen"] = c.loc[new, "join_date"]
    # Winbacks: existing drivers who had stopped charging 180+ days before joining
    ex = (c["kind"] == "driver_existing").to_numpy() & takes_up
    wb = ex & (rng.random(n) < 0.13)
    c["lapsed_until"] = pd.NaT
    c.loc[wb, "lapsed_until"] = c.loc[wb, "join_date"]
    c["lapse_from"] = pd.NaT
    c.loc[wb, "lapse_from"] = c.loc[wb, "join_date"] - pd.to_timedelta(rng.integers(185, 214, wb.sum()), unit="D")
    c.loc[wb, "active_from"] = pd.to_datetime(HIST_START)
    # Some regulars stop for good partway (natural churn)
    churn = c["kind"].str.startswith("regular").to_numpy() & (rng.random(n) < 0.12)
    c["churn_at"] = pd.NaT
    c.loc[churn, "churn_at"] = c.loc[churn, "active_from"] + pd.to_timedelta(rng.integers(20, 200, churn.sum()), unit="D")
    return c


# ─────────────────────────────────────────────────────────────
# 3. Sessions (the synthetic fact table)
# ─────────────────────────────────────────────────────────────
def simulate_sessions(rng, sites, c):
    days = pd.date_range(HIST_START, AS_OF, freq="D")
    nd = len(days)
    season = (1 + 0.06 * np.sin(2 * np.pi * (days.dayofyear.to_numpy() - 200) / 365)
              + 0.05 * (days.dayofweek.to_numpy() < 5)) * np.where((days.month == 11) & (days.day >= 26) & (days.day <= 29), 0.85, 1.0)

    day_of = lambda col: (pd.to_datetime(c[col]) - HIST_START).dt.days.to_numpy()
    join_all = np.where(c["join_date"].notna(), day_of("join_date"), 10**6).astype(int)
    active_all = day_of("active_from")
    churn_all = np.where(c["churn_at"].notna(), day_of("churn_at"), 10**6)
    lapse_all = np.where(c["lapse_from"].notna(), day_of("lapse_from"), 10**6)
    rate_all = 1 / c["interval"].to_numpy()
    lift_all = np.where((c["kind"] == "driver_existing").to_numpy(), 1.32, 1.0)

    # Customers x days in batches, to keep memory small
    d_ix = np.arange(nd)[None, :]
    ci_parts, di_parts = [], []
    for lo in range(0, len(c), 15000):
        sl = slice(lo, lo + 15000)
        join_i = join_all[sl][:, None]
        after = d_ix >= join_i
        p = rate_all[sl][:, None] * season[None, :] * np.where(after, lift_all[sl][:, None], 1.0)
        charged = (
            (rng.random(p.shape) < np.clip(p, 0, 1))
            & (d_ix >= active_all[sl][:, None])
            & (d_ix < churn_all[sl][:, None])
            & ~((d_ix >= lapse_all[sl][:, None]) & (d_ix < join_i))
        )
        has_join = join_i[:, 0] < nd
        charged[np.where(has_join)[0], join_i[has_join, 0]] = True  # first plan charge on joining day
        ci_b, di_b = np.nonzero(charged)
        ci_parts.append(ci_b + lo)
        di_parts.append(di_b)
        del p, charged, after
    ci, di = np.concatenate(ci_parts), np.concatenate(di_parts)
    n = len(ci)
    kind = c["kind"].to_numpy()[ci]
    is_drv = np.char.startswith(kind.astype(str), "driver")
    on_plan = (di >= join_all[ci]) & is_drv
    # Drivers stay in their home metro's partner sites; regulars mostly at home, sometimes nearby
    metro_of_site = sites.set_index("site_id")["metro"]
    home = c["home_site"].to_numpy()[ci]
    away = np.empty(n, dtype=object)
    for metro, g in sites.groupby("metro"):
        mask = metro_of_site.reindex(home).to_numpy() == metro
        away[mask] = rng.choice(g["site_id"].to_numpy(), mask.sum(), p=_p(g["demand"]))
    site = np.where(rng.random(n) < np.where(is_drv, 0.62, 0.8), home, away)

    hours = np.empty(n, dtype=int)
    for prof, mask in [(HOUR_PLAN, on_plan), (HOUR_DRIVER, is_drv & ~on_plan), (HOUR_REGULAR, ~is_drv)]:
        hours[mask] = rng.choice(24, mask.sum(), p=_p(prof))
    minutes = rng.integers(0, 60, n)
    start_pt = days[di] + pd.to_timedelta(hours * 60 + minutes, unit="m")
    kwh = np.round(rng.gamma(4.5, c["kwh_mean"].to_numpy()[ci] / 4.5), 3)
    power = rng.uniform(45, 130, n)
    dur_min = kwh / power * 60 + rng.uniform(3, 9, n)
    idle = np.where(rng.random(n) < 0.07, rng.uniform(3, 35, n), 0.0)

    # Plan on each charge: drivers mostly use the partner plan after joining (some still use their old plan)
    plan_key = c["plan"].to_numpy()[ci].astype(object)
    old_plan_after = on_plan & (rng.random(n) < 0.06)
    on_plan = on_plan & ~old_plan_after
    plan_group = np.array([PLANS[k][0] for k in plan_key], dtype=object)
    charge_plan = np.array([PLANS[k][1] for k in plan_key], dtype=object)
    price = np.array([PLANS[k][2] for k in plan_key])
    period = tou_period(hours)
    partner_price = np.vectorize(PARTNER_PRICE.get)(period)
    plan_group = np.where(on_plan, "Uber", plan_group)
    charge_plan = np.where(on_plan, "Uber", charge_plan)
    price = np.where(on_plan, partner_price, price)
    revenue = np.round(kwh * price * rng.uniform(0.97, 1.03, n), 2)

    s = pd.DataFrame(
        {
            "vehicle_identifier": c["customer_id"].to_numpy()[ci],
            "site_id": site,
            "start_pt": start_pt,
            "kwh": kwh,
            "session_cost": revenue,
            "subscription_plan_group": plan_group,
            "charge_plan": charge_plan,
            "dur_min": dur_min,
            "idle_min": idle,
            "hr": hours,
        }
    )
    # Comparison-site customers only exist from REST_START
    s = s[~((kind == "regular_rest") & (s["start_pt"] < REST_START))]
    s["start_date_utc"] = s["start_pt"] + PT_TO_UTC
    s["end_date_utc"] = s["start_date_utc"] + pd.to_timedelta(s["dur_min"], unit="m")
    s["wknd"] = (s["start_pt"].dt.dayofweek >= 5).astype(int)
    s = s.sort_values("start_date_utc").reset_index(drop=True)
    s.insert(0, "session_id", np.arange(10_000_001, 10_000_001 + len(s)))
    s = s.merge(sites[["site_id", "metro", "site_name", "city"]], on="site_id", how="left")
    s["ps"] = (s["metro"] != "Rest of CA").astype(int)
    return s


# ─────────────────────────────────────────────────────────────
# 4. Utility rates (illustrative) and energy cost
# ─────────────────────────────────────────────────────────────
def site_rates(sites, rng):
    rows, src = [], []
    for _, st in sites[sites["is_partner"]].iterrows():
        peak_h, low_h, peak, low, other = UTIL_WINDOWS[st["metro"]]
        adj = rng.uniform(0.93, 1.07)
        for season in ("Winter", "Summer"):
            s_adj = 1.0 if season == "Winter" else 1.12
            for hr in range(24):
                for wknd in (0, 1):
                    w, r = ("Peak", peak) if hr in peak_h else ("Off-peak", low) if hr in low_h else ("Mid", other)
                    if wknd and w == "Peak" and st["metro"] == "Los Angeles / OC":
                        r *= 0.8
                    rows.append((st["site_id"], st["utility"], st["metro"], season, hr, wknd, w, round(r * adj * s_adj, 3)))
        pk = f"{min(peak_h) % 12 or 12}pm-{(max(peak_h) + 1) % 12}pm"
        lo = "see rate file" if st["metro"] == "San Diego" else f"{min(low_h)}am-{(max(low_h) + 1) % 12}pm"
        src.append({"site_id": st["site_id"], "pilot_city": st["metro"], "utility_name": st["utility"],
                    "winter_on_peak": pk, "winter_mid_peak": "all other hours", "winter_off_peak": lo,
                    "winter_on_peak_price": round(peak * adj, 2), "winter_mid_peak_price": round(other * adj, 2),
                    "winter_off_peak_price": round(low * adj, 2),
                    "summer_on_peak": pk, "summer_mid_peak": "all other hours", "summer_off_peak": lo,
                    "summer_on_peak_price": round(peak * adj * 1.12, 2), "summer_mid_peak_price": round(other * adj * 1.12, 2),
                    "summer_off_peak_price": round(low * adj * 1.12, 2)})
    rate = pd.DataFrame(rows, columns=["site_id", "utility", "metro", "season", "hr", "wknd", "window", "rate"])
    return rate, pd.DataFrame(src)


def add_energy_cost(s, rate):
    season = np.where(s["start_pt"].dt.month.between(6, 9), "Summer", "Winter")
    key = rate.set_index(["site_id", "season", "hr", "wknd"])["rate"]
    idx = pd.MultiIndex.from_arrays([s["site_id"], season, s["hr"], s["wknd"]])
    s["energy_cost"] = s["kwh"].to_numpy() * key.reindex(idx).to_numpy()
    return s


# ─────────────────────────────────────────────────────────────
# 5. Chargers: queueing at each site (for full-house, turnover and waits)
# ─────────────────────────────────────────────────────────────
def assign_chargers(s, sites):
    """Greedy queue per site: a car takes the first free charger, or waits for the next one."""
    occ = s[s["start_date_utc"] >= LAUNCH - pd.Timedelta(days=35)].copy()
    chargers = sites.set_index("site_id")["chargers"]
    evse, st_new = np.empty(len(occ), dtype=object), np.empty(len(occ), dtype="datetime64[ns]")
    occ = occ.sort_values(["site_id", "start_date_utc"])
    pos = 0
    for site_id, g in occ.groupby("site_id", sort=False):
        k = int(chargers[site_id])
        free = [(np.datetime64("1970-01-01"), j) for j in range(k)]
        heapq.heapify(free)
        starts = g["start_date_utc"].to_numpy()
        durs = pd.to_timedelta(g["dur_min"] + g["idle_min"], unit="m").to_numpy()
        for t, d in zip(starts, durs):
            f, j = heapq.heappop(free)
            begin = max(t, f)
            heapq.heappush(free, (begin + d, j))
            evse[pos], st_new[pos] = f"{site_id}-{j + 1}", begin
            pos += 1
    occ["evseuid"], occ["st"] = evse, st_new
    occ["en"] = occ["st"] + pd.to_timedelta(occ["dur_min"] + occ["idle_min"], unit="m")
    occ["en"] = np.minimum(occ["en"], occ["st"] + pd.Timedelta(hours=4))
    occ["area"] = np.where(occ["metro"] == "Rest of CA", "Rest of CA", "Partner sites")
    occ["who"] = np.where((occ["subscription_plan_group"] == "Uber") & (occ["start_date_utc"] >= LAUNCH), "Uber", "Regular")
    occ = occ[occ["st"] < TODAY + PT_TO_UTC]
    return occ.reset_index(drop=True)


def occupancy_tables(occ):
    n = occ.groupby("site_id")["evseuid"].nunique().rename("chargers")
    ev = pd.concat([
        occ[["site_id", "area", "st", "session_id"]].rename(columns={"st": "ts"}).assign(d=1),
        occ[["site_id", "area", "en"]].rename(columns={"en": "ts"}).assign(d=-1, session_id=np.nan),
    ]).sort_values(["site_id", "ts", "d"])
    ev["busy"] = ev.groupby("site_id")["d"].cumsum()
    ev["nxt"] = ev.groupby("site_id")["ts"].shift(-1)
    ev = ev.join(n, on="site_id")
    ev["is_full"] = ev["busy"] >= ev["chargers"]
    ev["prev_full"] = ev.groupby("site_id")["is_full"].shift(1, fill_value=False)
    ev["session_date"] = (ev["ts"] - PT_TO_UTC).dt.normalize()
    ev["full_sec"] = np.where(ev["is_full"] & ev["nxt"].notna(), (ev["nxt"] - ev["ts"]).dt.total_seconds(), 0)
    occupancy = (
        ev.groupby(["session_date", "site_id", "area"])
        .agg(chargers=("chargers", "first"), full_events=("is_full", lambda x: 0), full_minutes=("full_sec", "sum"))
        .reset_index()
    )
    fe = ev[ev["is_full"] & ~ev["prev_full"]].groupby(["session_date", "site_id", "area"]).size()
    occupancy["full_events"] = occupancy.set_index(["session_date", "site_id", "area"]).index.map(fe).fillna(0).astype(int)
    occupancy["full_minutes"] = occupancy["full_minutes"] / 60

    o = occ.sort_values(["evseuid", "st"]).copy()
    o["gap_min"] = (o["st"] - o.groupby("evseuid")["en"].shift(1)).dt.total_seconds() / 60
    o["session_date"] = (o["st"] - PT_TO_UTC).dt.normalize()
    turnover = (
        o.groupby(["session_date", "area", "who"])
        .agg(
            sessions=("session_id", "size"),
            idle_sessions=("idle_min", lambda x: int((x > 0).sum())),
            idle_minutes=("idle_min", "sum"),
            gap_0_5=("gap_min", lambda x: int(((x >= 0) & (x < 5)).sum())),
            gap_5_10=("gap_min", lambda x: int(((x >= 5) & (x < 10)).sum())),
            gap_10_30=("gap_min", lambda x: int(((x >= 10) & (x < 30)).sum())),
            gap_30p=("gap_min", lambda x: int((x >= 30).sum())),
        )
        .reset_index()
    )

    busy_at_start = ev.dropna(subset=["session_id"]).set_index("session_id")["busy"]
    o["next_st"] = o.groupby("evseuid")["st"].shift(-1)
    o["next_who"] = o.groupby("evseuid")["who"].shift(-1)
    o["took_last"] = o["session_id"].map(busy_at_start).to_numpy() >= o["site_id"].map(n).to_numpy()
    wait_s = (o["next_st"] - o["en"]).dt.total_seconds()
    o["regular_waiting"] = (o["next_who"] == "Regular") & wait_s.between(0, 300)
    o["tlw"] = o["took_last"] & o["regular_waiting"]
    crowding = (
        o.groupby(["session_date", "area", "who"])
        .agg(sessions=("session_id", "size"), took_last=("took_last", "sum"), took_last_waiting=("tlw", "sum"),
             took_last_waiting_kwh=("kwh", lambda x: float(x[o.loc[x.index, "tlw"]].sum())))
        .reset_index()
    )
    return occupancy, turnover, crowding


# ─────────────────────────────────────────────────────────────
# 6. Driver table (same columns and rules as the refresh procedure)
# ─────────────────────────────────────────────────────────────
def window_agg(f, lo_days, hi, name, anchor="first_uber_at"):
    """Partner-site sessions with start in [anchor + lo_days, hi) per driver: sessions, kWh, revenue, charging days."""
    lo = f[anchor] + pd.Timedelta(days=lo_days) if lo_days is not None else None
    m = (f["ps"] == 1) & (f["start_date_utc"] < hi)
    if lo is not None:
        m &= f["start_date_utc"] >= lo
    g = f[m].assign(day=f.loc[m, "start_date_utc"].dt.normalize()).groupby("vehicle_identifier")
    return pd.DataFrame({
        f"{name}_sessions": g.size(),
        f"{name}_kwh": g["kwh"].sum(),
        f"{name}_revenue": g["session_cost"].sum(),
        f"{name}_cdays": g["day"].nunique(),
    })


def build_drivers(s, c):
    uber = s[(s["subscription_plan_group"] == "Uber") & (s["start_date_utc"] >= LAUNCH)]
    u = uber.groupby("vehicle_identifier").agg(first_uber_at=("start_date_utc", "min"))
    u["vehicle_make_model"] = c.set_index("customer_id")["make"].reindex(u.index)
    u["is_id4"] = 0
    f = s[s["vehicle_identifier"].isin(u.index)].join(u["first_uber_at"], on="vehicle_identifier")
    first_seen = c.set_index("customer_id")["first_seen"]
    f_first = np.minimum(f.groupby("vehicle_identifier")["start_date_utc"].min(), first_seen.reindex(u.index) + PT_TO_UTC)

    pre_launch = f[(f["start_date_utc"] < LAUNCH) & (f["subscription_plan_group"] != "Uber")]
    pre_sorted = pre_launch.sort_values("start_date_utc")
    h = pre_sorted.groupby("vehicle_identifier").agg(hist_sessions=("session_id", "size"))
    real = pre_sorted[pre_sorted["subscription_plan_group"] != "Freevend/Testing"]
    h["prior_plan_group"] = real.groupby("vehicle_identifier")["subscription_plan_group"].last()
    h["prior_plan_group"] = h["prior_plan_group"].fillna(pre_sorted.groupby("vehicle_identifier")["subscription_plan_group"].last())
    lp = real.groupby("vehicle_identifier")["charge_plan"].last()
    h["last_plan"] = lp.reindex(h.index).fillna("OEM / free plans")
    # History before the simulated window still counts as network history
    seen_before = first_seen.reindex(u.index) < HIST_START
    h = h.reindex(u.index)
    h.loc[seen_before & h["hist_sessions"].isna(), "hist_sessions"] = 1
    launch30 = window_agg(f.assign(_l=LAUNCH), -30, LAUNCH, "pre30", anchor="_l")

    today = TODAY
    p = pd.DataFrame(index=u.index)
    p = p.join(window_agg(f, -28, f["first_uber_at"], "pre28"))
    p = p.join(window_agg(f, 0, today, "post"))
    p = p.join(window_agg(f, -30, f["first_uber_at"], "pre30o"))
    p = p.join(window_agg(f, -180, f["first_uber_at"], "pre180"))
    d0 = u["first_uber_at"].dt.normalize()
    end30 = (d0 + pd.Timedelta(days=30)).clip(upper=today)
    post30 = f[(f["ps"] == 1) & (f["start_date_utc"] >= f["first_uber_at"])
               & (f["start_date_utc"] < f["vehicle_identifier"].map(end30))]
    g = post30.assign(day=post30["start_date_utc"].dt.normalize()).groupby("vehicle_identifier")
    p["post30_sessions"], p["post30_kwh"], p["post30_revenue"] = g.size(), g["kwh"].sum(), g["session_cost"].sum()
    p["post30_cdays"] = g["day"].nunique()
    day1 = f[(f["ps"] == 1) & (f["start_date_utc"] >= f["first_uber_at"])
             & (f["start_date_utc"] < f["vehicle_identifier"].map(d0 + pd.Timedelta(days=1)))]
    p["day1_kwh"] = day1.groupby("vehicle_identifier")["kwh"].sum()
    p["day1_revenue"] = day1.groupby("vehicle_identifier")["session_cost"].sum()
    before = f[(f["ps"] == 1) & (f["start_date_utc"] < f["first_uber_at"])]
    p = p.fillna(0)
    p["last_before_at"] = before.groupby("vehicle_identifier")["start_date_utc"].max()

    gap = (d0 - f_first.dt.normalize()).dt.days
    p["full_pre28"] = (f_first <= u["first_uber_at"] - pd.Timedelta(days=28)).astype(int)
    p["hist30"] = (f_first <= u["first_uber_at"] - pd.Timedelta(days=30)).astype(int)
    p["hist180"] = (f_first <= u["first_uber_at"] - pd.Timedelta(days=180)).astype(int)
    p["pre_days"] = gap.clip(0, 30)
    p["pre180_days"] = gap.clip(0, 180)
    p["post_days"] = (today - d0).dt.days
    p["post30_days"] = p["post_days"].clip(upper=30)

    d = u.join(h).join(p).join(launch30[["pre30_sessions", "pre30_kwh", "pre30_revenue"]])
    d["hist_sessions"] = d["hist_sessions"].fillna(0)
    d["first_seen_at"] = f_first
    d["driver_type"] = np.where(d["hist_sessions"] > 0, "Existing", "New")
    for col in ("prior_plan_group", "last_plan"):
        d.loc[d["driver_type"] == "New", col] = None
    d["refreshed_at"] = TODAY + pd.Timedelta(hours=14, minutes=55)
    d["returning6m"] = ((d["driver_type"] == "Existing") & (d["last_before_at"] < d["first_uber_at"] - pd.DateOffset(months=6))).astype(int)
    d["winback180"] = ((d["driver_type"] == "Existing") & (d["pre180_sessions"] == 0)).astype(int)
    for col in ("pre30_sessions", "pre30_kwh", "pre30_revenue"):
        d[col] = d[col].fillna(0)
    return d.reset_index().rename(columns={"index": "vehicle_identifier"})


# ─────────────────────────────────────────────────────────────
# 7. Look-alikes (30 and 180 days) and the trend around joining
# ─────────────────────────────────────────────────────────────
def _prior_plan(x, d0):
    pre = x[(x["start_date_utc"] < d0) & (x["subscription_plan_group"] != "Freevend/Testing")]
    return pre.sort_values("start_date_utc").groupby("vehicle_identifier")["subscription_plan_group"].last()


def lookalikes(s, drivers, look_back, early_days, use_rec):
    ex = drivers[drivers["driver_type"] == "Existing"].copy()
    ex = ex[ex["hist30"] == 1] if look_back == 30 else ex[(ex["winback180"] == 0) & (ex["pre180_sessions"] > 0)]
    ex["d0"] = ex["first_uber_at"].dt.normalize()
    uber_ids = set(drivers["vehicle_identifier"])
    part = s[s["ps"] == 1]
    pool_win = 90 if look_back == 30 else 180
    pool_ids = set(part.loc[(part["start_date_utc"] >= LAUNCH - pd.Timedelta(days=pool_win)) & (part["start_date_utc"] < LAUNCH),
                            "vehicle_identifier"]) - uber_ids
    first_all = s.groupby("vehicle_identifier")["start_date_utc"].min()
    x = part[part["vehicle_identifier"].isin(pool_ids | set(ex["vehicle_identifier"]))]
    x = x[~((x["subscription_plan_group"] == "Uber") & (x["start_date_utc"] < LAUNCH))]

    pairs = []
    for d0, grp in ex.groupby("d0"):
        w = x[(x["start_date_utc"] >= d0 - pd.Timedelta(days=look_back)) & (x["start_date_utc"] < min(TODAY, d0 + pd.Timedelta(days=30)))]
        w = w.assign(day=w["start_date_utc"].dt.normalize())
        pre, post = w[w["start_date_utc"] < d0], w[w["start_date_utc"] >= d0]
        gp = pre.groupby("vehicle_identifier")
        st = pd.DataFrame({
            "pre_cdays": gp["day"].nunique(),
            "pre_kwh": gp["kwh"].sum(),
            "pre_rev": gp["session_cost"].sum(),
            "pre_kwh_early": pre[pre["start_date_utc"] < d0 - pd.Timedelta(days=early_days)].groupby("vehicle_identifier")["kwh"].sum(),
            "pre_sessions": gp.size(),
            "rec": (d0 - gp["start_date_utc"].max()).dt.days,
            "metro": gp["metro"].agg(lambda m: m.mode().iat[0]),
            "plan": _prior_plan(w, d0),
        })
        gq = post.groupby("vehicle_identifier")
        st["active_after"] = gq.size()
        st["post_cdays"] = gq["day"].nunique()
        st["post_kwh"], st["post_rev"], st["post_sessions"] = gq["kwh"].sum(), gq["session_cost"].sum(), gq.size()
        num = ["pre_kwh_early", "active_after", "post_cdays", "post_kwh", "post_rev", "post_sessions"]
        st[num] = st[num].astype(float).fillna(0)
        st = st[st["pre_cdays"] > 0]
        cand = st[st.index.isin(pool_ids)]
        cand = cand[first_all.reindex(cand.index) <= d0 - pd.Timedelta(days=look_back)]
        if look_back == 30:
            cand = cand[cand["active_after"] > 0]
        ratio = lambda t: np.log((1 + t["pre_kwh_early"]) / (1 + t["pre_kwh"] - t["pre_kwh_early"]))
        for vid in grp["vehicle_identifier"]:
            if vid not in st.index:
                continue
            me = st.loc[vid]
            plan_ = grp.loc[grp["vehicle_identifier"] == vid, "prior_plan_group"].iat[0]
            cc = cand[(cand["plan"] == plan_) & (cand["metro"] == me["metro"])]
            if cc.empty:
                continue
            dist = ((np.log1p(cc["pre_cdays"]) - np.log1p(me["pre_cdays"])).abs()
                    + (np.log1p(cc["pre_kwh"]) - np.log1p(me["pre_kwh"])).abs()
                    + (ratio(cc) - ratio(me)).abs())
            if use_rec:
                dist = dist + (np.log1p(cc["rec"]) - np.log1p(me["rec"])).abs()
            best = cc.assign(dist=dist).sort_values(["dist"]).head(5)
            pairs.append(best.assign(uber_id=vid, la_id=best.index, d0=d0))
    pr = pd.concat(pairs, ignore_index=True)
    out = pr.groupby("uber_id").agg(
        n_lookalikes=("la_id", "size"), la_pre_cdays=("pre_cdays", "mean"), la_pre_kwh=("pre_kwh", "mean"),
        la_pre_revenue=("pre_rev", "mean"), la_post_cdays=("post_cdays", "mean"), la_post_kwh=("post_kwh", "mean"),
        la_post_revenue=("post_rev", "mean"), la_pre_sessions=("pre_sessions", "mean"), la_post_sessions=("post_sessions", "mean"),
        avg_dist=("dist", "mean"),
    )
    if look_back == 180:
        act = pr["active_after"] > 0
        out["la_active_share"] = act.groupby(pr["uber_id"]).mean()
        out["la_pre_kwh_act"] = pr["pre_kwh"].where(act).groupby(pr["uber_id"]).mean()
        out["la_post_kwh_act"] = pr["post_kwh"].where(act).groupby(pr["uber_id"]).mean()
    return out.reset_index().rename(columns={"uber_id": "vehicle_identifier"}), pr


def driver_trend(s, pairs):
    pr = pairs[["uber_id", "la_id", "d0"]].drop_duplicates()
    ub = pr[["uber_id", "d0"]].drop_duplicates()
    nla = pr.groupby("uber_id").size()
    rel = np.arange(-30, 31)
    grid = ub.loc[ub.index.repeat(len(rel))].assign(rel=np.tile(rel, len(ub)))
    grid["dt"] = grid["d0"] + pd.to_timedelta(grid["rel"], unit="D")
    grid = grid[grid["dt"] < TODAY]
    fu = s[s["ps"] == 1].assign(dt=lambda t: t["start_date_utc"].dt.normalize()).groupby(["vehicle_identifier", "dt"])["kwh"].sum()
    grid["uber_kwh"] = fu.reindex(pd.MultiIndex.from_arrays([grid["uber_id"], grid["dt"]])).fillna(0).to_numpy()
    la = grid.merge(pr[["uber_id", "la_id"]], on="uber_id")
    la["k"] = fu.reindex(pd.MultiIndex.from_arrays([la["la_id"], la["dt"]])).fillna(0).to_numpy()
    lk = la.groupby(["uber_id", "rel"])["k"].sum()
    grid["la_kwh"] = lk.reindex(pd.MultiIndex.from_arrays([grid["uber_id"], grid["rel"]])).to_numpy() / grid["uber_id"].map(nla).to_numpy()
    return grid.rename(columns={"uber_id": "vehicle_identifier", "rel": "rel_day"})[["vehicle_identifier", "rel_day", "uber_kwh", "la_kwh"]]


# ─────────────────────────────────────────────────────────────
# 8. Site, segment, time-of-use and plan tables
# ─────────────────────────────────────────────────────────────
def segments(s, drivers, c):
    first_at = np.minimum(s.groupby("vehicle_identifier")["start_date_utc"].min(),
                          c.set_index("customer_id")["first_seen"].reindex(s["vehicle_identifier"].unique()) + PT_TO_UTC)
    f = s[(s["start_date_utc"] >= LAUNCH - pd.Timedelta(days=90)) & (s["start_date_utc"] < TODAY + pd.Timedelta(days=1))].copy()
    fa = f["vehicle_identifier"].map(first_at)
    dtype = f["vehicle_identifier"].map(drivers.set_index("vehicle_identifier")["driver_type"])
    uber = (f["subscription_plan_group"] == "Uber") & (f["start_date_utc"] >= LAUNCH)
    f["segment"] = np.select(
        [uber & (dtype == "New"), uber & (dtype == "Existing"), uber, f["start_date_utc"] < fa + pd.Timedelta(days=30)],
        ["New Uber drivers", "Existing Uber drivers", "Uber ID.4", "New general users"],
        "Existing general users",
    )
    f["is_first"] = (f["start_date_utc"] == fa).astype(int)
    f["session_date"] = f["start_date_utc"].dt.normalize()
    return (f.groupby(["session_date", "metro", "segment"])
            .agg(sessions=("session_id", "size"), kwh=("kwh", "sum"), revenue=("session_cost", "sum"),
                 drivers=("vehicle_identifier", "nunique"), first_sessions=("is_first", "sum"))
            .reset_index())


def site_daily(s):
    f = s[(s["ps"] == 1) & (s["start_date_utc"] >= LAUNCH - pd.Timedelta(days=30)) & (s["start_date_utc"] < TODAY)].copy()
    uber = (f["subscription_plan_group"] == "Uber") & (f["start_date_utc"] >= LAUNCH)
    f["reg_kwh"], f["uber_kwh"] = np.where(uber, 0, f["kwh"]), np.where(uber, f["kwh"], 0)
    f["session_date"] = f["start_date_utc"].dt.normalize()
    return f.groupby(["session_date", "site_id", "metro"])[["reg_kwh", "uber_kwh"]].sum().reset_index()


def tou_table(s, drivers):
    dd = drivers.set_index("vehicle_identifier")
    f = s[(s["ps"] == 1) & s["vehicle_identifier"].isin(dd.index)].copy()
    f["first_uber_at"] = f["vehicle_identifier"].map(dd["first_uber_at"])
    f["driver_type"] = f["vehicle_identifier"].map(dd["driver_type"])
    f = f[(f["start_date_utc"] >= f["first_uber_at"] - pd.Timedelta(days=30)) & (f["start_date_utc"] < TODAY)]
    f["period"] = np.where(f["start_date_utc"] < f["first_uber_at"], "Before", "Since")
    hist = s.groupby("vehicle_identifier")["start_date_utc"].min() < LAUNCH
    r = s[(s["ps"] == 1) & ~s["vehicle_identifier"].isin(dd.index)
          & s["vehicle_identifier"].map(hist).fillna(False)
          & (s["start_date_utc"] >= LAUNCH - pd.Timedelta(days=30)) & (s["start_date_utc"] < TODAY)].copy()
    r["driver_type"], r["period"] = "Regular", np.where(r["start_date_utc"] < LAUNCH, "Before", "Since")
    x = pd.concat([f, r])
    x["tou"] = tou_period(x["hr"].to_numpy())
    return (x.groupby(["driver_type", "period", "metro", "tou", "hr", "wknd"])
            .agg(sessions=("session_id", "size"), kwh=("kwh", "sum"), revenue=("session_cost", "sum"), energy_cost=("energy_cost", "sum"))
            .reset_index())


def plan_tables(s, drivers):
    dd = drivers[drivers["driver_type"] == "Existing"].set_index("vehicle_identifier")["first_uber_at"]
    f = s[(s["ps"] == 1) & s["vehicle_identifier"].isin(dd.index)].copy()
    f["d"] = f["vehicle_identifier"].map(dd)
    agg = dict(sessions=("session_id", "size"), kwh=("kwh", "sum"), revenue=("session_cost", "sum"))
    out = {}
    for name, days in (("UBER_EXISTING_PLAN_MIX", 30), ("UBER_EXISTING_PLAN_MIX180", 180)):
        w = f[(f["subscription_plan_group"] != "Uber") & (f["start_date_utc"] >= f["d"] - pd.Timedelta(days=days)) & (f["start_date_utc"] < f["d"])]
        out[name] = w.groupby(["vehicle_identifier", "charge_plan"]).agg(**agg).reset_index()
    end = (f["d"].dt.normalize() + pd.Timedelta(days=30)).clip(upper=TODAY)
    w = f[(f["start_date_utc"] >= f["d"]) & (f["start_date_utc"] < end)].assign(site_type="Partner site")
    out["UBER_EXISTING_POST_PLAN"] = w.groupby(["vehicle_identifier", "charge_plan", "site_type"]).agg(**agg).reset_index()
    return out


def passplus_fees(rng, s, drivers):
    ex = drivers[drivers["driver_type"] == "Existing"]
    pp_ids = set(s.loc[(s["charge_plan"] == "Pass+") & s["vehicle_identifier"].isin(ex["vehicle_identifier"]), "vehicle_identifier"])
    months = pd.date_range("2025-06-01", AS_OF, freq="MS")
    rows = []
    for _, r in ex[ex["vehicle_identifier"].isin(pp_ids)].iterrows():
        join_m = r["first_uber_at"].to_period("M").to_timestamp()
        start = months[rng.integers(0, 3)]
        keeps = rng.random() < 0.72  # most members keep paying after joining the partner plan
        for m in months:
            if m < start:
                continue
            paying = m < join_m or keeps
            rows.append((r["vehicle_identifier"], m, PASSPLUS_FEE if paying else 0.0, int(paying)))
    return pd.DataFrame(rows, columns=["vehicle_identifier", "fee_month", "fee", "member"])


def matched_sites(s, sites, rng):
    reg = s[s["subscription_plan_group"] != "Uber"].copy()
    reg["session_date"] = reg["start_date_utc"].dt.normalize()
    daily = reg.groupby(["site_id", "session_date"]).agg(reg_kwh=("kwh", "sum"), reg_visits=("vehicle_identifier", "nunique")).reset_index()
    lo, mid = LAUNCH - pd.Timedelta(days=30), LAUNCH - pd.Timedelta(days=16)
    pre = daily[(daily["session_date"] >= lo) & (daily["session_date"] < LAUNCH)]
    feats = pre.groupby("site_id").agg(total=("reg_kwh", "sum"), days=("reg_kwh", "size"))
    feats["late"] = pre[pre["session_date"] >= mid].groupby("site_id")["reg_kwh"].sum()
    feats["late"] = feats["late"].fillna(0)
    feats["kwh_day"] = feats["total"] / 30
    feats["trend"] = np.log1p(feats["late"]) - np.log1p(feats["total"] - feats["late"])
    feats = feats[(feats["days"] >= 27) & (feats["total"] - feats["late"] > 0)]
    partner = feats[feats.index.isin(sites.loc[sites["is_partner"], "site_id"])]
    comp = feats[feats.index.isin(sites.loc[~sites["is_partner"], "site_id"])]
    w = pd.Series(0.0, index=comp.index)
    for _, p in partner.iterrows():
        dist = (np.log(comp["kwh_day"]) - np.log(p["kwh_day"])).abs() + (comp["trend"] - p["trend"]).abs()
        w[dist.nsmallest(3).index] += 1 / 3
    keep = daily["session_date"] >= LAUNCH - pd.Timedelta(days=57)
    pdaily = daily[keep & daily["site_id"].isin(partner.index)].groupby("session_date").agg(
        reg_kwh=("reg_kwh", "sum"), reg_visits=("reg_visits", "sum"), sites=("site_id", "size"))
    md = daily[keep & daily["site_id"].isin(w[w > 0].index)].copy()
    md["wt"] = md["site_id"].map(w)
    mdaily = md.assign(k=md["reg_kwh"] * md["wt"], v=md["reg_visits"] * md["wt"]).groupby("session_date").agg(
        reg_kwh=("k", "sum"), reg_visits=("v", "sum"), sites=("site_id", "size"))
    # Last year at the partner sites (shifted 364 days): same weekday pattern, a bit less charging, no partner plan
    base = pdaily[pdaily.index < LAUNCH]
    wd_mean = base.groupby(base.index.dayofweek)[["reg_kwh", "reg_visits"]].mean()
    ly_idx = pd.date_range(LAUNCH - pd.Timedelta(days=57), AS_OF, freq="D")
    ly = wd_mean.reindex(ly_idx.dayofweek).set_index(ly_idx) * rng.normal(0.86, 0.03, (len(ly_idx), 1))
    ly.loc[(ly.index.month == 11) & (ly.index.day >= 26) & (ly.index.day <= 29)] *= 0.86
    ly["sites"] = len(partner)
    out = pd.concat([pdaily.assign(grp="Partner sites"), mdaily.assign(grp="Matched sites"),
                     ly.assign(grp="Partner sites, last year")]).rename_axis("session_date").reset_index()
    return out[["session_date", "grp", "reg_kwh", "reg_visits", "sites"]]


def dormant_pool(rng, drivers):
    days = (TODAY - LAUNCH).days
    rows = []
    for metro, pool in (("Los Angeles / OC", 8600), ("SF Bay Area", 5200), ("San Diego", 3300)):
        wb_metro = int(drivers.loc[drivers["winback180"] == 1, "vehicle_identifier"].size * pool / 17100)
        for yr, rate in ((LAUNCH.year, 0.031), (LAUNCH.year - 1, 0.022)):
            p = int(pool * rng.uniform(0.94, 1.0) if yr < LAUNCH.year else pool)
            ret = int(p * rate * rng.uniform(0.92, 1.08))
            rows.append((yr, metro, days, p, ret, wb_metro if yr == LAUNCH.year else 0))
    return pd.DataFrame(rows, columns=["yr", "metro", "days", "pool", "returned", "returned_uber"])


def return_curve(rng):
    """Network benchmark: days until each driver's next charge (one charge each in a past quarter)."""
    n = 60000
    quick = rng.lognormal(np.log(9), 1.0, int(n * 0.62))
    slow = rng.lognormal(np.log(120), 0.9, int(n * 0.16))
    gaps = np.concatenate([quick, slow])
    gaps = np.ceil(gaps[gaps <= 730]).astype(int)
    counts = pd.Series(gaps).value_counts().sort_index()
    never = n - counts.sum()
    out = counts.rename_axis("days_to_next").reset_index(name="drivers")
    return pd.concat([out, pd.DataFrame({"days_to_next": [9999], "drivers": [never]})], ignore_index=True)


# ─────────────────────────────────────────────────────────────
# 9. Build everything
# ─────────────────────────────────────────────────────────────
def main(out_dir=OUT_DIR):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(SEED)
    sites = make_sites(rng)
    c = make_customers(rng, sites)
    s = simulate_sessions(rng, sites, c)
    rate, util_src = site_rates(sites, rng)
    s = add_energy_cost(s, rate)

    drivers = build_drivers(s, c)
    look30, pairs30 = lookalikes(s, drivers, 30, 15, use_rec=False)
    look180, _ = lookalikes(s, drivers, 180, 90, use_rec=True)
    occ = assign_chargers(s, sites)
    occupancy, turnover, crowding = occupancy_tables(occ)

    uber = s[(s["subscription_plan_group"] == "Uber") & (s["start_date_utc"] >= LAUNCH)].copy()
    uber["session_date"] = uber["start_date_utc"].dt.normalize()
    uber["uber_session_num"] = uber.groupby("vehicle_identifier").cumcount() + 1
    uber = uber.rename(columns={"session_cost": "revenue"})

    tables = {
        "UBER_DRIVERS": drivers,
        "UBER_SESSIONS": uber[["session_id", "start_date_utc", "session_date", "vehicle_identifier", "site_id", "site_name",
                               "city", "metro", "kwh", "revenue", "uber_session_num", "energy_cost"]],
        "UBER_SITE_SEGMENTS_DAILY": segments(s, drivers, c),
        "UBER_SITE_OCCUPANCY_DAILY": occupancy,
        "UBER_TURNOVER_DAILY": turnover,
        "UBER_CROWDING_DAILY": crowding,
        "UBER_LOOKALIKE_DRIVERS": look30,
        "UBER_LOOKALIKE180": look180,
        "UBER_DORMANT_POOL": dormant_pool(rng, drivers),
        "UBER_DRIVER_TREND": driver_trend(s, pairs30),
        "UBER_TOU": tou_table(s, drivers),
        "UBER_SITE_UTIL_RATE": rate.drop(columns="metro"),
        "UBER_SITE_UTIL_SOURCE": util_src,
        **plan_tables(s, drivers),
        "UBER_SITE_DAILY": site_daily(s),
        "UBER_RETURN_CURVE_2YR": return_curve(rng),
        "UBER_PASSPLUS_FEES": passplus_fees(rng, s, drivers),
        "UBER_MATCHED_SITES_DAILY": matched_sites(s, sites, rng),
        "UBER_REFRESH_LOG": pd.DataFrame({"finished_at": [TODAY + pd.Timedelta(hours=14, minutes=55)], "status": ["SUCCEEDED"]}),
        "UBER_SITE_METRO": sites[["site_id", "metro"]],
    }
    for name, df in tables.items():
        df.to_csv(out_dir / f"{name.lower()}.csv", index=False)
    print(f"Wrote {len(tables)} tables to {out_dir} ({len(s):,} simulated sessions, {len(drivers):,} partner drivers)")
    return tables


if __name__ == "__main__":
    main()
