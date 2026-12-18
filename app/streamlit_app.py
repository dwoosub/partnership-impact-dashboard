"""Uber Partnership Analysis: portfolio version of a production Streamlit dashboard.

Same layout, metrics and code as the live dashboard, running on synthetic tables
(data/build_tables.py). Every number is made up.

Run:  streamlit run app/streamlit_app.py
"""

import hashlib
import re
from datetime import date, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Uber Partnership Analysis", layout="wide")

TABLE_DIR = Path(__file__).resolve().parent.parent / "data" / "tables"
# Cached loaders key on this, so rebuilt tables are picked up without restarting the server
CODE_VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(TABLE_DIR.glob("*.csv")))).hexdigest()[:12]


LAUNCH_DATE = date(2025, 11, 17)
TODAY_PT = date(2025, 12, 20)  # synthetic data runs through Dec 19
BASELINE_DAYS = 30        # every "before" comparison on the dashboard uses this many days
USUAL_DAYS = 0            # existing drivers' usual charging: 30 or 180 days before joining, or 0 = the higher pace of the two
SHOW_GROUP_DEEP_DIVE = False  # section 4 "Deep dive: kWh by customer group" dropdown (hidden for now)

# Palette: categories never reuse the delta colours. Green/red are reserved for up/down deltas.
TEAL = "#2ec4b6"      # New drivers
BLUE = "#5aa2ff"      # Existing drivers (and existing-driver plan bars)
GREY = "#9aa0a6"      # Unknown (ID.4) / neutral
AMBER = "#f2a33a"     # Uber-plan price, data-progress meter, launch marker
PURPLE = "#b47cff"    # Market-lift difference line
GREEN = "#3ccf91"     # positive delta only
RED = "#ff6b6b"       # negative delta only
MUTED = "rgba(150,150,150,1)"
CARD = "background:rgba(128,128,128,0.12);border-radius:14px;"

DRIVER_TYPES = ["New", "Existing", "Unknown (ID.4)"]
DRIVER_COLORS = [TEAL, BLUE, GREY]
METRO_LABEL = {"Rest of CA": "Outside launch metros"}
ID4_NOTE = ("Drivers are tracked by vehicle identifier. Uber issues VW ID.4s a new ID every session, "
            "so ID.4s are counted as sessions, not drivers.")

st.markdown(
    """<style>
.st-key-mix_card, .st-key-cost_card, .st-key-return_card, .st-key-tou_card, .st-key-market_card, .st-key-capacity_card, .st-key-detail_card {
    background: rgba(128,128,128,0.12);
    border-radius: 14px;
    padding: 20px 24px;
}
.block-container, [data-testid="stMainBlockContainer"] {
    max-width: 1800px !important;
    margin: 0 auto;
}
</style>""",
    unsafe_allow_html=True,
)

# ── HTML helpers ─────────────────────────────────────────────
# st.markdown treats indented lines and blank lines as markdown, so every HTML
# block is collapsed to a single line before rendering.

def _one_line(s: str) -> str:
    return "".join(line.strip() for line in s.splitlines())


def render(s: str):
    st.markdown(_one_line(s), unsafe_allow_html=True)


def card_title(title, sub=""):
    sub_html = (
        f'<div style="font-size:13px;font-weight:400;color:{MUTED};margin-top:2px">{sub}</div>'
        if sub else ""
    )
    render(f'<div style="font-size:16px;font-weight:600;margin-bottom:8px">{title}{sub_html}</div>')


def note_rows(rows, top=8):
    # Grey footnote as labelled rows: bold term on the left, short plain sentence on the right
    return (f'<div style="font-size:12px;color:{MUTED};margin-top:{top}px;display:grid;grid-template-columns:max-content 1fr;'
            f'column-gap:12px;row-gap:4px;line-height:1.45">'
            + "".join(f'<b style="color:inherit">{k}</b><span>{v}</span>' for k, v in rows if v) + '</div>')


def chip(label, value, sub, color):
    return (f'<div style="{CARD}padding:12px 16px;min-width:0;border-left:4px solid {color}">'
            f'<div style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:{MUTED}">{label}</div>'
            f'<div style="font-size:26px;font-weight:700;line-height:1.15;color:{color}">{value}</div>'
            f'<div style="font-size:12px;color:{MUTED}">{sub}</div></div>')


def pill(txt, color, bg):
    return (f'<span style="padding:3px 10px;border-radius:999px;background:{bg};color:{color};'
            f'font-weight:600;font-size:13px;white-space:nowrap">{txt}</span>')


def hero(question, value, sub, visual, color="inherit"):
    # One card per decision question: question, answer, one-line context, small visual
    return f"""<div style="{CARD}padding:20px 24px;display:flex;flex-direction:column;gap:6px;min-width:0;height:100%;box-sizing:border-box">
<div style="font-size:13px;letter-spacing:.06em;text-transform:uppercase;color:{MUTED};font-weight:600">{question}</div>
<div style="font-size:46px;font-weight:700;line-height:1.05;color:{color}">{value}</div>
<div style="font-size:14px;color:{MUTED};min-height:20px">{sub}</div>
<div style="margin-top:6px">{visual}</div>
</div>"""


def driver_rows(rows):
    # Bar length = drivers (or ID.4 sessions), grey column = kWh charged
    # Optional 5th item = unit (ID.4s are sessions, not drivers)
    top = max([r[1] for r in rows] + [1])

    def row(label, n, kwh, color, unit="driver"):
        return (f'<div style="display:flex;align-items:center;gap:8px;font-size:13px;margin-bottom:4px">'
                f'<span style="width:84px;color:{MUTED}">{label}</span>'
                f'<div style="flex:1;height:10px;background:rgba(128,128,128,0.15);border-radius:5px">'
                f'<div style="width:{n / top * 100:.0f}%;height:10px;background:{color};border-radius:5px"></div></div>'
                f'<span style="width:86px;text-align:right;font-weight:600;white-space:nowrap">{n:,} {unit}{"s" if n != 1 else ""}</span>'
                f'<span style="width:72px;text-align:right;color:{MUTED};white-space:nowrap">{kwh:,.0f} kWh</span></div>')
    return "".join(row(*r) for r in rows)


def heat(v, vmax):
    # Subtle blue shading scaled to the column max
    if pd.isna(v) or not vmax:
        return ""
    return f"background-color: rgba(90,162,255,{0.08 + 0.40 * float(v) / float(vmax):.2f})"


def pct(n, d):
    return n / d * 100 if d else 0.0


def money(x):
    return f"${x:,.0f}" if abs(x) >= 100 else f"${x:,.2f}"


def rate(rev, kwh):
    return rev / kwh if kwh else None


def style_chart(c, height):
    return (
        c.properties(height=height)
        .configure(background="transparent")
        .configure_view(strokeWidth=0)
        .configure_axis(labelColor=GREY, titleColor=GREY, gridColor="rgba(128,128,128,0.15)", domain=False,
                        labelFontSize=12, titleFontSize=12)
        .configure_legend(labelColor=GREY, titleColor=GREY, orient="top", labelFontSize=12)
    )


# ── Data loaders ─────────────────────────────────────────────
# Every table is synthetic, built by data/build_tables.py with the same columns and rules as the
# production refresh. CODE_VERSION ties the cache to the table files, so a rebuild shows up at once.
def _t(name):
    return pd.read_csv(TABLE_DIR / f"{name.lower()}.csv", dtype={"site_id": str})

@st.cache_data
def load_drivers(code_version=None):
    return _t("UBER_DRIVERS")[['vehicle_identifier', 'first_uber_at', 'vehicle_make_model', 'driver_type', 'prior_plan_group', 'last_plan', 'last_before_at', 'hist_sessions', 'first_seen_at', 'pre30_sessions', 'pre30_kwh', 'pre30_revenue', 'refreshed_at', 'full_pre28', 'pre28_sessions', 'pre28_kwh', 'pre28_revenue', 'post_sessions', 'post_kwh', 'post_revenue', 'post_days', 'hist30', 'pre30o_cdays', 'pre30o_kwh', 'pre30o_revenue', 'post30_cdays', 'post30_kwh', 'post30_revenue', 'post30_days', 'pre30o_sessions', 'post30_sessions', 'day1_kwh', 'day1_revenue', 'pre_days', 'returning6m', 'is_id4', 'hist180', 'pre180_cdays', 'pre180_kwh', 'pre180_revenue', 'pre180_sessions', 'pre180_days', 'winback180']]


@st.cache_data
def load_sessions(code_version=None):
    return _t("UBER_SESSIONS")[['session_id', 'start_date_utc', 'session_date', 'vehicle_identifier', 'site_id', 'site_name', 'city', 'metro', 'kwh', 'revenue', 'uber_session_num', 'energy_cost']]


@st.cache_data
def load_segments(code_version=None):
    # Daily kWh by user group at every CA site; metro 'Rest of CA' = comparison sites 
    return _t("UBER_SITE_SEGMENTS_DAILY")[['session_date', 'metro', 'segment', 'sessions', 'kwh', 'revenue', 'drivers', 'first_sessions']]


@st.cache_data
def load_occupancy(code_version=None):
    # Full-house (every charger busy) events and minutes per site-day, partner sites vs rest of CA
    return _t("UBER_SITE_OCCUPANCY_DAILY")[['session_date', 'area', 'site_id', 'chargers', 'full_events', 'full_minutes']]


@st.cache_data
def load_turnover(code_version=None):
    # Idle time and gaps between sessions on the same charger, by arriving driver (Uber / Regular)
    return _t("UBER_TURNOVER_DAILY")[['session_date', 'area', 'who', 'sessions', 'idle_sessions', 'idle_minutes', 'gap_0_5', 'gap_5_10', 'gap_10_30', 'gap_30p']]


@st.cache_data
def load_crowding(code_version=None):
    # Sessions that took a site's last free charger, and those where a regular driver started on that charger <=5 min later
    return _t("UBER_CROWDING_DAILY")[['session_date', 'area', 'who', 'sessions', 'took_last', 'took_last_waiting', 'took_last_waiting_kwh']]


@st.cache_data
def load_lookalikes(code_version=None):
    # Per existing Uber driver: average of their 5 look-alike non-Uber customers over that driver's exact dates
    return _t("UBER_LOOKALIKE_DRIVERS")[['vehicle_identifier', 'n_lookalikes', 'la_pre_cdays', 'la_pre_kwh', 'la_pre_revenue', 'la_post_cdays', 'la_post_kwh', 'la_post_revenue', 'la_pre_sessions', 'la_post_sessions']]


@st.cache_data
def load_lookalikes180(code_version=None):
    # Same, matched and measured on the 180 days before joining (not required to be active afterwards)
    try:
        return _t("UBER_LOOKALIKE180")[['vehicle_identifier', 'n_lookalikes', 'la_pre_cdays', 'la_pre_kwh', 'la_pre_revenue', 'la_post_cdays', 'la_post_kwh', 'la_post_revenue', 'la_pre_sessions', 'la_post_sessions', 'la_active_share', 'la_pre_kwh_act', 'la_post_kwh_act']]
    except Exception:
        return pd.DataFrame(columns=["vehicle_identifier", "n_lookalikes", "la_pre_cdays", "la_pre_kwh", "la_pre_revenue",
                                     "la_post_cdays", "la_post_kwh", "la_post_revenue", "la_pre_sessions", "la_post_sessions",
                                     "la_active_share", "la_pre_kwh_act", "la_post_kwh_act"])


@st.cache_data
def load_dormant_pool(code_version=None):
    # Drivers away 180-730 days at launch (partner metros): how many came back since, vs the same dates a year earlier
    try:
        return _t("UBER_DORMANT_POOL")[['yr', 'metro', 'days', 'pool', 'returned', 'returned_uber']]
    except Exception:
        return pd.DataFrame(columns=["yr", "metro", "days", "pool", "returned", "returned_uber"])


@st.cache_data
def load_trend(code_version=None):
    # Each existing Uber driver lined up on their first Uber day (day 0): their kWh and their similar customers' average
    return _t("UBER_DRIVER_TREND")[['vehicle_identifier', 'rel_day', 'uber_kwh', 'la_kwh']]


@st.cache_data
def load_tou(code_version=None):
    # Share of Uber drivers' charging by time-of-use period: existing drivers 30 days before joining vs since; new since
    return _t("UBER_TOU")[['driver_type', 'period', 'metro', 'tou', 'hr', 'wknd', 'sessions', 'kwh', 'revenue', 'energy_cost']]


@st.cache_data
def load_site_rates(code_version=None):
    # the utility rate file's utility energy cost ($/kWh) per partner site, by season, Pacific hour and weekday/weekend (static table)
    try:
        return _t("UBER_SITE_UTIL_RATE")[['site_id', 'utility', 'season', 'hr', 'wknd', 'window', 'rate']]
    except Exception:
        return pd.DataFrame(columns=["site_id", "utility", "season", "hr", "wknd", "window", "rate"])


@st.cache_data
def load_util_source(code_version=None):
    # the utility rate file's per-site file as received, for the rates dropdown
    try:
        return _t("UBER_SITE_UTIL_SOURCE")[['site_id', 'pilot_city', 'utility_name', 'winter_on_peak', 'winter_mid_peak', 'winter_off_peak', 'winter_on_peak_price', 'winter_mid_peak_price', 'winter_off_peak_price', 'summer_on_peak', 'summer_mid_peak', 'summer_off_peak', 'summer_on_peak_price', 'summer_mid_peak_price', 'summer_off_peak_price']]
    except Exception:
        return pd.DataFrame()


@st.cache_data
def load_plan_mix(code_version=None):
    # Existing drivers' charging in the 30 days before joining, by the plan on each charge (ride-hail fleet plans split out)
    try:
        return _t("UBER_EXISTING_PLAN_MIX")[['vehicle_identifier', 'charge_plan', 'sessions', 'kwh', 'revenue']]
    except Exception:
        return pd.DataFrame(columns=["vehicle_identifier", "charge_plan", "sessions", "kwh", "revenue"])


@st.cache_data
def load_plan_mix180(code_version=None):
    # Same plan split over the 180 days before joining
    try:
        return _t("UBER_EXISTING_PLAN_MIX180")[['vehicle_identifier', 'charge_plan', 'sessions', 'kwh', 'revenue']]
    except Exception:
        return pd.DataFrame(columns=["vehicle_identifier", "charge_plan", "sessions", "kwh", "revenue"])


@st.cache_data
def load_post_plan(code_version=None):
    # Existing drivers' charging since joining (post30 window), by plan and partner vs other site
    try:
        return _t("UBER_EXISTING_POST_PLAN")[['vehicle_identifier', 'charge_plan', 'site_type', 'sessions', 'kwh', 'revenue']]
    except Exception:
        return pd.DataFrame(columns=["vehicle_identifier", "charge_plan", "site_type", "sessions", "kwh", "revenue"])


@st.cache_data
def load_site_daily(code_version=None):
    # Partner sites by day: regular customers' kWh and Uber-plan kWh (drive-away check)
    try:
        return _t("UBER_SITE_DAILY")[['session_date', 'site_id', 'metro', 'reg_kwh', 'uber_kwh']]
    except Exception:
        return pd.DataFrame(columns=["session_date", "site_id", "metro", "reg_kwh", "uber_kwh"])


@st.cache_data
def load_return_curve(code_version=None):
    # Network benchmark (static): days until CA drivers' next network charge (any US station, up to 730 days),
    # one charge each in Jan-Mar 2024; 9999 = no charge within 730 days
    try:
        return _t("UBER_RETURN_CURVE_2YR")[['days_to_next', 'drivers']]
    except Exception:
        return pd.DataFrame(columns=["days_to_next", "drivers"])


@st.cache_data
def load_pp_fees(code_version=None):
    # Pass+ membership fees by month for existing Uber drivers
    try:
        return _t("UBER_PASSPLUS_FEES")[['vehicle_identifier', 'fee_month', 'fee', 'member']]
    except Exception:
        return pd.DataFrame(columns=["vehicle_identifier", "fee_month", "fee", "member"])


@st.cache_data
def load_matched(code_version=None):
    # Daily regular-customer kWh: partner sites, their matched non-partner sites, and partner sites last year (+364 days)
    return _t("UBER_MATCHED_SITES_DAILY")[['session_date', 'grp', 'reg_kwh', 'reg_visits', 'sites']]


@st.cache_data
def load_last_refresh(code_version=None):
    return _t("UBER_REFRESH_LOG").query("status == 'SUCCEEDED'")[["finished_at"]].max().to_frame().T


@st.cache_data
def load_sites(code_version=None):
    # In-scope = sites on the official Uber partner list ,
    return _t("UBER_SITE_METRO").query("metro != 'Rest of CA'")[["site_id", "metro"]]


def clear_cache():
    load_drivers.clear()
    load_sessions.clear()
    load_segments.clear()
    load_occupancy.clear()
    load_turnover.clear()
    load_crowding.clear()
    load_lookalikes.clear()
    load_matched.clear()
    load_plan_mix.clear()
    load_pp_fees.clear()
    load_post_plan.clear()
    load_site_daily.clear()
    load_return_curve.clear()
    load_site_rates.clear()
    load_util_source.clear()
    load_tou.clear()
    load_trend.clear()
    load_sites.clear()
    load_last_refresh.clear()


def reset_filters():
    for k, v in st.session_state.get("_filter_defaults", {}).items():
        st.session_state[k] = list(v) if isinstance(v, list) else v


# ── Header (static, renders before data) ─────────────────────
render(f"""<div style="font-size:13px;letter-spacing:.1em;text-transform:uppercase;color:{MUTED}">Partnerships</div>
<div style="font-size:34px;font-weight:700;line-height:1.15">Uber Partnership Analysis</div>
<div style="font-size:14px;color:{MUTED};margin-top:4px">Exclusive in-app station placement for Uber drivers &middot; launched {LAUNCH_DATE:%b %d, %Y} &middot; Los Angeles / OC, SF Bay Area, San Diego</div>
<div style="font-size:12px;color:{AMBER};margin-top:6px">Portfolio demo &middot; every number on this page is synthetic and does not reflect the actual performance of Uber or any charging network.</div>""")

with st.spinner("Loading Uber data..."):
    drivers = load_drivers(CODE_VERSION)
    sessions = load_sessions(CODE_VERSION)
    segs = load_segments(CODE_VERSION)
    occ = load_occupancy(CODE_VERSION)
    turn = load_turnover(CODE_VERSION)
    crowd = load_crowding(CODE_VERSION)
    look = load_lookalikes(CODE_VERSION)
    look180 = load_lookalikes180(CODE_VERSION)
    dormant = load_dormant_pool(CODE_VERSION)
    matched = load_matched(CODE_VERSION)
    tou = load_tou(CODE_VERSION)
    plan_mix = load_plan_mix(CODE_VERSION)
    plan_mix180 = load_plan_mix180(CODE_VERSION)
    pp_fees = load_pp_fees(CODE_VERSION)
    post_plan = load_post_plan(CODE_VERSION)
    site_daily = load_site_daily(CODE_VERSION)
    ret_curve = load_return_curve(CODE_VERSION)
    site_rates = load_site_rates(CODE_VERSION)
    util_src = load_util_source(CODE_VERSION)
    trend = load_trend(CODE_VERSION)
    sites = load_sites(CODE_VERSION)
    refreshed = pd.to_datetime(load_last_refresh(CODE_VERSION).iloc[0, 0], utc=True)

for df in (drivers, sessions, sites, segs, occ, turn, crowd, look, look180, dormant, matched, tou, trend, plan_mix, plan_mix180,
           pp_fees, post_plan, site_rates, util_src, site_daily, ret_curve):
    df.columns = [c.lower() for c in df.columns]
sessions["session_date"] = pd.to_datetime(sessions["session_date"]).dt.date
# Every number on the page stops at the last full day of data
sessions = sessions[sessions["session_date"] < TODAY_PT]
for c in ("kwh", "revenue"):
    sessions[c] = sessions[c].astype(float)
for c in ("pre30_kwh", "pre30_revenue", "pre28_kwh", "pre28_revenue", "post_kwh", "post_revenue",
          "pre30o_cdays", "pre30o_kwh", "pre30o_revenue", "post30_cdays", "post30_kwh", "post30_revenue", "post30_days",
          "pre30o_sessions", "post30_sessions", "day1_kwh", "day1_revenue", "pre_days", "returning6m",
          "hist180", "pre180_cdays", "pre180_kwh", "pre180_revenue", "pre180_sessions", "pre180_days", "winback180"):
    drivers[c] = drivers[c].astype(float)
# Usual-charging look-back: for drivers using 180 days, the "pre30o_*" columns (and look-alikes, plan mix) hold the
# 180 days before joining instead of 30. Drivers with no charge in those 180 days are winbacks (usual = 0).
# USUAL_DAYS = 0: each driver gets whichever window shows the higher kWh pace (catches both infrequent chargers and
# drivers who were ramping up before joining). pre_win = days in that driver's look-back (fewer if newer to the network);
# la_win = their look-alikes' look-back (30 or 180).
drivers["pre_win"], drivers["la_win"] = 30.0, 30.0
if USUAL_DAYS in (0, 180):
    _use = (drivers["pre180_kwh"] / drivers["pre180_days"].clip(lower=1) > drivers["pre30o_kwh"] / drivers["pre_days"].clip(lower=1)
            if USUAL_DAYS == 0 else pd.Series(True, index=drivers.index))
    for a_, b_ in (("pre30o_cdays", "pre180_cdays"), ("pre30o_kwh", "pre180_kwh"), ("pre30o_revenue", "pre180_revenue"),
                   ("pre30o_sessions", "pre180_sessions"), ("pre_days", "pre180_days")):
        drivers.loc[_use, a_] = drivers.loc[_use, b_]
    drivers.loc[_use, "pre_win"] = drivers.loc[_use, "pre180_days"].clip(lower=1)
    drivers.loc[_use, "la_win"] = 180.0
    _ids180 = set(drivers.loc[_use, "vehicle_identifier"])
    # 180-day look-alikes: those who were active after, the same rule as the 30-day look-alikes
    _l180 = look180.assign(la_pre_kwh=look180["la_pre_kwh_act"], la_post_kwh=look180["la_post_kwh_act"])
    look = pd.concat([look[~look["vehicle_identifier"].isin(_ids180)], _l180[_l180["vehicle_identifier"].isin(_ids180)]])
    plan_mix = pd.concat([plan_mix[~plan_mix["vehicle_identifier"].isin(_ids180)],
                          plan_mix180[plan_mix180["vehicle_identifier"].isin(_ids180)]])
drivers["prior_plan_group"] = drivers["prior_plan_group"].fillna("Unknown")


def vehicle_make(vmm):
    # "Kia Niro | VW ID.4" = the car's ID maps to several models; one brand -> that brand, several -> Multiple
    if not isinstance(vmm, str) or not vmm.strip():
        return "Unknown"
    makes = {part.strip().split(" ")[0] for part in vmm.split("|") if part.strip()}
    return makes.pop() if len(makes) == 1 else "Multiple"


drivers["vehicle_make"] = drivers["vehicle_make_model"].map(vehicle_make)
drivers["vehicle_model"] = drivers["vehicle_make_model"].fillna("Unknown")

# ── Sidebar filters ──────────────────────────────────────────
metros = sorted(sessions["metro"].dropna().unique().tolist(), key=lambda m: (m == "Rest of CA", m))
plans = (drivers.loc[drivers["driver_type"] == "Existing", "prior_plan_group"]
         .value_counts().index.tolist())
mk_counts = drivers["vehicle_make"].value_counts()
makes = ([m for m in mk_counts.index if m not in ("Multiple", "Unknown")]
         + [m for m in ("Multiple", "Unknown") if m in mk_counts.index])
max_d = TODAY_PT - timedelta(days=1)
defaults = {"f_metros": metros, "f_makes": makes, "f_id4": False}
st.session_state["_filter_defaults"] = defaults
for k, v in defaults.items():
    st.session_state.setdefault(k, list(v) if isinstance(v, list) else v)
# Keep multiselects in step with the data: drop options that disappeared, add ones that are new since the last run
for k_, opts in (("f_makes", makes), ("f_metros", metros)):
    seen = st.session_state.get(f"_seen_{k_}", list(opts))
    st.session_state[k_] = [m for m in st.session_state[k_] if m in opts] + [m for m in opts if m not in seen]
    st.session_state[f"_seen_{k_}"] = list(opts)

with st.sidebar:
    c1, c2 = st.columns(2)
    c1.button("Reset", on_click=reset_filters, icon=":material/restart_alt:", width="stretch")
    c2.button("Refresh", on_click=clear_cache, icon=":material/refresh:", width="stretch",
              help="Reload the tables (they are rebuilt daily)")

    # Always since launch (the date range filter was removed Dec 2)
    d_start, d_end = LAUNCH_DATE, max_d

    sel_metros = st.multiselect("Metro", metros, key="f_metros", format_func=lambda m: METRO_LABEL.get(m, m))
    st.caption("The metro filter also applies to the Uber-sites section (Uber drivers vs regular customers).")
    sel_makes = st.multiselect("Vehicle make", makes, key="f_makes")
    no_id4 = False  # rotating-ID vehicles exist only in production data

# ── Filtered data ────────────────────────────────────────────
s = sessions[sessions["metro"].isin(sel_metros) & sessions["session_date"].between(d_start, d_end)]
s = s.merge(drivers[["vehicle_identifier", "driver_type", "prior_plan_group", "vehicle_make", "vehicle_model", "is_id4"]],
            on="vehicle_identifier", how="left")
s["driver_type"] = s["driver_type"].fillna("New")
s["vehicle_make"] = s["vehicle_make"].fillna("Unknown")
s["vehicle_model"] = s["vehicle_model"].fillna("Unknown")
s = s[s["vehicle_make"].isin(sel_makes)]
if no_id4:
    s = s[s["is_id4"].fillna(0).astype(int) != 1]
d = drivers[drivers["vehicle_identifier"].isin(s["vehicle_identifier"])]

data_through = sessions["session_date"].max()
fresh = "No successful refresh logged yet" if pd.isna(refreshed) else f"tables rebuilt {refreshed:%b %d, %H:%M} UTC"
render(f"""<div style="display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin:10px 0 6px;font-size:13px;color:{MUTED}">
{pill(f"Early data &middot; {(data_through - LAUNCH_DATE).days + 1} days &middot; {int(d['driver_type'].isin(['New', 'Existing']).sum()):,} drivers", AMBER, "rgba(242,163,58,0.16)")}
<span>Data through <b>{data_through:%b %d, %Y}</b> &middot; {fresh}</span></div>""")
if False:  # stale-data warning is for the live refresh; the synthetic tables are fixed
    st.warning("Data may be stale: the daily refresh hasn't succeeded in over 36 hours.", icon=":material/schedule:")

n_sess = len(s)
if n_sess == 0:
    st.info("No Uber Access Plan sessions in the selected filters yet.")
    st.stop()

# ── Metrics ──────────────────────────────────────────────────
# Today is still filling in, so day-by-day views stop at yesterday (Pacific)
last_full_day = min(data_through, TODAY_PT - timedelta(days=1))

n_drv = len(d)
counts = d["driver_type"].value_counts()
n_new, n_exist, n_unk = (int(counts.get(t, 0)) for t in DRIVER_TYPES)
known = n_new + n_exist
kwh, rev = s["kwh"].sum(), s["revenue"].sum()
uber_rate = rate(rev, kwh) or 0
scope_sites = sites[sites["metro"].isin(sel_metros)]["site_id"].astype(str)
n_scope = scope_sites.nunique()
n_active_sites = s.loc[s["site_id"].astype(str).isin(scope_sites), "site_id"].nunique()

# Net partnership revenue: everything new drivers spend is incremental; existing drivers
# cost us the gap between their pre-launch $/kWh and the Uber rate on the kWh they've charged.
ex_ids = d.loc[d["driver_type"] == "Existing", "vehicle_identifier"]
ex_base = d[d["vehicle_identifier"].isin(ex_ids)]
ex_s = s[s["vehicle_identifier"].isin(ex_ids)]
SUB_PLANS = []  # plans to leave out of the $/kWh comparison (none: Unlimited is priced at what members actually paid, about $0)
ex_priced = ex_base[~ex_base["prior_plan_group"].isin(SUB_PLANS)]
ex_s_priced = ex_s[~ex_s["prior_plan_group"].isin(SUB_PLANS)]
pre_rate = rate(ex_priced["pre30_revenue"].sum(), ex_priced["pre30_kwh"].sum())
ex_rate = rate(ex_s_priced["revenue"].sum(), ex_s_priced["kwh"].sum())
# Discount per prior plan: each group's own pre-launch $/kWh minus its Uber $/kWh, times its Uber kWh.
# The headline is the sum, so the cost table below adds up to it. Plans with no pre-launch kWh add nothing.
plan_tbl = ex_base.groupby("prior_plan_group").agg(
    drivers=("vehicle_identifier", "nunique"), pre_rev=("pre30_revenue", "sum"), pre_kwh=("pre30_kwh", "sum")
).join(ex_s.groupby("prior_plan_group").agg(u_rev=("revenue", "sum"), u_kwh=("kwh", "sum"))).fillna(0)
plan_tbl["before"] = [rate(r, k) for r, k in zip(plan_tbl.pre_rev, plan_tbl.pre_kwh)]
plan_tbl["after"] = [rate(r, k) for r, k in zip(plan_tbl.u_rev, plan_tbl.u_kwh)]
plan_tbl["discount"] = [(b - a) * k if pd.notna(b) and pd.notna(a) and plan not in SUB_PLANS else float("nan")
                        for plan, b, a, k in zip(plan_tbl.index, plan_tbl.before, plan_tbl.after, plan_tbl.u_kwh)]
plan_tbl = plan_tbl.sort_values("discount", ascending=False, na_position="last")
given_up = max(plan_tbl["discount"].sum(), 0.0)  # NaN (no pre-launch price) is skipped
# Vehicles whose ID rotates every charge would count as New drivers, one per car, since we can't
# check their network history to confirm they're really new
IS_NEW = s["driver_type"].isin(["New", "Unknown (ID.4)"])
new_rev = s.loc[IS_NEW, "revenue"].sum()
n_id4 = int(((d["driver_type"] == "New") & (d["is_id4"].fillna(0).astype(int) == 1)).sum())
ID4_CARD_NOTE = (f"New includes {n_id4} rotating-ID drivers, counted once per car. Their account ID changes with every charge, "
                 "so they can't be accurately identified or confirmed as new to the network." if n_id4 else "")

new_share = pct(n_new, known)  # ID.4 drivers are in n_new (one per car)
# Winbacks = existing drivers with no network charge in the 180 days before joining (same rule as the cost table)
n_ret = int(d.loc[d["driver_type"] == "Existing", "winback180"].fillna(0).astype(float).sum())

# Uber partner sites: Uber drivers vs regular (general) customers, and regulars vs their own 30 days before launch.
# "New" regular = within 28 days of their first-ever network session (same rule before and after launch).
GEN_SEGS = ["Existing general users", "New general users"]
UBER_SEGS = ["New Uber drivers", "Existing Uber drivers", "Uber ID.4"]
ALL_SEGS = ["Existing general users", "New general users", "Existing Uber drivers", "New Uber drivers", "Uber ID.4"]
SEG_COLORS = {"New Uber drivers": TEAL, "Existing Uber drivers": BLUE, "Uber ID.4": GREY,
              "New general users": "#f4845f", "Existing general users": "#e9c46a"}  # Uber = cool, regular = warm; same in cards + charts
SEG_LABEL = {"New Uber drivers": "New Uber drivers", "Existing Uber drivers": "Existing Uber drivers", "Uber ID.4": "New Uber drivers · ID.4 charges",
             "New general users": "Regular customers in their first 30 days (not on Uber)",
             "Existing general users": "Regular customers on the network 30+ days (not on Uber)"}
launch_ts = pd.Timestamp(LAUNCH_DATE)
segs["session_date"] = pd.to_datetime(segs["session_date"])
for c in ("kwh", "revenue"):
    segs[c] = segs[c].astype(float)
# Exclude-ID.4 toggle: the site and time-of-day tables are summed in the refresh, with Uber ID.4s inside the
# "New Uber drivers" / "New" rows. Take their Uber charges back out here, from the session list, so those sections match.
def _minus(base, sub, keys, cols):
    out = base.merge(sub[keys + cols], on=keys, how="left", suffixes=("", "_id4"))
    for c in cols:
        out[c] = (out[c].astype(float) - out[c + "_id4"].fillna(0).astype(float)).clip(lower=0)
    return out[base.columns]


if no_id4:
    _id4 = sessions.merge(drivers[["vehicle_identifier", "is_id4"]], on="vehicle_identifier", how="left")
    _id4 = _id4[_id4["is_id4"].fillna(0).astype(int) == 1].copy()
    _id4["session_date"] = pd.to_datetime(_id4["session_date"])
    _id4["segment"] = "New Uber drivers"
    _seg_sub = (_id4.groupby(["session_date", "metro", "segment"])
                .agg(sessions=("session_id", "size"), kwh=("kwh", "sum"), revenue=("revenue", "sum"),
                     drivers=("vehicle_identifier", "nunique"), first_sessions=("uber_session_num", lambda x: int((x == 1).sum())))
                .reset_index())
    segs = _minus(segs, _seg_sub, ["session_date", "metro", "segment"], ["sessions", "kwh", "revenue", "drivers", "first_sessions"])
    _ts = pd.to_datetime(_id4["start_date_utc"], format="ISO8601")
    _ts = _ts.dt.tz_localize("UTC") if _ts.dt.tz is None else _ts
    _hr = _ts.dt.tz_convert("America/Los_Angeles").dt.hour
    _id4["tou"] = ["Overnight" if h < 8 else "Daytime" if h < 14 else "Peak" if h < 22 else "Late evening" for h in _hr]
    _id4["hr"] = _hr.values
    _id4["wknd"] = (_ts.dt.tz_convert("America/Los_Angeles").dt.dayofweek >= 5).astype(int).values
    _id4["driver_type"], _id4["period"] = "New", "Since"
    _tk = ["driver_type", "period", "metro", "tou"] + (["hr", "wknd"] if "hr" in tou.columns else [])
    for c_ in _tk[4:]:
        tou[c_] = tou[c_].astype(int)
    _id4["energy_cost"] = _id4["energy_cost"].astype(float) if "energy_cost" in _id4.columns else 0.0
    _tou_sub = _id4.groupby(_tk).agg(sessions=("session_id", "size"), kwh=("kwh", "sum"), revenue=("revenue", "sum"),
                                     energy_cost=("energy_cost", "sum")).reset_index()
    tou = _minus(tou, _tou_sub, _tk, ["sessions", "kwh", "revenue"] + (["energy_cost"] if "energy_cost" in tou.columns else []))
# The newest day in the table is partial (data lands with a lag), so leave it out
segs = segs[segs["session_date"] < segs["session_date"].max()] if len(segs) else segs
sg = segs[segs["metro"].isin(sel_metros) & (segs["metro"] != "Rest of CA")]   # partner sites (metro filter applies)
sg_rest = segs[segs["metro"] == "Rest of CA"]                                  # comparison: every other CA site
piv = lambda df, col: df.pivot_table(index="session_date", columns="segment", values=col, aggfunc="sum", fill_value=0).reindex(columns=ALL_SEGS, fill_value=0)
daily_seg, drv_seg, rev_seg, first_seg = (piv(sg, c) for c in ("kwh", "drivers", "revenue", "first_sessions"))
rest_seg = piv(sg_rest, "kwh")
is_pre = lambda ix: (ix < launch_ts) & (ix >= launch_ts - pd.Timedelta(days=BASELINE_DAYS))
pre_ix, post_ix = daily_seg.index[is_pre(daily_seg.index)], daily_seg.index[daily_seg.index >= launch_ts]
post_days = len(post_ix)
gen_daily = daily_seg[GEN_SEGS].sum(axis=1)
base_gen = gen_daily.loc[pre_ix].mean() if len(pre_ix) else float("nan")
gen_day = gen_daily.loc[post_ix].mean() if post_days else float("nan")
uber_day = daily_seg.loc[post_ix, UBER_SEGS].sum(axis=1).mean() if post_days else float("nan")
chg = lambda v, b: (v / b - 1) * 100 if b and not pd.isna(v) and not pd.isna(b) else float("nan")
gen_chg = chg(gen_day, base_gen)
uber_kwh_share = pct(uber_day, gen_day + uber_day) if post_days else 0.0
# Same regular-customer change at every other CA site: if both move together it's season, not Uber
rest_gen = rest_seg[GEN_SEGS].sum(axis=1)
rest_pre_ix, rest_post_ix = rest_gen.index[is_pre(rest_gen.index)], rest_gen.index[rest_gen.index >= launch_ts]
rest_chg = chg(rest_gen.loc[rest_post_ix].mean() if len(rest_post_ix) else float("nan"),
               rest_gen.loc[rest_pre_ix].mean() if len(rest_pre_ix) else float("nan"))
did = gen_chg  # rest-of-CA comparison is off for now: crowding out = partner-site regulars vs their own 30 days before launch

# Utility energy cost per kWh by metro and time window (Pacific time), from the utility rate file (illustrative values).
# (label, hours, Oct–May $/kWh, Jun–Sep weekday $/kWh, Jun–Sep weekend $/kWh). Energy only. Costs now come from each
# site's own rate (via energy_cost); this table only sets the main utility's windows for the TOU chart.
UTIL_TOU = {
    "Los Angeles / OC": {"peak": ("4–9pm", range(16, 21), 0.30, 0.91, 0.64),
                         "low": ("8am–4pm", range(8, 16), 0.12, 0.20, 0.20),
                         "other": ("9pm–8am", None, 0.19, 0.19, 0.19)},
    "SF Bay Area":      {"peak": ("4–9pm", range(16, 21), 0.39, 0.39, 0.39),
                         "low": ("9am–2pm", range(9, 14), 0.17, 0.17, 0.17),
                         "other": ("all other hours", None, 0.23, 0.23, 0.23)},
    "San Diego":        {"peak": ("4–9pm", range(16, 21), 0.38, 0.38, 0.38),
                         "low": ("12–6am, 10am–2pm", [*range(0, 6), *range(10, 14)], 0.20, 0.20, 0.20),
                         "other": ("all other hours", None, 0.26, 0.26, 0.26)},
}
UTIL_ROWS = [("peak", "4–9pm", "highest cost"), ("low", "Lowest-cost hours", ""), ("other", "All other hours", "")]  # (key, name, tag)
METRO_SHORT = {"Los Angeles / OC": "LA", "SF Bay Area": "SF", "San Diego": "SD"}
MAIN_UTIL = {"Los Angeles / OC": "Southern California Edison", "SF Bay Area": "Pacific Gas & Electric", "San Diego": "San Diego Gas & Electric"}


def util_window(metro, hr):
    w = UTIL_TOU.get(metro)
    if not w:
        return None
    return "peak" if hr in w["peak"][1] else "low" if hr in w["low"][1] else "other"


# ── Program success = new-driver money − subsidy + incremental charging ──
# Existing drivers, each vs themselves: 30 calendar days before their first Uber charge vs up to 30 days after (through
# yesterday). Per calendar day, so charging more often counts. Eligible: 30+ days of network history, 7+ days on the plan.
# The after window starts on the first Uber charge: that charge counts, since Uber brought it to the network.
# Look-alikes are measured from the same date.
exw = ex_base[(ex_base["hist30"] == 1) & (ex_base["post_days"] >= 7)].merge(look, on="vehicle_identifier", how="left")
for c_ in ("la_pre_cdays", "la_pre_kwh", "la_pre_revenue", "la_post_cdays", "la_post_kwh", "la_post_revenue",
           "la_pre_sessions", "la_post_sessions"):
    exw[c_] = exw[c_].astype(float)
exw["days"] = exw["post30_days"].clip(lower=1)
own_rate = (exw["pre30o_revenue"] / exw["pre30o_kwh"].where(exw["pre30o_kwh"] > 0)).fillna(pre_rate or 0)
exp_kwh = exw["pre30o_kwh"] / exw["pre_win"] * exw["days"]                    # same number of days at their old pace
raw_extra = exw["post30_kwh"] - exp_kwh
# Look-alikes: what similar non-Uber customers did over the same dates (seasonality + network trend + "anyway" growth).
# Used as a % change, so it scales to each Uber driver's own size: expected = old pace × (1 + look-alikes' % change).
# Winbacks (no charging in their look-back) have no look-alikes and stay unadjusted (0%).
has_la = exw["la_pre_kwh"].notna() & (exw["la_pre_kwh"] > 0)
la_exp = exw["la_pre_kwh"] / exw["la_win"] * exw["days"]
la_pct = (exw["la_post_kwh"] / la_exp.where(has_la) - 1).clip(-1, 2).fillna(0)   # cap noisy matches at +200%
la_extra = exp_kwh * la_pct
# New $/kWh = what each driver actually paid per kWh since joining (all their network charging, any plan)
new_rate = (exw["post30_revenue"] / exw["post30_kwh"].where(exw["post30_kwh"] > 0)).fillna(own_rate)
adj_exp = exp_kwh + la_extra                                        # kWh they'd have bought anyway (season-adjusted)


# One rule for existing drivers: 30 days before joining vs 30 days after, counted once their 30 days are complete.
# Final mode starts when 100+ existing drivers (and 30%+ of them) have their 30 days; until then = Early estimate.
MATURE_MIN_N, MATURE_MIN_SHARE = 100, 0.30
ex_done = ex_base["post30_days"] >= BASELINE_DAYS
n_done, n_ex_money = int(ex_done.sum()), len(ex_base)
final_mode = n_done >= MATURE_MIN_N and n_done / max(n_ex_money, 1) >= MATURE_MIN_SHARE
first_final = LAUNCH_DATE + timedelta(days=BASELINE_DAYS)


def money_rows(df):
    # Per driver. Cost = discount on the kWh they'd have bought anyway; extra = everything above that, at what they pay now.
    # Old pace = kWh in their look-back (30 days, or 180 if that pace was higher) ÷ the days they actually had,
    # season-adjusted by their look-alikes. incremental − subsidy = actual revenue − expected revenue at the old price.
    df = df.merge(look, on="vehicle_identifier", how="left")
    days = df["post30_days"].clip(lower=1)
    own = (df["pre30o_revenue"] / df["pre30o_kwh"].where(df["pre30o_kwh"] > 0)).fillna(pre_rate or 0)
    exp_ = df["pre30o_kwh"] / df["pre_days"].clip(lower=1) * days
    lp, lq = df["la_pre_kwh"].astype(float), df["la_post_kwh"].astype(float)
    has_ = lp.notna() & (lp > 0)
    pct_ = (lq / (lp / df["la_win"] * days).where(has_) - 1).clip(-1, 2).fillna(0)
    anyway = exp_ * (1 + pct_)
    new_ = (df["post30_revenue"] / df["post30_kwh"].where(df["post30_kwh"] > 0)).fillna(own)
    # Early estimate: extra is credited after a week on the plan (shorter windows are mostly timing)
    extra = (df["post30_kwh"] - anyway).where(df["post_days"] >= 7, 0)
    return df.assign(anyway=anyway, own=own, new_=new_, cost=anyway * (own - new_), extra=extra, incr=extra * new_)


def money_terms(df):
    t_ = money_rows(df)
    return t_["cost"].sum(), t_["incr"].sum(), t_["extra"].sum()


# Final: only drivers with their full 30 days. Early estimate: cost for everyone, extra after 7 days.
ex_money = ex_base[ex_done] if final_mode else ex_base
ex_subsidy, ex_incr, ex_extra_kwh = money_terms(ex_money)
# Real cost by prior plan (same drivers and calculation as Program success, so the rows add up to it)
# Rates are weighted by the kWh they'd buy anyway, so kWh × (before − now) = cost exactly on every row
_mr = money_rows(ex_money).assign(w_own=lambda x: x["anyway"] * x["own"], w_new=lambda x: x["anyway"] * x["new_"])
# Cost by plan charged on: each driver's usual charging is split across the plans they used in their look-back before
# joining, in proportion to their kWh on each. A driver who used two plans counts in both rows; totals count them once.
NO_PRE = "Winbacks"
_pm = plan_mix.copy()
for c_ in ("kwh", "revenue", "sessions"):
    _pm[c_] = _pm[c_].astype(float)
_pm = _pm[_pm["vehicle_identifier"].isin(_mr["vehicle_identifier"]) & (_pm["kwh"] > 0)]
_pm["tot_k"] = _pm.groupby("vehicle_identifier")["kwh"].transform("sum")
_pm = _pm.merge(_mr[["vehicle_identifier", "anyway", "new_", "post30_revenue"]], on="vehicle_identifier")
_pm["share"] = _pm["kwh"] / _pm["tot_k"]
_pm = _pm.assign(anyway_p=_pm["anyway"] * _pm["share"], w_own=_pm["anyway"] * _pm["revenue"] / _pm["tot_k"],
                 w_new=_pm["anyway"] * _pm["share"] * _pm["new_"], rev_with=_pm["post30_revenue"] * _pm["share"])
_np = _mr[~_mr["vehicle_identifier"].isin(_pm["vehicle_identifier"])]   # no plan mix: winbacks
_np = pd.DataFrame({"vehicle_identifier": _np["vehicle_identifier"], "charge_plan": NO_PRE, "anyway_p": _np["anyway"],
                    "w_own": _np["w_own"], "w_new": _np["w_new"], "rev_with": _np["post30_revenue"]})
_split = pd.concat([_pm[["vehicle_identifier", "charge_plan", "anyway_p", "w_own", "w_new", "rev_with"]], _np])
cost_by_plan = _split.groupby("charge_plan").agg(drivers=("vehicle_identifier", "nunique"), anyway=("anyway_p", "sum"),
                                                w_own=("w_own", "sum"), w_new=("w_new", "sum"), rev_with=("rev_with", "sum"))
cost_by_plan.loc["Total"] = cost_by_plan.sum()
cost_by_plan.loc["Total", "drivers"] = len(_mr)                        # each driver once
cost_by_plan["cost"] = cost_by_plan["w_own"] - cost_by_plan["w_new"]
cost_by_plan["rev_without"] = cost_by_plan["w_own"]
cost_by_plan["before"] = cost_by_plan["w_own"] / cost_by_plan["anyway"].where(cost_by_plan["anyway"] > 0)
cost_by_plan["after"] = cost_by_plan["w_new"] / cost_by_plan["anyway"].where(cost_by_plan["anyway"] > 0)
# Winbacks (no charging in the 180 days before joining): by their last plan before joining
_rt = _mr.loc[~_mr["vehicle_identifier"].isin(_pm["vehicle_identifier"]), ["vehicle_identifier", "post30_revenue", "first_uber_at"]]
_rt = _rt.merge(drivers[["vehicle_identifier", "last_plan", "last_before_at"]], on="vehicle_identifier", how="left")
ret_plan = (_rt.assign(last_plan=_rt["last_plan"].fillna("Unknown"))
            .groupby("last_plan").agg(drivers=("vehicle_identifier", "nunique"), rev_with=("post30_revenue", "sum"))
            .sort_values("drivers", ascending=False))

# Pass+ drivers = the cost table's Pass+ row (charged on Pass+ in their look-back) + winbacks whose last plan was Pass+
PP_DRIVERS = (set(_pm.loc[_pm["charge_plan"] == "Pass+", "vehicle_identifier"])
              | set(_rt.loc[_rt["last_plan"] == "Pass+", "vehicle_identifier"]))


def passplus_fees(df):
    # Only Pass+ drivers (PP_DRIVERS). Paying when they joined = fee in their join month or the month before.
    # Fee per driver over their days on the plan = that monthly fee x days / 30.
    # Conservative: With Uber counts it only if a fee was actually charged in a month AFTER their join month (a join-month
    # fee may predate joining). The PASSPLUS_MEMBER flag is not used: it never turns off, so it can't show cancellations.
    out = pd.DataFrame({"vehicle_identifier": df["vehicle_identifier"].values, "fee0": 0.0, "fee1": 0.0, "pp_status": ""})
    if pp_fees.empty or df.empty:
        return out
    f = pp_fees.assign(fee_month=pd.to_datetime(pp_fees["fee_month"]), fee=pp_fees["fee"].astype(float),
                       member=pp_fees["member"].astype(int))
    j = df[["vehicle_identifier", "first_uber_at"]].assign(
        jm=pd.to_datetime(df["first_uber_at"], format="ISO8601").dt.to_period("M").dt.to_timestamp())
    f = f.merge(j, on="vehicle_identifier")
    pre = f[(f["fee_month"] <= f["jm"]) & (f["fee_month"] >= f["jm"] - pd.DateOffset(months=1))].groupby("vehicle_identifier")["fee"].max()
    paid_after = f[(f["fee_month"] > f["jm"]) & (f["fee"] > 0)].groupby("vehicle_identifier").size()
    # Missed = a full calendar month has passed since their last fee with nothing charged (the current month is still billing)
    last_paid = f[f["fee"] > 0].groupby("vehicle_identifier")["fee_month"].max()
    cur_m = f["fee_month"].max()
    vid = out["vehicle_identifier"]
    kept = vid.map(paid_after).fillna(0).gt(0)
    out["fee0"] = (vid.map(pre).fillna(0).values * df["post30_days"].clip(lower=1).values / BASELINE_DAYS
                   * vid.isin(PP_DRIVERS).values)
    out["fee1"] = out["fee0"].where(kept, 0.0)
    # kept = paid after their join month; due = next fee not charged yet (this month); stopped = missed a full month
    due = (vid.map(last_paid) + pd.DateOffset(months=1)) >= cur_m
    out["pp_status"] = "stopped"
    out.loc[due.values, "pp_status"] = "due"
    out.loc[kept.values, "pp_status"] = "kept"
    out.loc[(out["fee0"] <= 0).values, "pp_status"] = ""
    out.loc[((out["fee0"] <= 0) & vid.isin(PP_DRIVERS)).values, "pp_status"] = "not_paying"   # not paying when they joined
    return out


_fees = passplus_fees(_mr)
_mr = _mr.merge(_fees, on="vehicle_identifier", how="left")
n_ex_counted = len(ex_money)
status_line = (f"Usual pace before vs 30 days after joining &middot; {n_done} of {n_ex_money} existing drivers complete "
               f"(the rest are still in their first 30 days)" if final_mode else
               f"Early estimate &middot; final from {first_final:%b %d} "
               f"&middot; now {n_done} of {n_ex_money} existing drivers complete")
z1 = lambda v: "0%" if abs(v) < 0.05 else f"{v:+.1f}%"   # avoid "-0.0%"
# Card 2 and the tiles follow the same switch: drivers with complete 30 days in final mode, 7+ days before that
is_mature = exw["post30_days"] >= BASELINE_DAYS
n_mature = int((is_mature & has_la).sum())
use_mature = final_mode
m_ = exw[has_la & is_mature] if use_mature else exw[has_la]
cohort_label = ("Usual pace before vs 30 days after joining" if use_mature else
                f"Early estimate: drivers on the plan 7+ days &middot; final results (30 days after joining) from {first_final:%b %d}")
# Pooled per day (total ÷ total days), the same way the "compared with themselves" tiles are computed
_per_day = lambda x, days: x.sum() / days.sum() if days.sum() else float("nan")


def _pre_days(d, pre):
    # Each driver's "before" at their own pace, over the same number of days as their "after" (look-backs are 30 or
    # 180 days, so pooling raw totals would over-weight the 180-day drivers in "before")
    return d[pre] / d["la_win" if pre.startswith("la_") else "pre_win"] * d["days"]


def _chg(post, pre, d):
    return chg(_per_day(d[post], d["days"]), _per_day(_pre_days(d, pre), d["days"])) if len(d) else float("nan")


u_chg, la_chg = _chg("post30_kwh", "pre30o_kwh", m_), _chg("la_post_kwh", "la_pre_kwh", m_)
u_chg_s, la_chg_s = _chg("post30_sessions", "pre30o_sessions", m_), _chg("la_post_sessions", "la_pre_sessions", m_)
lift_k, lift_s = u_chg - la_chg, u_chg_s - la_chg_s
# How close the look-alikes are (same drivers as card 2), before joining, per 30 days (look-backs are 30 or 180 days)
_q = m_[m_["pre30o_kwh"] > 0]
_p30 = lambda c_, w_: _q[c_] / _q[w_] * 30
_kr = (_p30("la_pre_kwh", "la_win") / _p30("pre30o_kwh", "pre_win") - 1).abs()
_dd = (_p30("la_pre_cdays", "la_win") - _p30("pre30o_cdays", "pre_win")).abs()
la_within10 = pct((_kr <= 0.10).sum(), len(_q)) if len(_q) else float("nan")
la_within1d = pct((_dd <= 1).sum(), len(_q)) if len(_q) else float("nan")
# Looser bands, so the "other ~20%" isn't read as poor matches
la_within25 = pct((_kr <= 0.25).sum(), len(_q)) if len(_q) else float("nan")
la_within2d = pct((_dd <= 2).sum(), len(_q)) if len(_q) else float("nan")
u_kpd, la_kpd = (_per_day(_pre_days(_q, "pre30o_kwh"), _q["days"]), _per_day(_pre_days(_q, "la_pre_kwh"), _q["days"]))
fp1 = lambda x: "0%" if abs(x) < 0.05 else f"{x:+.1f}%"   # no "-0.0%"
# Crowding out (queue-based): Uber sessions that took a partner site's last free charger while a regular driver
# started on that same charger within 5 min of it ending. Shown as a count, not in the net: the waiting driver still
# charged, so no revenue was lost. Drivers who left without plugging in can't be seen in session data.
gen_rate = rate(rev_seg.loc[pre_ix, GEN_SEGS].values.sum(), daily_seg.loc[pre_ix, GEN_SEGS].values.sum()) or 0
crowd["session_date"] = pd.to_datetime(crowd["session_date"])
for c_ in ("sessions", "took_last", "took_last_waiting", "took_last_waiting_kwh"):
    crowd[c_] = crowd[c_].astype(float)
cw = crowd[(crowd["area"] == "Partner sites") & (crowd["session_date"] < pd.Timestamp(last_full_day) + pd.Timedelta(days=1))]
cw_pre = cw[(cw["session_date"] < launch_ts) & (cw["session_date"] >= launch_ts - pd.Timedelta(days=BASELINE_DAYS))]
cw_post = cw[cw["session_date"] >= launch_ts]
cw_uber = cw_post[cw_post["who"] == "Uber"]
crowd_n, crowd_kwh = cw_uber["took_last_waiting"].sum(), cw_uber["took_last_waiting_kwh"].sum()
crowd_rate = pct(crowd_n, cw_uber["sessions"].sum()) if cw_uber["sessions"].sum() else 0.0
program_net = new_rev - ex_subsidy + ex_incr

st.markdown("")

# ── 0. Program success: one running total ────────────────────
def term(op, label, value, sub, color):
    return (f'<div style="{CARD}padding:12px 14px;min-width:0">'
            f'<div style="font-size:12px;color:{MUTED};font-weight:600">{op} {label}</div>'
            f'<div style="font-size:24px;font-weight:700;color:{color}">{value}</div>'
            f'<div style="font-size:11px;color:{MUTED}">{sub}</div></div>')


# ── Profit view : profit = what drivers paid − utility energy cost (utility rate file, by site, hour and season) ──
# Energy cost per kWh for each group comes from its time-of-day mix at partner sites in the selected metros.
def group_cost(dt, per, metros):
    # Each charge is costed at its own site's utility rate for its hour, day type and season (refresh: energy_cost)
    g = tou[tou["metro"].isin([m for m in metros if m in UTIL_TOU]) & (tou["driver_type"] == dt) & (tou["period"] == per)]
    if "energy_cost" not in g.columns or g.empty:
        return float("nan")
    k = g["kwh"].astype(float)
    return float(g["energy_cost"].astype(float).sum() / k.sum()) if k.sum() else float("nan")


# Existing drivers belong to the metro where they charge most on Uber; new drivers' charges count where they happen
_home = s[s["driver_type"] == "Existing"].groupby("vehicle_identifier")["metro"].agg(lambda x: x.mode().iat[0])
_mr["home_metro"] = _mr["vehicle_identifier"].map(_home)
_split = _split.merge(_mr[["vehicle_identifier", "home_metro"]], on="vehicle_identifier", how="left")
_all_cost = {k: group_cost(*k, sel_metros) for k in (("New", "Since"), ("Existing", "Since"), ("Existing", "Before"))}


def profit_parts(metros):
    # Additive pieces of Program success for a set of metros (summing metros gives the dashboard total)
    cst = {k: group_cost(*k, metros) for k in _all_cost}
    cst = {k: (v if pd.notna(v) else _all_cost[k]) for k, v in cst.items()}
    g = s[IS_NEW & s["metro"].isin(metros)]
    e = _mr[_mr["home_metro"].isin(metros)]
    sp = _split[_split["home_metro"].isin(metros)]
    K_any_, K_ex_ = float(e["anyway"].sum()), float(e["post30_kwh"].sum())
    return {"n_new": g["vehicle_identifier"].nunique(), "n_ex": len(e),
            "K_new": float(g["kwh"].sum()), "R_new": float(g["revenue"].sum()), "C_new": float(g["kwh"].sum()) * cst[("New", "Since")],
            "K_any": K_any_, "K_ex": K_ex_, "K_extra": K_ex_ - K_any_,
            "R0": float(sp["w_own"].sum()), "R_usual": float(sp["w_new"].sum()), "R_ex": float(e["post30_revenue"].sum()),
            "C0": K_any_ * cst[("Existing", "Before")], "C_usual": K_any_ * cst[("Existing", "Since")],
            "C_extra": (K_ex_ - K_any_) * cst[("Existing", "Since")],
            "F0": float(e["fee0"].sum()), "F1": float(e["fee1"].sum()), "F_n": int((e["fee0"] > 0).sum()),
            "F_k": int((e["fee1"] > 0).sum())}


_metros = [m for m in sel_metros if m in set(s["metro"])]
metro_parts = {m: profit_parts([m]) for m in _metros}
T = {k: sum(v[k] for v in metro_parts.values()) for k in next(iter(metro_parts.values()))} if metro_parts else profit_parts(sel_metros)
T["n_new"] = int(s.loc[IS_NEW, "vehicle_identifier"].nunique())   # a new driver who charged in two metros counts once
K_new, R_new, C_new = T["K_new"], T["R_new"], T["C_new"]
K_any, K_ex, K_extra, R_ex = T["K_any"], T["K_ex"], T["K_extra"], T["R_ex"]
R0, R_usual, C0, C_usual, C_extra, F0, F1 = T["R0"], T["R_usual"], T["C0"], T["C_usual"], T["C_extra"], T["F0"], T["F1"]
R_extra = R_ex - R_usual                                 # everything else they paid since joining
c_exb, c_exs = (C0 / K_any, C_usual / K_any) if K_any else (float("nan"), float("nan"))


def derive(t):
    # Profit pieces from the additive totals (same formulas for the dashboard and each metro)
    r_extra = t["R_ex"] - t["R_usual"]
    p_new, p_usual, p_extra = t["R_new"] - t["C_new"], t["R_usual"] + t["F1"] - t["C_usual"], r_extra - t["C_extra"]
    p0 = t["R0"] + t["F0"] - t["C0"]
    return {"P_new": p_new, "P_extra": p_extra, "P_usual": p_usual, "P0": p0, "P1": p_new + p_usual + p_extra,
            "disc": p0 - p_usual, "net": p_new + p_usual + p_extra - p0, "R_extra": r_extra,
            "price_cut": t["R0"] - t["R_usual"], "energy_save": t["C0"] - t["C_usual"], "fees_lost": t["F0"] - t["F1"]}


D = derive(T)
P_new, P_usual, P_extra, P0, P1 = D["P_new"], D["P_usual"], D["P_extra"], D["P0"], D["P1"]
price_cut, energy_save, fees_lost = D["price_cut"], D["energy_save"], D["fees_lost"]
K1 = K_new + K_ex
profit_net = P1 - P0
M1 = P1 / K1 if K1 else float("nan")                     # profit per kWh with Uber
cost1 = (C_new + C_usual + C_extra) / K1 if K1 else float("nan")
price1 = (R_new + R_ex) / K1 if K1 else float("nan")
be_price = cost1 + P0 / K1 if K1 else float("nan")       # average price where profit with Uber = without
# Break-even = existing drivers only (new drivers are pure upside): kWh existing drivers need, at their profit per kWh
# with Uber, to match the profit they'd have made without Uber (P0)
M_ex = (P_usual + P_extra) / K_ex if K_ex else float("nan")
be_kwh = P0 / M_ex if M_ex and M_ex > 0 else float("nan")
lift_need, lift_now = (be_kwh / K_any - 1) * 100 if K_any else float("nan"), (K_ex / K_any - 1) * 100 if K_any else float("nan")

net_col = GREEN if profit_net >= 0 else RED
sgnm = lambda v: f"{'&minus;' if v < 0 else ''}{money(abs(v))}"
subsidy_p = D["disc"]                                    # lower price − cheaper hours + Pass+ fees lost
neg = lambda v: f"&minus;{money(abs(v))}" if v > 0 else f"+{money(abs(v))}"


def ptile(op, label, value, lines, foot, color):
    # One part of the formula: big profit number, then its revenue and energy cost on separate lines
    rows_ = "".join(f'<div style="display:flex;justify-content:space-between;gap:8px"><span>{l}</span><span style="white-space:nowrap">{v}</span></div>'
                    for l, v in lines)
    return (f'<div style="{CARD}padding:12px 14px;min-width:0">'
            f'<div style="font-size:13px;color:{MUTED};font-weight:600">{op} {label}</div>'
            f'<div style="font-size:26px;font-weight:700;color:{color}">{value}</div>'
            f'<div style="font-size:12.5px;line-height:1.55;margin-top:4px;border-top:1px solid rgba(128,128,128,0.25);padding-top:6px">{rows_}</div>'
            f'<div style="font-size:12px;color:{MUTED};margin-top:6px">{foot}</div></div>')


def be_bar(lo, hi, now, need, fmt):
    # Track from lo to hi: filled up to today's value, a white marker at the break-even point
    pos = lambda v: max(0.0, min(100.0, (v - lo) / (hi - lo) * 100)) if hi > lo else 0.0
    return (f'<div style="position:relative;height:12px;background:rgba(128,128,128,0.18);border-radius:6px;margin:22px 0 4px">'
            f'<div style="width:{pos(now):.0f}%;height:12px;background:{GREEN};opacity:.8;border-radius:6px"></div>'
            f'<div style="position:absolute;left:{pos(need):.0f}%;top:-6px;width:3px;height:24px;background:#fff;border-radius:2px"></div>'
            f'<div style="position:absolute;left:{pos(need):.0f}%;top:-22px;transform:translateX(-50%);font-size:11px;white-space:nowrap">break-even {fmt(need)}</div>'
            f'</div><div style="display:flex;justify-content:space-between;font-size:11px;color:{MUTED}">'
            f'<span>{fmt(lo)}</span><span>today {fmt(now)}</span></div>')


tiles = (ptile("+", "New drivers", sgnm(P_new),
               [("Revenue", money(R_new)), ("Energy cost", f"&minus;{money(C_new)}")],
               f"{n_new} drivers new to the network" + (f" (incl. {n_id4} ID.4)" if n_id4 else "") + f" &middot; {K_new:,.0f} kWh", TEAL)
         + ptile("+", "Extra charging by existing drivers", sgnm(P_extra),
                 [("Revenue", money(R_extra)), ("Energy cost", f"&minus;{money(C_extra)}")],
                 f"{K_extra:,.0f} kWh above their usual pace, at the Uber price<br>"
                 # Ties to the cost table: its revenue lift (with - without Uber) = this revenue - the lower price on usual charging
                 f"Cost table's revenue lift: {money(R_ex - R0)} = this {money(R_extra)} &minus; {money(price_cut)} lower price (next box)",
                 BLUE)
         + ptile("&minus;", "Discount on usual charging", money(subsidy_p),
                 [("Lower Uber price (revenue)", f"&minus;{money(price_cut)}"), ("Cheaper hours (energy cost)", neg(-energy_save)),
                  (f"Pass+ fees lost &middot; {T['F_n'] - T['F_k']} of {T['F_n']} members not paid since joining", f"&minus;{money(fees_lost)}" if fees_lost > 0.5 else "$0")],
                 f"{T['n_ex']} existing drivers &middot; {K_any:,.0f} kWh they'd charge anyway", RED)
         + ptile("=", "Net profit", f"{'+' if profit_net >= 0 else '&minus;'}{money(abs(profit_net))}",
                 [("Profit with Uber", money(P1)), ("Profit without Uber", f"&minus;{money(P0)}")],
                 "what Uber added on top of what we'd have earned anyway", net_col))
# Break-even (existing drivers only): three numbers side by side, then one kWh track with all three marked
P_ex1 = P_usual + P_extra                                   # existing drivers' profit with Uber today
M0 = P0 / K_any if K_any else float("nan")                  # their profit per kWh without Uber


def be_box(label, kwh_, pct_, per_kwh, prof, col, note=""):
    return (f'<div style="{CARD}padding:10px 14px;border-top:3px solid {col}">'
            f'<div style="font-size:12px;color:{MUTED};font-weight:600">{label}</div>'
            f'<div style="font-size:22px;font-weight:700">{kwh_:,.0f} <span style="font-size:13px;color:{MUTED};font-weight:600">kWh</span>'
            + (f' <span style="font-size:14px;color:{col}">{pct_}</span>' if pct_ else "") + '</div>'
            f'<div style="font-size:12px;color:{MUTED}">${per_kwh:.3f}/kWh profit &rarr; <b style="color:inherit">{money(prof)}</b>{note}</div></div>')


def be_track(usual, need, now):
    # kWh track from 0: green fill to today, white marker at break-even, grey tick at usual charging
    hi = max(now, need) * 1.08
    pos = lambda v: max(0.0, min(100.0, v / hi * 100)) if hi else 0.0
    mark = lambda v, col, w: f'<div style="position:absolute;left:{pos(v):.1f}%;top:-5px;width:{w}px;height:22px;background:{col};border-radius:2px"></div>'
    lab = lambda v, t: f'<div style="position:absolute;left:{pos(v):.1f}%;transform:translateX(-50%);font-size:11px;color:{MUTED};white-space:nowrap">{t}</div>'
    return (f'<div style="position:relative;height:12px;background:rgba(128,128,128,0.18);border-radius:6px;margin:14px 0 4px">'
            f'<div style="width:{pos(now):.1f}%;height:12px;background:{GREEN};opacity:.8;border-radius:6px"></div>'
            + mark(usual, "#c3c7ce", 3) + mark(need, "#fff", 3) + '</div>'
            f'<div style="position:relative;height:16px">{lab(usual, "usual")}{lab(need, "break-even")}{lab(now, "today")}</div>')


be_html = ("" if not (K_any and K_ex and pd.notna(be_kwh)) else
           f'<div style="{CARD}padding:14px 16px;margin-top:12px">'
           f'<div style="font-size:14px;font-weight:600">Break-even <span style="font-size:12px;color:{MUTED};font-weight:400">'
           f'&middot; existing drivers &middot; same days with and without Uber</span></div>'
           f'<div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-top:10px">'
           + be_box("Usual charging, without Uber", K_any, "", M0, P0, GREY)
           + be_box("Needed to break even", be_kwh, f"+{lift_need:.0f}%", M_ex, P0, "#ffffff", " (same)")
           + be_box("Charging today, with Uber", K_ex, f"+{lift_now:.0f}%", M_ex, P_ex1, GREEN)
           + '</div>'
           + be_track(K_any, be_kwh, K_ex)
           + note_rows([("Why more kWh", f"Uber earns less profit per kWh, so it takes {lift_need:.0f}% more kWh for the same profit."),
                        ("New drivers", f"Their {sgnm(P_new)} is on top of break-even.")], 4)
           + '</div>')
render(f"""<div style="{CARD}padding:16px 18px;margin-bottom:16px;border-left:4px solid {net_col}">
<div><span style="font-size:17px;font-weight:600">Program success</span>
<span style="font-size:12px;color:{MUTED}"> &middot; profit since launch &middot; {status_line}</span></div>
<div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:12px">{tiles}</div>
{be_html}
{note_rows([("Scope", "Partner sites only; includes existing drivers&rsquo; charges on their own plans (e.g. Pass+).")], 10)}
</div>""")

# Dropdown: the full with/without Uber table with totals, per-kWh underneath
pc = "padding:6px 10px;text-align:right;white-space:nowrap;vertical-align:top"
per = lambda v: f'<div style="font-size:11px;color:{MUTED};font-weight:400">${v:.3f}/kWh</div>'


def tint(color, a=0.12):
    # Row background + left edge in the color of the matching Program success tile
    h = color.lstrip("#")
    rgb = ",".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    return f"background:rgba({rgb},{a});box-shadow:inset 4px 0 0 {color}"


def trow(lbl_, k_, r_, c_, sub="", bold=False, row_style=""):
    st_ = "border-top:2px solid rgba(128,128,128,0.45);font-weight:700" if bold else "border-top:1px solid rgba(128,128,128,0.2)"
    sub_ = f'<div style="font-size:11px;color:{MUTED};font-weight:400">{sub}</div>' if sub else ""
    return (f'<tr style="{st_};{row_style}"><td style="padding:6px 10px;vertical-align:top">{lbl_}{sub_}</td>'
            f'<td style="{pc}">{k_:,.0f}</td>'
            f'<td style="{pc}">{money(r_)}{per(r_ / k_ if k_ else 0)}</td>'
            f'<td style="{pc}">&minus;{money(c_)}{per(c_ / k_ if k_ else 0)}</td>'
            f'<td style="{pc}">{sgnm(r_ - c_)}{per((r_ - c_) / k_ if k_ else 0)}</td></tr>')


def frow(lbl_, amt, sub, row_style=""):
    # Revenue-only row (no kWh, no energy cost): Pass+ membership fees
    return (f'<tr style="border-top:1px solid rgba(128,128,128,0.2);{row_style}"><td style="padding:6px 10px;vertical-align:top">{lbl_}'
            f'<div style="font-size:11px;color:{MUTED};font-weight:400">{sub}</div></td><td style="{pc}">&mdash;</td>'
            f'<td style="{pc}">{money(amt)}</td><td style="{pc}">&mdash;</td><td style="{pc}">{money(amt)}</td></tr>')


sec = lambda t: f'<tr><td colspan="5" style="padding:12px 10px 4px;font-size:12px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:{MUTED}">{t}</td></tr>'
th_ = f"padding:4px 10px;font-size:12px;color:{MUTED};font-weight:600;text-align:right"
p_tbl = (f'<table style="width:100%;border-collapse:collapse;font-size:14px"><thead><tr><th style="{th_};text-align:left"></th>'
         f'<th style="{th_}">kWh</th><th style="{th_}">Revenue</th><th style="{th_}">Energy cost</th><th style="{th_}">Profit</th></tr></thead><tbody>'
         + sec("With Uber")
         + trow("New drivers", K_new, R_new, C_new, sub=f"{n_new} drivers new to the network", row_style=tint(TEAL))
         + trow("Existing drivers &middot; usual charging", K_any, R_usual, C_usual, sub="their usual pace, at the Uber price",
                row_style=f"box-shadow:inset 4px 0 0 {RED}")
         + frow("Pass+ membership fees", F1, f"{T['F_k']} of {T['F_n']} members paid since joining", f"box-shadow:inset 4px 0 0 {RED}")
         + trow("Existing drivers &middot; extra charging", K_extra, R_extra, C_extra, sub="everything above their usual pace", row_style=tint(BLUE))
         + trow("Total with Uber", K1, R_new + R_ex + F1, C_new + C_usual + C_extra, bold=True)
         + sec("Without Uber")
         + trow("Existing drivers &middot; usual charging", K_any, R0, C0, sub="their usual pace, at their old price",
                row_style=f"box-shadow:inset 4px 0 0 {RED}")
         + frow("Pass+ membership fees", F0, f"{T['F_n']} members", f"box-shadow:inset 4px 0 0 {RED}")
         + trow("Total without Uber", K_any, R0 + F0, C0, bold=True)
         + sec("Difference")
         # Discount = usual charging with Uber − without (same kWh): lower price on revenue, cheaper hours on energy cost
         + (f'<tr style="border-top:1px solid rgba(128,128,128,0.2);{tint(RED)}"><td style="padding:6px 10px;vertical-align:top">Discount on usual charging'
            f'<div style="font-size:11px;color:{MUTED};font-weight:400">usual charging with Uber &minus; without</div></td>'
            f'<td style="{pc}">{K_any:,.0f}</td><td style="{pc}">&minus;{money(price_cut + fees_lost)}'
            f'<div style="font-size:11px;color:{MUTED}">lower Uber price' + (' + Pass+ fees lost' if fees_lost > 0.5 else '') + '</div></td>'
            f'<td style="{pc}">{neg(-energy_save)}<div style="font-size:11px;color:{MUTED}">cheaper hours</div></td>'
            f'<td style="{pc};color:{RED}">&minus;{money(subsidy_p)}</td></tr>')
         + (f'<tr style="border-top:2px solid rgba(128,128,128,0.45);font-weight:700;{tint(net_col)}"><td colspan="4" style="padding:8px 10px">Net profit'
            f'<div style="font-size:11px;color:{MUTED};font-weight:400">new drivers {money(P_new)} + extra charging {money(P_extra)} '
            f'&minus; discount {money(subsidy_p)} (= {money(P1)} with Uber &minus; {money(P0)} without)</div></td>'
            f'<td style="{pc};color:{net_col}">{"+" if profit_net >= 0 else "&minus;"}{money(abs(profit_net))}</td></tr>')
         + "</tbody></table>")
with st.expander("Program success: with vs without Uber, in full", icon=":material/calculate:"):
    _defs = [("Usual charging", "kWh per day before joining (higher of the 30- and 180-day pace) &times; days on Uber, season-adjusted with 5 similar customers."),
             ("Energy cost", "Each site&rsquo;s utility rate for the hour, day and season (energy only)."),
             ("Cheaper hours", f"Less 4&ndash;9pm charging since joining: ${c_exb:.3f} &rarr; ${c_exs:.3f}/kWh to supply, {money(energy_save)} saved.")]
    render(p_tbl + note_rows(_defs, 10))


# ── 1. Three headline cards: one per question ────────────────
if known:
    q1 = hero("1 · Is Uber bringing new drivers?", f"{new_share:.0f}% new",
              (f"{n_ret} existing drivers were winbacks (no partner-site charge in the 180 days before joining)" if n_ret else ""),
              driver_rows([("New", n_new, s.loc[IS_NEW, "kwh"].sum(), DRIVER_COLORS[0], "driver"),
                           ("Existing", n_exist, s.loc[s["driver_type"] == "Existing", "kwh"].sum(), DRIVER_COLORS[1], "driver")])
              + f'<div style="font-size:11px;color:{MUTED};margin-top:4px">kWh on the Uber plan</div>'
              + (f'<div style="font-size:11px;color:{MUTED};margin-top:6px;line-height:1.4">{ID4_CARD_NOTE}</div>' if n_id4 else "")
              , TEAL)
else:
    q1 = hero("1 · Is Uber bringing new drivers?", "&mdash;", "No identifiable drivers in this selection", "")
# Uber drivers vs similar customers over the same dates: the difference is Uber's effect
_cmp_row = lambda lbl, v, sub="", bold=False: (
    f'<div style="display:flex;justify-content:space-between;gap:8px;padding:2px 0;{"font-weight:700;border-top:1px solid rgba(128,128,128,0.3);margin-top:2px;padding-top:4px" if bold else ""}">'
    f'<span>{lbl}' + (f" <span style='color:{MUTED};font-size:11px'>{sub}</span>" if sub else "") + f'</span><span>{fp1(v)}</span></div>')
la_line = ('<div style="font-size:13px;margin-top:8px;max-width:330px">'
           + _cmp_row("Uber drivers", u_chg)
           + _cmp_row("Similar customers not on Uber", la_chg, "same dates")
           + _cmp_row("Difference = Uber's effect", lift_k, bold=True) + '</div>')
# Early read: each driver's "since" window starts on a day they charged, so short windows run high
avg_days_ = float(m_["days"].mean()) if len(m_) else float("nan")
early_note = ("" if final_mode or pd.isna(avg_days_) else
              f'<div style="font-size:11px;line-height:1.45;margin-top:8px;padding:6px 8px;border-left:3px solid {AMBER};'
              f'background:rgba(242,163,58,0.08);border-radius:4px"><b>Early estimate.</b> Every driver charges on joining day, so short windows (about {avg_days_:.0f} days so far) '
              f'overstate the effect. Final numbers from {first_final:%b %d}.</div>')
q2 = hero("2 · Are existing drivers charging more?",
          f"{u_chg:+.0f}% kWh per day" if not pd.isna(u_chg) else "&mdash;",
          f"{len(m_)} existing customers on Uber vs their own usual pace before joining<br>"
          f"Visits per day: <b>{u_chg_s:+.0f}%</b>{la_line}{early_note}",
          "", GREEN if lift_k >= 0 else RED)
uber_rate_q = pct(cw_uber["took_last_waiting"].sum(), cw_uber["sessions"].sum()) if cw_uber["sessions"].sum() else float("nan")
# Drive-away check: regular customers' kWh per day, 30 days before launch vs since, at the busiest third of partner sites
# (highest Uber share of kWh since launch) vs the quietest third. Busiest falling 3+ points more = worth watching.
_sd = site_daily.assign(session_date=pd.to_datetime(site_daily["session_date"]).dt.date,
                        reg_kwh=site_daily["reg_kwh"].astype(float), uber_kwh=site_daily["uber_kwh"].astype(float))
_sd = _sd[_sd["metro"].isin(sel_metros) & (_sd["session_date"] <= data_through)]
_pre_d = _sd[_sd["session_date"] < LAUNCH_DATE].groupby("site_id")["reg_kwh"].sum() / BASELINE_DAYS
_post = _sd[_sd["session_date"] >= LAUNCH_DATE].groupby("site_id")[["reg_kwh", "uber_kwh"]].sum()
_ndays = max((data_through - LAUNCH_DATE).days + 1, 1)
_st_ = _post.assign(pre=_pre_d).dropna()
_st_ = _st_[_st_["pre"] > 0]
da_busy = da_quiet = float("nan")
if len(_st_) >= 9:
    _st_["share"] = _st_["uber_kwh"] / (_st_["uber_kwh"] + _st_["reg_kwh"])
    _q = pd.qcut(_st_["share"].rank(method="first"), 3, labels=["quiet", "mid", "busy"])
    _chg_ = lambda g: (g["reg_kwh"].sum() / _ndays / g["pre"].sum() - 1) * 100
    da_busy, da_quiet = _chg_(_st_[_q == "busy"]), _chg_(_st_[_q == "quiet"])
da_ok = pd.isna(da_busy) or da_busy >= da_quiet - 3
da_txt = ("" if pd.isna(da_busy) else
          (f"No sign of drive-aways: regular charging {da_busy:+.1f}% at the busiest Uber sites vs {da_quiet:+.1f}% at the quietest" if da_ok else
           f"Worth watching: regular charging {da_busy:+.1f}% at the busiest Uber sites vs {da_quiet:+.1f}% at the quietest"))
q3 = hero("3 · Is it crowding out regular users?", f"{int(crowd_n)} waits",
          f"times a regular driver waited for a charger an Uber driver was using &middot; {uber_rate_q:.1f}% of Uber sessions<br>"
          f"<span style='font-size:11px'>{da_txt}</span>",
          "", AMBER if crowd_n else GREEN)
render(f'<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;margin-bottom:14px">{q1}{q2}{q3}</div>')

# How card 2 works: one short step table with today's numbers
with st.expander("How \"Are existing drivers charging more?\" is calculated", icon=":material/calculate:"):
    td2 = "padding:5px 10px;border-bottom:1px solid rgba(128,128,128,0.2);vertical-align:top"
    # Step 3 as visuals: who qualifies (chips), how close the matches are (bars), one short example
    _bar = lambda lbl, v: (f'<div style="display:flex;align-items:center;gap:8px;font-size:12px;margin-top:3px">'
                           f'<span style="width:170px">{lbl}</span>'
                           f'<div style="flex:1;max-width:180px;height:8px;background:rgba(128,128,128,0.18);border-radius:4px">'
                           f'<div style="width:{0 if pd.isna(v) else v:.0f}%;height:8px;background:{GREY};border-radius:4px"></div></div>'
                           f'<b>{"&mdash;" if pd.isna(v) else f"{v:.0f}% of drivers"}</b></div>')
    sim_cell = ("5 network customers per driver, measured on that driver's dates &rarr; what would have happened without Uber."
                f'<div style="margin-top:4px">Never used Uber &middot; same prior plan &middot; same metro &middot; '
                f'charged most like the driver before joining</div>'
                f'<div style="margin-top:6px;font-size:12px;color:{MUTED}">How close (average of the 5 vs the driver, before joining, per 30 days):</div>'
                + _bar("kWh within 10%", la_within10) + _bar("Charging days within 1 day", la_within1d)
                + f'<div style="font-size:12px;color:{MUTED};margin-top:6px"><i>Example: driver charged 500 kWh; their 5 averaged 480, within 10% &rarr; a close match.</i></div>')
    steps = [
        ("1. Who", "Existing network customers on the Uber plan 7+ days, with 30+ days of network history before joining",
         f"{len(m_)} drivers"),
        ("2. Before vs after", "Each driver's usual pace before joining (30 days, or 180 if that pace was higher; fewer days if they're newer to the network) vs every day since, starting with their first Uber charge "
         "(up to 30 days). Per calendar day, so coming more often shows up. "
         "<i>Example: Maria joined Nov 21, so Oct 22 &ndash; Nov 20 (or May 25 &ndash; Nov 20) vs Nov 21 onward.</i>",
         f"kWh/day <b>{u_chg:+.0f}%</b> &middot; sessions/day <b>{u_chg_s:+.0f}%</b>"
         f"<br><span style='color:{MUTED};font-size:12px'>since joining vs their own usual pace</span>"),
        ("3. Similar customers", sim_cell, 
         f"kWh/day <b>{fp1(la_chg)}</b> &middot; sessions/day <b>{fp1(la_chg_s)}</b>"
         f"<br><span style='color:{MUTED};font-size:12px'>same before and after dates as their Uber driver</span>"),
        ("4. Due to Uber", "Uber drivers' change &minus; similar customers' change",
         f"<b>{lift_k:+.0f}%</b> kWh/day &middot; <b>{lift_s:+.0f}%</b> sessions/day"),
    ]
    rows2 = "".join(f'<tr><td style="{td2};font-weight:600;white-space:nowrap">{a}</td><td style="{td2}">{b}</td>'
                    f'<td style="{td2};white-space:nowrap">{c}</td></tr>' for a, b, c in steps)
    mature_txt = ("Showing drivers with their full 30 days." if use_mature else
                  f"Early estimate: drivers on the plan 7+ days. Switches to drivers with their full 30 days once "
                  f"{MATURE_MIN_N}+ existing drivers (and {MATURE_MIN_SHARE:.0%}+) have them &middot; now {n_done} of {n_ex_money}.")
    render(f'<table style="width:100%;border-collapse:collapse;font-size:13px"><thead><tr>'
           f'<th style="{td2};text-align:left">Step</th><th style="{td2};text-align:left">What</th>'
           f'<th style="{td2};text-align:left">Today</th></tr></thead><tbody>{rows2}</tbody></table>'
           f'<div style="font-size:12px;color:{MUTED};margin-top:8px">{mature_txt}</div>')
    # Trend around joining: day 0 = each driver's first Uber charge; same drivers as the table, with their similar customers
    tr = trend[trend["vehicle_identifier"].isin(m_["vehicle_identifier"])].copy()
    # Needs 50+ drivers (TREND_MIN_N below) for any full week to show; a narrow filter can leave fewer
    if not tr.empty and tr["vehicle_identifier"].nunique() >= 50:
        for c_ in ("rel_day", "uber_kwh", "la_kwh"):
            tr[c_] = tr[c_].astype(float)
        TREND_MIN_N = 50
        g_ = tr.groupby("rel_day").agg(n=("vehicle_identifier", "nunique"), u=("uber_kwh", "mean"), l=("la_kwh", "mean"))
        g_ = g_[g_["n"] >= TREND_MIN_N].sort_index()
        # One point per full week: Week 1 = days 0-6 (joining day + 6), Week 2 = days 7-13; before: 1 week before = days -7 to -1, ...
        d_ = g_.index.to_series().astype(int)
        g_["wk"] = [d // 7 + 1 if d >= 0 else -((-d - 1) // 7 + 1) for d in d_]
        wk_ = g_.groupby("wk").agg(days=("u", "size"), u=("u", "mean"), l=("l", "mean"), d0=("u", lambda x: x.index.min()),
                                   d1=("u", lambda x: x.index.max()))
        wk_ = wk_[wk_["days"] == 7]   # full weeks only
        # kWh per driver per week = average daily kWh in that week x 7
        lines = pd.concat([pd.DataFrame({"wk": wk_.index, "kwh": wk_["u"].values * 7, "who": "Existing Uber drivers"}),
                           pd.DataFrame({"wk": wk_.index, "kwh": wk_["l"].values * 7, "who": "Their similar customers"})])
        # Even spacing: before weeks at -4..-1, Week 1 at 0, Week 2 at 1...; the join line sits halfway (-0.5)
        lines["x"] = [w if w < 0 else w - 1 for w in lines["wk"]]
        lines["when"] = [f"Week {w} after joining" if w > 0 else f"{-w} week{'s' if w < -1 else ''} before joining" for w in lines["wk"]]
        lines["span"] = [f"days {int(wk_.loc[w, 'd0'])} to {int(wk_.loc[w, 'd1'])}" + (" (includes joining day)" if w == 1 else "")
                         for w in lines["wk"]]
        render(f'<div style="font-size:14px;font-weight:600;margin:18px 0 2px">Existing Uber drivers vs their similar customers, week by week</div>'
               f'<div style="font-size:12px;color:{MUTED}">kWh per driver in each week. Weeks are counted from each driver\'s '
               f'first Uber charge; their similar customers are measured on the same dates.</div>')
        y_top = float(lines["kwh"].max() or 1) * 1.2
        d0_ = g_.loc[g_.index == 0, "u"].mean()
        la_ = wk_.loc[wk_.index > 0, "l"].mean()
        ticks = sorted({int(x) for x in lines["x"]})
        lbl = ("datum.value < 0 ? (-datum.value) + (datum.value < -1 ? ' wks' : ' wk') + ' before' : "
               "'Week ' + (datum.value + 1)")
        x_hi = max(ticks) + 0.5
        c_chart, c_note = st.columns([3, 1], vertical_alignment="center")
        with c_chart:
            st.altair_chart(style_chart(alt.layer(
                alt.Chart(pd.DataFrame({"a": [-0.5], "b": [x_hi]})).mark_rect(color=AMBER, opacity=0.07).encode(x="a:Q", x2="b:Q"),
                alt.Chart(lines).mark_line(strokeWidth=2.8, point=alt.OverlayMarkDef(size=70, filled=True)).encode(
                    x=alt.X("x:Q", title=None, scale=alt.Scale(domain=[min(ticks) - 0.5, x_hi]),
                            axis=alt.Axis(values=ticks, labelExpr=lbl, grid=False)),
                    y=alt.Y("kwh:Q", title="kWh per driver per week", scale=alt.Scale(domain=[0, y_top])),
                    color=alt.Color("who:N", title=None, scale=alt.Scale(domain=["Existing Uber drivers", "Their similar customers"],
                                                                         range=[BLUE, GREY]),
                                    legend=alt.Legend(orient="top", symbolType="stroke")),
                    strokeDash=alt.StrokeDash("who:N", scale=alt.Scale(domain=["Existing Uber drivers", "Their similar customers"],
                                                                       range=[[1, 0], [5, 4]]), legend=None),
                    detail="who:N",
                    tooltip=[alt.Tooltip("when:N", title="Week"), alt.Tooltip("span:N", title="Days"), alt.Tooltip("who:N", title="Group"),
                             alt.Tooltip("kwh:Q", title="kWh per driver per week", format=",.0f")]),
                alt.Chart(pd.DataFrame({"x": [-0.5]})).mark_rule(color=AMBER, strokeDash=[4, 4]).encode(x="x:Q"),
                alt.Chart(pd.DataFrame({"x": [-0.5], "y": [y_top * 0.96], "t": ["Joined Uber →\nWeek 1 starts"]})).mark_text(
                    align="left", dx=6, color=AMBER, fontSize=12, lineBreak="\n", baseline="top").encode(x="x:Q", y="y:Q", text="t:N")), 300), width="stretch")
        with c_note:
            if 1 in wk_.index:
                row_ = lambda lbl_, v, c: (f'<div style="display:flex;justify-content:space-between;padding:3px 0">'
                                           f'<span>{lbl_}</span><b style="color:{c}">{v:.0f} kWh</b></div>')
                pre_ = wk_.loc[wk_.index < 0, "u"].mean()
                render(f'<div style="font-size:12px;line-height:1.45;padding:12px 14px;border-left:3px solid {AMBER};'
                       f'background:rgba(242,163,58,0.08);border-radius:6px">'
                       f'<div style="font-weight:600;margin-bottom:4px">Reading the chart</div>'
                       f'<div style="color:{MUTED};margin-bottom:8px">Each point is one week. Week 1 includes joining day, when every driver '
                       f'charges (about {d0_:.0f} kWh), so it runs higher than later weeks.</div>'
                       f'<div style="color:{MUTED};margin-bottom:2px">kWh per driver per week</div>'
                       + row_("Weeks before joining", pre_ * 7, BLUE)
                       + "".join(row_(f"Week {int(w)}" + (" (incl. joining day)" if w == 1 else ""), wk_.loc[w, "u"] * 7, BLUE)
                                 for w in wk_.index if w > 0)
                       + row_("Similar customers, " + (f"Weeks 1&ndash;{int(wk_.index.max())} avg" if wk_.index.max() > 1 else "Week 1"),
                              la_ * 7, GREY) + '</div>')


# ── 2. Volume cards: five small, separated tiles ─────────────
def vol_tile(label, value, sub=""):
    return f"""<div style="{CARD}padding:12px 16px;min-width:0">
<div style="font-size:13px;color:{MUTED};font-weight:600">{label}</div>
<div style="font-size:29px;font-weight:700;line-height:1.2;margin-top:2px">{value}</div>
<div style="font-size:12px;color:{MUTED};min-height:16px">{sub}</div></div>"""


vol = [vol_tile("Drivers", f"{known:,}", "excludes ID.4s (can't be tracked)" if n_unk else ""),
       vol_tile("Sessions", f"{n_sess:,}", f"incl. {n_unk:,} ID.4 sessions" if n_unk else ""),
       vol_tile("Energy", f"{kwh:,.0f}<span style='font-size:17px;font-weight:600;color:{MUTED}'> kWh</span>"), vol_tile("Revenue", money(rev)),
       vol_tile("Active sites", f"{n_active_sites:,}", f"of {n_scope:,} in scope")]
render(f"""<div style="margin:4px 0 8px"><span style="font-size:15px;font-weight:600">Uber plan activity</span>
<span style="font-size:12px;color:{MUTED}"> &middot; Uber plan charges only, all drivers, since launch</span></div>
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:22px">
{"".join(vol)}</div>""")

# ── 3. Daily Uber drivers: first-timers vs repeat ────────────
# A driver counts as New / Existing / ID.4 on their first Uber day; every later day they are a Repeat of that type.
# Drivers are tracked by vehicle identifier, which links all of a car's visits.
REPEAT_OF = {"New": "Repeat · New", "Existing": "Repeat · Existing", "Unknown (ID.4)": "Repeat · ID.4"}
DAY_GROUPS = ["New", "Existing", "Unknown (ID.4)", "Repeat · New", "Repeat · Existing", "Repeat · ID.4"]
DAY_COLORS = [TEAL, BLUE, GREY, "#d4b3ff", "#8a4fff", "#b9a7d6"]
DAY_LABELS = {"New": "New (1st Uber day)", "Existing": "Existing (1st Uber day)", "Unknown (ID.4)": "New · ID.4 charges"}
first_uber_day = sessions.groupby("vehicle_identifier")["session_date"].min()
dd = s.drop_duplicates(["session_date", "vehicle_identifier"])[["session_date", "vehicle_identifier", "driver_type"]].copy()
is_first = dd["session_date"] == dd["vehicle_identifier"].map(first_uber_day)
dd["group"] = dd["driver_type"].where(is_first, dd["driver_type"].map(REPEAT_OF))
win_days = list(pd.date_range(d_start, min(d_end, last_full_day), freq="D").date)
day_lbl = {x: f"Day {(x - LAUNCH_DATE).days + 1}" for x in win_days}
day_order = [day_lbl[x] for x in win_days]
grid = (dd.groupby(["session_date", "group"]).size().unstack(fill_value=0)
        .reindex(index=win_days, columns=DAY_GROUPS, fill_value=0))
grid["Total"] = grid[DAY_GROUPS].sum(axis=1)
grid["Sessions"] = s.groupby("session_date").size().reindex(win_days, fill_value=0)
# Uber ID.4s now count as New (one per car), so the old ID.4 groups are normally empty; show them only if used
_keep = [i for i, g in enumerate(DAY_GROUPS) if "ID.4" not in g or grid[g].sum() > 0]
DAY_COLORS, DAY_GROUPS = [DAY_COLORS[i] for i in _keep], [DAY_GROUPS[i] for i in _keep]

# Return rate: first-timers we can track who have charged on the plan on 2+ different days
uber_days = sessions.groupby("vehicle_identifier")["session_date"].nunique()
first_timers = dd[is_first]
trackable = first_timers[first_timers["group"] != "Unknown (ID.4)"]["vehicle_identifier"].unique()
came_back = int((uber_days.reindex(trackable) > 1).sum())
# Return rate by type, out of all New / Existing first-timers (same totals as the cards beside it)
back_by = {g: (int((uber_days.reindex(ids) > 1).sum()), len(ids)) for g in ("New", "Existing")
           for ids in [first_timers.loc[first_timers["group"] == g, "vehicle_identifier"].unique()]}
repeat_visits = int((~is_first).sum())
busiest = grid["Total"].idxmax() if grid["Total"].sum() else None


def back_card():
    # Came back: one thin bar per group so New vs Existing compare at a glance
    bars = ""
    for g, col in (("New", TEAL), ("Existing", BLUE)):
        b, n = back_by[g]
        p = pct(b, n) if n else 0.0
        bars += (f'<div style="display:flex;align-items:center;gap:8px;margin-top:6px;font-size:12px">'
                 f'<span style="width:58px;color:{col};font-weight:600">{g}</span>'
                 f'<div style="flex:1;height:8px;background:rgba(128,128,128,0.18);border-radius:4px">'
                 f'<div style="width:{p:.0f}%;height:8px;background:{col};border-radius:4px"></div></div>'
                 f'<span style="width:92px;text-align:right"><b>{p:.0f}%</b> <span style="color:{MUTED}">{b} of {n}</span></span></div>')
    return (f'<div style="{CARD}padding:12px 16px;min-width:0;border-left:4px solid {PURPLE}">'
            f'<div style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:{MUTED}">Came back</div>'
            f'{bars}<div style="font-size:11px;color:{MUTED};margin-top:6px">charged again on a later day</div></div>')


st.markdown("")
with st.container(key="mix_card", border=False):
    card_title("Daily Uber drivers",
               "Unique drivers each day. Each driver counts as New or Existing on their first Uber day only; "
               "every later day they show as Repeat of that group." + (" ID.4 drivers count as New, one per car." if n_id4 else ""))
    n_ft = {g: int((first_timers["group"] == g).sum()) for g in ("New", "Existing", "Unknown (ID.4)")}
    render('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:10px 0 16px">'
           + chip("New to the network", f"{n_ft['New']:,}", "first-time Uber drivers, no network history", TEAL)
           + chip("Existing network customers", f"{n_ft['Existing']:,}",
                  "first-time Uber drivers, charged on the network before" + (f" &middot; {n_ret} winbacks (180+ days away)" if n_ret else ""), BLUE)
           + (chip("ID.4 sessions", f"{n_ft['Unknown (ID.4)']:,}", "no car ID, can't be tracked", GREY) if n_ft["Unknown (ID.4)"] else "")
           + back_card()
           + "</div>")

    c_chart, c_tbl = st.columns([3, 2], gap="large")
    with c_chart:
        long = grid[DAY_GROUPS].reset_index(names="date").melt(id_vars="date", var_name="group", value_name="drivers")
        long = long[long["drivers"] > 0]
        long["day"] = long["date"].map(day_lbl)
        long["order"] = long["group"].map({g: i for i, g in enumerate(DAY_GROUPS)})
        long["group"] = long["group"].map(lambda g: DAY_LABELS.get(g, g))
        legend_dom = [DAY_LABELS.get(g, g) for g in DAY_GROUPS]
        tot = grid.reset_index(names="date")[["date", "Total"]]
        tot["day"] = tot["date"].map(day_lbl)
        x = alt.X("day:O", title=None, sort=day_order, scale=alt.Scale(domain=day_order), axis=alt.Axis(labelAngle=0))
        y_max = max(int(grid["Total"].max()), 1) * 1.15
        bars = alt.Chart(long).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=x, y=alt.Y("drivers:Q", title="Drivers", scale=alt.Scale(domain=[0, y_max]), axis=alt.Axis(tickMinStep=1)),
            color=alt.Color("group:N", title=None, scale=alt.Scale(domain=legend_dom, range=DAY_COLORS),
                            sort=legend_dom, legend=alt.Legend(orient="top", direction="horizontal", symbolType="square", columns=3)),
            order=alt.Order("order:Q"),
            tooltip=[alt.Tooltip("day:O", title="Day"), alt.Tooltip("group:N", title="Group"),
                     alt.Tooltip("drivers:Q", title="Count")],
        )
        labels = alt.Chart(tot[tot["Total"] > 0]).mark_text(dy=-8, fontSize=13, fontWeight="bold", color="#e6e6e6").encode(
            x=x, y=alt.Y("Total:Q", scale=alt.Scale(domain=[0, y_max])), text=alt.Text("Total:Q"),
            tooltip=alt.value(None))
        st.altair_chart(style_chart(alt.layer(bars, labels), 400), width="stretch")

    with c_tbl:
        th = f"font-weight:600;color:{MUTED};font-size:12px;padding:6px 8px;text-align:right;white-space:nowrap"
        head = (f'<th style="{th};text-align:left">Day</th>'
                + "".join(f'<th style="{th}"><span style="color:{c}">&#9632;</span> {"ID.4 sess." if g.startswith("Unknown") else g.replace("Repeat · ", "Rpt ")}</th>'
                          for g, c in zip(DAY_GROUPS, DAY_COLORS))
                + f'<th style="{th}">Total</th><th style="{th}">Sessions</th>')
        td = "padding:5px 8px;text-align:right"
        body = ""
        for dt_, r in grid.iterrows():
            cells = "".join(f'<td style="{td};color:{MUTED if r[g] == 0 else "inherit"}">{int(r[g]):,}</td>' for g in DAY_GROUPS)
            body += (f'<tr style="border-top:1px solid rgba(128,128,128,0.2)">'
                     f'<td style="padding:5px 8px;white-space:nowrap"><b>{day_lbl[dt_]}</b> '
                     f'<span style="color:{MUTED}">{dt_:%b %d}</span></td>{cells}'
                     f'<td style="{td};font-weight:700">{int(r.Total):,}</td><td style="{td}">{int(r.Sessions):,}</td></tr>')
        render(f'<div style="max-height:330px;overflow-y:auto"><table style="width:100%;border-collapse:collapse;font-size:14px">'
               f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
        render(f"""<div style="font-size:12px;color:{MUTED};margin-top:10px;line-height:1.5">"Total" = drivers, each counted once per day.&nbsp;
{f"Busiest day so far: <b>{day_lbl[busiest]}</b> with a total of {int(grid.loc[busiest, 'Total'])}.&nbsp;" if busiest else ""}</div>""")

# ── 3b. Cost to existing drivers ─────────────────────────────
st.markdown("")
with st.container(key="cost_card", border=False):
    card_title("Existing drivers: cost and revenue", "Price per kWh existing drivers paid before joining vs since joining (any plan), and their revenue with vs without Uber")
    hl_b, hl_a = cost_by_plan.loc["Total", "before"], cost_by_plan.loc["Total", "after"]
    if pd.isna(hl_b) or pd.isna(hl_a):
        st.caption("Not enough existing-driver history to compare yet.")
    else:
        delta = (hl_a - hl_b) / hl_b * 100
        dcol, dbg = (RED, "rgba(255,107,107,0.15)") if delta < 0 else (GREEN, "rgba(60,207,145,0.18)")
        render(f"""<div style="display:flex;align-items:baseline;gap:12px;margin:0 0 8px">
<span style="font-size:34px;font-weight:700;color:{BLUE}">${hl_b:.3f}</span>
<span style="font-size:22px;color:{MUTED}">&rarr;</span>
<span style="font-size:34px;font-weight:700;color:{AMBER}">${hl_a:.3f}</span>
<span style="font-size:14px;color:{MUTED}">per kWh</span>{pill(f"{delta:+.0f}%", dcol, dbg)}</div>""")

        tot = cost_by_plan.loc["Total"]
        cp = cost_by_plan.drop("Total")
        cp = pd.concat([cp.drop(NO_PRE, errors="ignore").sort_values("cost", ascending=False), cp.loc[cp.index == NO_PRE]])
        cell = "padding:7px 8px;vertical-align:middle"
        op = f'<td style="{cell};color:{MUTED};font-size:16px;text-align:center">'

        def cost_row(name, r, total=False):
            cut = (r.before - r.after) if pd.notna(r.before) else float("nan")
            col = RED if r.cost >= 0.5 else (GREEN if r.cost <= -0.5 else MUTED)
            sign = "&minus;" if r.cost >= 0.5 else ("+" if r.cost <= -0.5 else "")
            cut_txt = "&mdash;" if pd.isna(cut) else f'{"&minus;" if cut < 0 else ""}${abs(cut):.3f}'
            kwh_txt = f"{r.anyway:,.0f} kWh" if r.anyway >= 0.5 else "&mdash;"
            lift_ = r.rev_with - r.rev_without
            lcol = GREEN if lift_ >= 0 else RED
            rate_txt = "" if pd.isna(r.before) else f'<div style="font-size:11px;color:{MUTED}">${r.before:.3f} &rarr; ${r.after:.3f}</div>'
            sub_txt = f"{int(r.drivers)} drivers"
            if name == NO_PRE:
                sub_txt += " &middot; no partner-site charge in the 180 days before joining"
            return (f'<tr style="border-top:{"2px solid rgba(128,128,128,0.45)" if total else "1px solid rgba(128,128,128,0.2)"}">'
                    f'<td style="{cell}"><b>{name}</b><div style="font-size:11px;color:{MUTED}">{sub_txt}</div></td>'
                    f'<td style="{cell};text-align:right;font-weight:{700 if total else 400}">{kwh_txt}</td>{op}&times;</td>'
                    f'<td style="{cell};text-align:right"><span style="font-weight:{700 if total else 400}">{cut_txt}</span>{rate_txt}</td>{op}=</td>'
                    f'<td style="{cell};text-align:right;font-weight:700;color:{col};{"font-size:16px" if total else ""}">'
                    f'{sign}{money(abs(r.cost)) if abs(r.cost) >= 0.5 else "$0"}</td>'
                    f'<td style="{cell};text-align:right;padding-left:18px"><div style="font-weight:700;color:{lcol};{"font-size:16px" if total else ""}">'
                    f'{"+" if lift_ >= 0 else "&minus;"}{money(abs(lift_))}</div>'
                    f'<div style="font-size:11px;color:{MUTED};text-align:right">{money(r.rev_without)} &rarr; {money(r.rev_with)}</div></td></tr>')

        def ret_row(plan_, r):
            # Sub-row under Winbacks: their last plan before joining; nothing to do anyway, so all revenue is lift
            s_ = f"{cell};padding-top:3px;padding-bottom:3px;font-size:12px;color:{MUTED}"
            return (f'<tr><td style="{s_};padding-left:22px">Last plan: {plan_} &middot; {int(r.drivers)}</td>'
                    f'<td style="{s_}"></td><td></td><td style="{s_}"></td><td></td><td style="{s_}"></td>'
                    f'<td style="{s_};text-align:right;padding-left:18px">+{money(r.rev_with)}</td></tr>')

        def body_rows():
            out = ""
            for p_, r_ in cp.iterrows():
                out += cost_row(p_, r_)
                if p_ == NO_PRE:
                    out += "".join(ret_row(lp_, lr_) for lp_, lr_ in ret_plan.iterrows())
            return out

        th = f"font-weight:600;color:{MUTED};font-size:12px;padding:6px 8px"
        c_cost, c_lift = st.columns([2.3, 1.2], gap="large")
        with c_cost:
            render(f"""<table style="width:100%;border-collapse:collapse;font-size:14px">
<thead><tr><th style="{th};text-align:left">Plan charged on<div style="font-weight:400">before joining</div></th><th style="{th};text-align:right">Charging they'd do anyway</th><th></th>
<th style="{th};text-align:right">Price cut per kWh</th><th></th><th style="{th};text-align:right">Real cost</th>
<th style="{th};text-align:right;padding-left:18px">Revenue lift (without &rarr; with Uber)</th></tr></thead>
<tbody>{body_rows()}{cost_row("Total", tot, total=True)}</tbody></table>
{note_rows([("Plan rows", "Drivers on several plans appear in each; the total counts each driver once."),
             ("Winbacks", "No charge in the 180 days before joining, so all their charging counts as extra.")], 6)}
""")
        # Existing drivers' revenue with vs without Uber, same drivers and window as Program success (up to 30 days).
        # Without = their old pace (season-adjusted) at their old price, all plans. With = everything they charged since
        # joining, split into Uber-plan charges (part of the Revenue tile) and charges still made on their own plans.
        _w = ex_s.merge(_mr[["vehicle_identifier", "first_uber_at"]], on="vehicle_identifier")
        _st, _fu = (pd.to_datetime(_w[c_], format="ISO8601") for c_ in ("start_date_utc", "first_uber_at"))
        _w = _w[(_st >= _fu) & (_st < _fu.dt.normalize() + pd.Timedelta(days=30))]
        wi_k, wi_r = _w["kwh"].sum(), _w["revenue"].sum()
        own_k, own_r = _mr["post30_kwh"].sum() - wi_k, _mr["post30_revenue"].sum() - wi_r
        wo_k, wo_r = _mr["anyway"].sum(), float(tot["w_own"])
        all_k, all_r = wi_k + own_k, wi_r + own_r
        sub_ = f"color:{MUTED};font-size:11px"
        sgn = lambda v: "+" if v >= 0 else "&minus;"
        lc = "padding:4px 0;text-align:right;white-space:nowrap"
        lrow = lambda lbl_, k_, r_, sty="": (f'<tr style="{sty}"><td style="padding:4px 8px 4px 0">{lbl_}</td>'
                                              f'<td style="{lc}">{k_}</td><td style="{lc};padding-left:12px">{r_}</td></tr>')
        line_ = "border-top:1px solid rgba(128,128,128,0.25)"
        with c_lift:
            render(f'<div style="font-size:12px;line-height:1.45;padding:12px 14px;border-left:3px solid {AMBER};'
                   f'background:rgba(242,163,58,0.08);border-radius:6px">'
                   f'<div style="font-weight:600">Existing drivers\' revenue: with vs without Uber</div>'
                   f'<div style="color:{MUTED};margin-bottom:6px">{len(_mr):,} drivers, since joining (up to 30 days)</div>'
                   f'<table style="width:100%;border-collapse:collapse;font-size:13px">'
                   f'<tr style="color:{MUTED};font-size:11px"><td></td><td style="{lc}">kWh</td><td style="{lc};padding-left:12px">Revenue</td></tr>'
                   + lrow("Without Uber", f"{wo_k:,.0f}", money(wo_r), line_)
                   + lrow("<b>With Uber</b>", f"<b>{all_k:,.0f}</b>", f"<b>{money(all_r)}</b>", line_)
                   + lrow(f'<span style="{sub_}">&nbsp;&nbsp;Uber plan (in Revenue tile)</span>', f'<span style="{sub_}">{wi_k:,.0f}</span>', f'<span style="{sub_}">{money(wi_r)}</span>')
                   + lrow(f'<span style="{sub_}">&nbsp;&nbsp;still on their own plans</span>', f'<span style="{sub_}">{own_k:,.0f}</span>', f'<span style="{sub_}">{money(own_r)}</span>')
                   + lrow("<b>Lift</b>", f'<b style="color:{GREEN if all_k >= wo_k else RED}">{sgn(all_k - wo_k)}{abs(all_k - wo_k):,.0f}</b>',
                          f'<b style="color:{GREEN if all_r >= wo_r else RED}">{sgn(all_r - wo_r)}{money(abs(all_r - wo_r))}</b>',
                          "border-top:2px solid rgba(128,128,128,0.45)")
                   + '</table>'
                   + note_rows([("Without Uber", "Usual pace at their old price, season-adjusted."),
                                ("With Uber", "Everything charged since joining, any plan.")])
                   + '</div>')
            # Pass+ members who joined Uber: did they keep paying $7/month, and do they still charge on Pass+?
            _ppa = _mr[_mr["vehicle_identifier"].isin(PP_DRIVERS)]
            _ppm = _ppa[_ppa["fee0"] > 0]
            if len(_ppm):
                _pp = post_plan[post_plan["vehicle_identifier"].isin(_ppm["vehicle_identifier"]) & (post_plan["charge_plan"] == "Pass+")]
                _pp = _pp.assign(kwh=_pp["kwh"].astype(float), revenue=_pp["revenue"].astype(float))
                n_pp, n_all = len(_ppm), len(_ppa)
                n_not = n_all - n_pp
                n_st = _ppm["pp_status"].value_counts()
                n_keep, n_due, n_stop = (int(n_st.get(k_, 0)) for k_ in ("kept", "due", "stopped"))
                n_use = _pp["vehicle_identifier"].nunique()
                lost_ = F0 - F1
                cnt = lambda lbl_, n_, note_, col_="inherit": lrow(f'{lbl_}<div style="{sub_}">{note_}</div>', f'<b style="color:{col_}">{n_}</b>', "")
                # sub-rows split the paying members, indented so they read as parts of that number
                sub_cnt = lambda lbl_, n_, note_, col_="inherit": lrow(
                    f'<div style="padding-left:14px;border-left:2px solid rgba(128,128,128,0.35)">{lbl_}<div style="{sub_}">{note_}</div></div>',
                    f'<span style="color:{col_}">{n_}</span>', "")
                render(f'<div style="font-size:12px;line-height:1.5;padding:12px 14px;margin-top:10px;border-left:3px solid {BLUE};'
                       f'background:rgba(77,163,255,0.08);border-radius:6px">'
                       f'<div style="font-weight:600">Pass+ drivers who joined Uber: {n_all}</div>'
                       f'<div style="color:{MUTED}">The Pass+ row above plus winbacks whose last plan was Pass+</div>'
                       f'<table style="width:100%;border-collapse:collapse;font-size:13px;margin-top:4px">'
                       + cnt("Paying $7/month when they joined", n_pp, "fee in their join month or the month before")
                       + sub_cnt("Still paying", n_keep, "fee charged since joining", GREEN)
                       + sub_cnt("Stopped paying", n_stop, "missed a monthly fee since joining", RED)
                       + sub_cnt("Not billed yet", n_due, "joined recently; next fee not due yet")
                       + cnt("Not paying when they joined", n_not, "membership had already lapsed &middot; no fee loss counted", MUTED)
                       + lrow("Fees lost so far", "", f'<b style="color:{RED if lost_ > 0.5 else MUTED}">{"&minus;" + money(lost_) if lost_ > 0.5 else "$0"}</b>', line_)
                       + '</table>'
                       + note_rows([("Fees lost", "$7/month counts as lost until a member pays again after joining."),
                                    ("Still on Pass+", f"{n_use} of the {n_pp} still charge on Pass+ at partner sites sometimes.")], 6)
                       + '</div>')

        # Same drivers vs themselves, 30 days before their first Uber charge vs up to 30 days after (calendar days),
        # plus their look-alikes over the same dates. How often (charging days) × how much (kWh per charging day) = kWh per day.
        a = m_                     # same drivers (and cohort) as card 2 and their look-alikes
        n_winback = int((~has_la).sum())   # no look-alikes: winbacks
        n_nomatch = 0
        # Definitions as a compact two-column table: term on the left, plain-English meaning on the right
        defs = [("Who's included", "Charged on the network for 30+ days before joining Uber, and on the plan 7+ days"),
                ("Before", "Their usual pace: the 30 days before their first Uber charge, or 180 days if that pace was higher (fewer if they&rsquo;re newer to the network)"),
                ("After", "From their first Uber charge through yesterday (up to 30 days), any plan"),
                ("Similar customers", "5 network customers per driver who never used Uber and charged like the driver before joining &middot; details in the card 2 dropdown above")]
        sub = ('<div style="display:grid;grid-template-columns:max-content 1fr;column-gap:14px;row-gap:3px;margin-top:6px">'
               + "".join(f'<span style="font-weight:600;color:inherit">{k}</span><span>{v}</span>' for k, v in defs)
               + "</div>")
        if a.empty:
            render(f'<div style="font-size:13px;color:{MUTED};margin-top:16px"><b style="color:inherit">Same drivers, compared with themselves</b>'
                   f' &middot; shows once drivers have 7 days on the plan</div>')
        else:
            n_, d_ = len(a), a["days"].sum()
            ml = a[has_la.reindex(a.index, fill_value=False)]
            nl, dl = len(ml), ml["days"].sum()
            rows_ = [   # before = each driver's own pace over their after days (see _pre_days)
                ("Charging days / week", _per_day(_pre_days(a, "pre30o_cdays"), a["days"]) * 7, a["post30_cdays"].sum() / d_ * 7,
                 _per_day(_pre_days(ml, "la_pre_cdays"), ml["days"]) * 7 if nl else None, ml["la_post_cdays"].sum() / dl * 7 if nl else None, "{:.2f}"),
                ("kWh per charging day", rate(_pre_days(a, "pre30o_kwh").sum(), _pre_days(a, "pre30o_cdays").sum()), rate(a["post30_kwh"].sum(), a["post30_cdays"].sum()),
                 rate(_pre_days(ml, "la_pre_kwh").sum(), _pre_days(ml, "la_pre_cdays").sum()), rate(ml["la_post_kwh"].sum(), ml["la_post_cdays"].sum()), "{:,.1f}"),
                ("Sessions / week", _per_day(_pre_days(a, "pre30o_sessions"), a["days"]) * 7, a["post30_sessions"].sum() / d_ * 7,
                 _per_day(_pre_days(ml, "la_pre_sessions"), ml["days"]) * 7 if nl else None, ml["la_post_sessions"].sum() / dl * 7 if nl else None, "{:.2f}"),
                ("kWh / week", _per_day(_pre_days(a, "pre30o_kwh"), a["days"]) * 7, a["post30_kwh"].sum() / d_ * 7,
                 _per_day(_pre_days(ml, "la_pre_kwh"), ml["days"]) * 7 if nl else None, ml["la_post_kwh"].sum() / dl * 7 if nl else None, "{:,.0f}"),
                ("Revenue / week", _per_day(_pre_days(a, "pre30o_revenue"), a["days"]) * 7, a["post30_revenue"].sum() / d_ * 7,
                 _per_day(_pre_days(ml, "la_pre_revenue"), ml["days"]) * 7 if nl else None, ml["la_post_revenue"].sum() / dl * 7 if nl else None, "${:,.2f}"),
            ]

            def ba_tile(label, before, after, lb, la, fmt):
                chg_ = pct(after - before, before) if before else 0.0
                col, bg = (GREEN, "rgba(60,207,145,0.18)") if chg_ >= 0 else (RED, "rgba(255,107,107,0.15)")
                la_line = ""
                if lb:
                    la_line = (f'<div style="font-size:12px;color:{MUTED};margin-top:4px">Similar customers: {fmt.format(lb)} &rarr; '
                               f'{fmt.format(la)} ({"0" if abs(pct(la - lb, lb)) < 0.5 else format(pct(la - lb, lb), "+.0f")}%)</div>')
                return (f'<div style="{CARD}padding:10px 14px">'
                        f'<div style="font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:{MUTED}">{label}</div>'
                        f'<div style="display:flex;align-items:baseline;gap:8px;margin-top:4px">'
                        f'<span style="font-size:22px;font-weight:700;color:{BLUE}">{fmt.format(before)}</span>'
                        f'<span style="color:{MUTED}">&rarr;</span>'
                        f'<span style="font-size:22px;font-weight:700;color:{AMBER}">{fmt.format(after)}</span>'
                        f'{pill(f"{chg_:+.0f}%", col, bg)}</div>{la_line}</div>')
            render(f'<div style="margin:16px 0 8px"><div style="font-size:14px;font-weight:600">How their charging changed &middot; {n_} regular chargers, per driver</div>'
                   f'<div style="font-size:12px;color:{MUTED};line-height:1.45">{sub}</div></div>'
                   '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px">'
                   + "".join(ba_tile(*r_) for r_ in rows_) + "</div>")

# ── 3b2. How fast drivers come back (network benchmark for the winback line) ──
# Static benchmark (UBER_RETURN_CURVE_2YR): each CA driver's first charge in Jan-Mar 2024, days until their next charge at any
# US network station (two years of follow-up). For a driver already away D days: % who charge again within the following year.
# Existing Uber drivers' days away before joining come from the daily refresh.
if not ret_curve.empty:
    st.markdown("")
    with st.container(key="return_card", border=False):
        WB_DAYS = 180  # proposed winback line: past this, <10% come back on their own within 30 days (our after-window)
        card_title("Chance a driver comes back, by days since their last charge",
                   "Drivers who&rsquo;ve gone N days without charging: how many charge again")
        _rc = ret_curve.astype(int)
        _n_rc = int(_rc["drivers"].sum())
        _h = _rc[_rc["days_to_next"] <= 730].set_index("days_to_next")["drivers"].reindex(range(0, 731), fill_value=0).cumsum()
        rc_cond = pd.DataFrame({"day": range(0, 366)})
        rc_cond["away"] = _n_rc - _h.loc[rc_cond["day"]].values
        rc_cond["In the next year"] = (_h.loc[rc_cond["day"] + 365].values - _h.loc[rc_cond["day"]].values) / rc_cond["away"] * 100
        rc_cond["In the next 30 days"] = (_h.loc[rc_cond["day"] + 30].values - _h.loc[rc_cond["day"]].values) / rc_cond["away"] * 100
        P_ = lambda d_, c_="In the next year": float(rc_cond.loc[rc_cond["day"] == d_, c_].iloc[0])
        PTS = [7, 30, 60, 90, 120, 150, 180, 270, 365]
        rc_long = rc_cond.melt(id_vars=["day", "away"], value_vars=["In the next year", "In the next 30 days"], var_name="s", value_name="pct")
        mk_ = rc_long[rc_long["day"].isin(PTS)]
        wb_ = pd.DataFrame({"x": [WB_DAYS], "y": [62], "t": [f"winback line: {WB_DAYS} days"]})
        sc_ = alt.Scale(domain=["In the next year", "In the next 30 days"], range=[BLUE, GREEN])
        col_ = alt.Color("s:N", scale=sc_,
                         legend=alt.Legend(title=None, orient="top-right"))
        ch_ = alt.layer(
            alt.Chart(wb_).mark_rule(color=AMBER, strokeDash=[5, 4], strokeWidth=2).encode(x="x:Q"),
            alt.Chart(wb_).mark_text(align="left", dx=6, fontSize=12, fontWeight="bold", color=AMBER).encode(x="x:Q", y="y:Q", text="t:N"),
            alt.Chart(rc_long).mark_line(strokeWidth=3).encode(
                x=alt.X("day:Q", title="Days since their last charge", scale=alt.Scale(domain=[0, 365], nice=False),
                        axis=alt.Axis(values=[0, 30, 60, 90, 120, 180, 270, 365])),
                y=alt.Y("pct:Q", title="% who charge again", scale=alt.Scale(domain=[0, 100])), color=col_,
                tooltip=[alt.Tooltip("day:Q", title="Days without charging"), alt.Tooltip("s:N", title="Charge again"),
                         alt.Tooltip("pct:Q", title="%", format=".0f")]),
            alt.Chart(mk_).mark_circle(size=50).encode(x="day:Q", y="pct:Q", color=alt.Color("s:N", scale=sc_, legend=None)),
            alt.Chart(mk_[mk_["day"].isin([30, 90, 120, 180, 270, 365])]).mark_text(dy=-11, fontSize=11, fontWeight="bold", color="#e8eaed").encode(
                x="day:Q", y="pct:Q", text=alt.Text("pct:Q", format=".0f")),
        )
        # Existing Uber drivers (same group as the cost table): days since their last partner-site charge before joining
        _ud = _mr[["vehicle_identifier", "first_uber_at"]].merge(drivers[["vehicle_identifier", "last_before_at"]], on="vehicle_identifier", how="left")
        _away = (pd.to_datetime(_ud["first_uber_at"], format="ISO8601") - pd.to_datetime(_ud["last_before_at"], format="ISO8601")).dt.days
        aw_ = [("Up to 30 days", int((_away <= 30).sum()), GREEN), ("31–90 days", int(((_away > 30) & (_away <= 90)).sum()), AMBER),
               (f"91–{WB_DAYS - 1} days", int(((_away > 90) & (_away < WB_DAYS)).sum()), AMBER),
               (f"{WB_DAYS}+ days · likely winbacks", int(((_away >= WB_DAYS) | _away.isna()).sum()), RED)]   # no partner-site charge ever = winback
        c_l, c_r = st.columns([1.6, 1.2], gap="large")
        with c_l:
            st.altair_chart(style_chart(ch_, 300), width="stretch")
        with c_r:
            th3 = f"padding:4px 8px;font-size:11px;color:{MUTED};font-weight:600;text-align:right"
            td3 = "padding:4px 8px;text-align:right;border-top:1px solid rgba(128,128,128,0.2)"
            rows_a = ""
            for d_ in PTS:
                hl_ = ";background:rgba(245,166,35,0.14)" if d_ == WB_DAYS else ""
                rows_a += (f'<tr><td style="{td3};text-align:left{hl_}">{d_} days</td>'
                           f'<td style="{td3};font-weight:700;color:{GREEN}{hl_}">{P_(d_, "In the next 30 days"):.0f}%</td>'
                           f'<td style="{td3};color:{BLUE}{hl_}">{P_(d_):.0f}%</td></tr>')
            render(f'<table style="border-collapse:collapse;width:100%;font-size:13px"><thead><tr>'
                   f'<th style="{th3};text-align:left">Days without charging</th><th style="{th3}">Charge again in the next 30 days</th>'
                   f'<th style="{th3}">Charge again in the next year</th></tr></thead><tbody>{rows_a}</tbody></table>'
                   f'<div style="font-size:13px;font-weight:600;margin-top:14px">Existing Uber drivers: days since their last partner-site charge when they joined</div>'
                   f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:6px">'
                   + "".join(f'<div style="{CARD}padding:8px 10px;border-top:3px solid {c_}"><div style="font-size:11px;color:{MUTED}">{l_}</div>'
                             f'<div style="font-size:20px;font-weight:700">{n_}</div></div>' for l_, n_, c_ in aw_)
                   + '</div>')
        li_ = "margin:3px 0"
        # Dormant-pool check (since launch): drivers away 180-730 days at launch, partner metros, vs the same dates last year
        dorm_txt = ""
        if not dormant.empty:
            _g = dormant.astype({"yr": int, "pool": float, "returned": float, "returned_uber": float}).groupby("yr")[["pool", "returned", "returned_uber"]].sum()
            if {LAUNCH_DATE.year - 1, LAUNCH_DATE.year} <= set(_g.index) and _g["pool"].min() > 0:
                r26, r25 = (_g.loc[y_, "returned"] / _g.loc[y_, "pool"] * 100 for y_ in (LAUNCH_DATE.year, LAUNCH_DATE.year - 1))
                dorm_txt = (f'<div style="{li_}"><b style="color:#e8eaed">Since {LAUNCH_DATE:%b %d}:</b> {r26:.1f}% of {_g.loc[LAUNCH_DATE.year, "pool"]:,.0f} drivers away {WB_DAYS}+ days '
                            f'charged again, vs {r25:.1f}% over the same dates last year ({int(_g.loc[LAUNCH_DATE.year, "returned_uber"])} on the Uber plan).</div>')
        render(f'<div style="font-size:12px;color:{MUTED};margin-top:10px;line-height:1.5">'
               f'<div style="{li_}"><b style="color:#e8eaed">Read it:</b> {WB_DAYS} days without charging &rarr; '
               f'{P_(WB_DAYS, "In the next 30 days"):.0f}% charge again in the next 30 days, {P_(WB_DAYS):.0f}% in the next year.</div>'
               f'<div style="{li_}"><b style="color:#e8eaed">Why {WB_DAYS} days:</b> past that, fewer than 1 in 10 come back within 30 days on their own, '
               f'so a return is likely due to Uber (a winback).</div>' + dorm_txt + '</div>')

# ── 3c. Time of use: when Uber drivers charge ─────────────────
# Price periods drivers see (Pacific time) and the listed $/kWh in each metro. Update here if the schedule changes.
TOU_PERIODS = [("Overnight", "12:00 – 7:59 am"), ("Daytime", "8:00 am – 1:59 pm"),
               ("Peak", "2:00 – 9:59 pm"), ("Late evening", "10:00 – 11:59 pm")]
TOU_RATES = {"San Diego":        {"Overnight": 0.29, "Daytime": 0.34, "Peak": 0.51, "Late evening": 0.34},
             "Los Angeles / OC": {"Overnight": 0.29, "Daytime": 0.34, "Peak": 0.56, "Late evening": 0.31},
             "SF Bay Area":      {"Overnight": 0.29, "Daytime": 0.33, "Peak": 0.48, "Late evening": 0.33}}
# Uber plan price periods shade the chart: cheapest (Overnight) green, Peak red, the rest grey
PER_COL = {"Overnight": GREEN, "Daytime": GREY, "Peak": RED, "Late evening": GREY}
PER_HRS = {"Overnight": (0, 8), "Daytime": (8, 14), "Peak": (14, 22), "Late evening": (22, 24)}
uber_period = lambda h: next(t for t, (a_, b_) in PER_HRS.items() if a_ <= h < b_)


def hr_lbl(h):
    h = int(h) % 24
    return "12am" if h == 0 else f"{h}am" if h < 12 else "12pm" if h == 12 else f"{h - 12}pm"


st.markdown("")
with st.container(key="tou_card", border=False):
    card_title("When Uber drivers charge",
               "kWh by hour of day (Pacific time), shaded by the Uber plan&rsquo;s price periods, with the profit the network makes per kWh in each")
    tu = tou[tou["metro"].isin([m for m in sel_metros if m in UTIL_TOU])].copy()
    for c_ in ("sessions", "kwh", "revenue"):
        tu[c_] = tu[c_].astype(float)
    if "hr" not in tu.columns or tu.empty:
        st.caption("Time-of-use data appears after the next refresh.")
    else:
        tu["hr"], tu["wknd"] = tu["hr"].astype(int), tu["wknd"].astype(int)
        tu["energy_cost"] = tu["energy_cost"].astype(float) if "energy_cost" in tu.columns else float("nan")
        REG_COL = "#e9c46a"  # = Existing regular customers elsewhere on the dashboard
        GROUPS = [("Existing", "Before", "Existing Uber drivers · 30 days before joining", BLUE, [5, 4]),
                  ("Existing", "Since", "Existing Uber drivers · since joining", BLUE, []),
                  ("Regular", "Before", "Not on Uber · 30 days before launch", REG_COL, [5, 4]),
                  ("Regular", "Since", "Not on Uber · since launch", REG_COL, []),
                  ("New", "Since", "New Uber drivers · since joining", TEAL, [])]
        grp = lambda df, dt, per: df[(df["driver_type"] == dt) & (df["period"] == per)]
        # Uber plan charges since launch by price period (hour in Pacific time): paid, energy cost, profit per kWh
        _us = s[["metro", "start_date_utc", "kwh", "revenue", "energy_cost"]].copy()
        _us["energy_cost"] = _us["energy_cost"].astype(float)
        _us["per"] = (pd.to_datetime(_us["start_date_utc"], format="ISO8601", utc=True)
                      .dt.tz_convert("America/Los_Angeles").dt.hour.map(uber_period))
        per_econ = _us.groupby(["metro", "per"])[["kwh", "revenue", "energy_cost"]].sum()

        # ── Chart: one metro at a time ──
        m_in = [m for m in sel_metros if m in UTIL_TOU]
        c_chart, c_key = st.columns([3, 1], gap="large")
        with c_key:
            m_pick = st.segmented_control("Metro", m_in, default=m_in[0], key="tou_metro",
                                          format_func=lambda m: METRO_SHORT.get(m, m), label_visibility="collapsed") or m_in[0]
        tm = tu[tu["metro"] == m_pick]

        def per_profit(m, t):
            if (m, t) not in per_econ.index or not per_econ.loc[(m, t), "kwh"]:
                return None
            r_ = per_econ.loc[(m, t)]
            return {"paid": r_["revenue"] / r_["kwh"], "cost": r_["energy_cost"] / r_["kwh"],
                    "profit": (r_["revenue"] - r_["energy_cost"]) / r_["kwh"]}
        bands = pd.DataFrame([{"a": a_, "b": b_, "per": t, "lbl": (f"{t} " if b_ - a_ >= 4 else "") + f"${TOU_RATES[m_pick][t]:.2f}",
                               "pr": "" if per_profit(m_pick, t) is None else f"profit ${per_profit(m_pick, t)['profit']:.2f}"}
                              for t, (a_, b_) in PER_HRS.items()])
        CHART_GROUPS = [g for g in GROUPS if g[:2] != ("Regular", "Before")]   # keep the chart to 4 lines
        lines = []
        for dt, per, lbl, col, dash in CHART_GROUPS:
            g = grp(tm, dt, per).groupby("hr")["kwh"].sum().reindex(range(24), fill_value=0)
            if g.sum():
                lines += [{"x": h + 0.5, "share": v / g.sum() * 100, "who": lbl, "hour": f"{hr_lbl(h)}–{hr_lbl(h + 1)}"} for h, v in g.items()]
        lines = pd.DataFrame(lines)
        y_top = float(lines["share"].max() or 1) * 1.25 if len(lines) else 10
        bands["y"] = y_top
        dom = [g[2] for g in CHART_GROUPS]
        per_scale = alt.Scale(domain=list(PER_COL), range=list(PER_COL.values()))
        with c_chart:
            st.altair_chart(style_chart(alt.layer(
                alt.Chart(bands).mark_rect().encode(
                    x=alt.X("a:Q", title=None, scale=alt.Scale(domain=[0, 24], nice=False),
                            axis=alt.Axis(values=list(range(0, 25, 3)), labelExpr="datum.value % 24 == 0 ? '12am' : datum.value < 12 ? datum.value + 'am' : datum.value == 12 ? '12pm' : (datum.value - 12) + 'pm'")),
                    x2="b:Q", color=alt.Color("per:N", scale=per_scale, legend=None),
                    opacity=alt.Opacity("per:N", scale=alt.Scale(domain=list(PER_COL), range=[0.2, 0.08, 0.2, 0.08]), legend=None)),
                alt.Chart(bands).mark_text(baseline="top", dy=4, fontSize=11, fontWeight="bold").encode(
                    x=alt.X("mid:Q"), y=alt.Y("y:Q"), text="lbl:N", color=alt.Color("per:N", scale=per_scale, legend=None)
                ).transform_calculate(mid="(datum.a + datum.b) / 2"),
                alt.Chart(bands).mark_text(baseline="top", dy=20, fontSize=11).encode(
                    x=alt.X("mid:Q"), y=alt.Y("y:Q"), text="pr:N", color=alt.Color("per:N", scale=per_scale, legend=None)
                ).transform_calculate(mid="(datum.a + datum.b) / 2").transform_filter("datum.b - datum.a >= 4"),
                alt.Chart(lines).mark_line(strokeWidth=2.4, interpolate="monotone").encode(
                    x="x:Q",
                    y=alt.Y("share:Q", title="% of the group's kWh", scale=alt.Scale(domain=[0, y_top])),
                    stroke=alt.Stroke("who:N", title=None, scale=alt.Scale(domain=dom, range=[g[3] for g in CHART_GROUPS]),
                                      legend=alt.Legend(labelLimit=360, columns=2, symbolStrokeWidth=3)),
                    strokeDash=alt.StrokeDash("who:N", title=None, scale=alt.Scale(domain=dom, range=[g[4] for g in CHART_GROUPS])),
                    tooltip=[alt.Tooltip("who:N", title="Group"), alt.Tooltip("hour:N", title="Hour (Pacific)"),
                             alt.Tooltip("share:Q", title="% of kWh", format=".1f")]),
            ).resolve_scale(color="independent"), 300), width="stretch")
        with c_key:
            # Key: this metro's Uber plan profit per kWh by price period, and existing drivers' Peak share before vs since
            ex_b, ex_s_ = grp(tm, "Existing", "Before"), grp(tm, "Existing", "Since")
            pk_ = lambda g: (g.loc[g["tou"] == "Peak", "kwh"].sum() / g["kwh"].sum() * 100) if g["kwh"].sum() else float("nan")
            kc = "text-align:right;padding:3px 0 3px 8px;white-space:nowrap"
            key_rows = ""
            for t, (a_, b_) in PER_HRS.items():
                e_ = per_profit(m_pick, t)
                key_rows += (f'<tr><td style="padding:3px 0"><span style="display:inline-block;width:10px;height:10px;border-radius:3px;'
                             f'background:{PER_COL[t]};opacity:.8;margin-right:6px"></span>{t}'
                             f'<div style="font-size:11px;color:{MUTED};padding-left:16px">{hr_lbl(a_)}&ndash;{hr_lbl(b_)}</div></td>'
                             + ("".join(f'<td style="{kc};color:{MUTED}">${e_[k]:.2f}</td>' for k in ("paid", "cost"))
                                + f'<td style="{kc}"><b style="color:{GREEN if e_["profit"] >= 0 else RED}">${e_["profit"]:.2f}</b></td>'
                                if e_ else f'<td colspan="3" style="{kc};color:{MUTED}">&mdash;</td>') + '</tr>')
            render(f'<div style="font-size:13px;line-height:1.4;padding:12px 14px;border-left:3px solid {AMBER};'
                   f'background:rgba(242,163,58,0.08);border-radius:6px;margin-top:8px">'
                   f'<div style="font-weight:600">{m_pick}: profit per kWh</div>'
                   f'<div style="font-size:12px;color:{MUTED}">Uber plan charges since launch</div>'
                   f'<table style="width:100%;border-collapse:collapse;margin-top:6px"><tr style="font-size:11px;color:{MUTED}">'
                   f'<td></td><td style="{kc}">Paid</td><td style="{kc}">Cost</td><td style="{kc}">Profit</td></tr>{key_rows}</table>'
                   + (f'<div style="margin-top:12px;font-size:12px;color:{MUTED}">Existing Uber drivers\' share of kWh at Peak (2&ndash;10pm) here</div>'
                      f'<div style="font-size:20px;font-weight:700">{pk_(ex_b):.0f}% &rarr; <span style="color:{BLUE}">{pk_(ex_s_):.0f}%</span></div>'
                      if not (pd.isna(pk_(ex_b)) or pd.isna(pk_(ex_s_))) else "")
                   + '</div>')

        # ── Grid: share of kWh by price period, every selected metro; paid, energy cost and profit per kWh below ──
        def econ(dt, per):
            g = grp(tu, dt, per)
            k = g["kwh"].sum()
            if not k:
                return None
            paid, cost = g["revenue"].sum() / k, g["energy_cost"].sum() / k
            return {"paid": paid, "cost": cost, "margin": paid - cost}

        def p_share(dt, per):
            g = grp(tu, dt, per).groupby("tou")["kwh"].sum()
            return (g / g.sum() * 100) if g.sum() else g

        shares = {(dt, per): p_share(dt, per) for dt, per, *_ in GROUPS}
        ec = {(dt, per): econ(dt, per) for dt, per, *_ in GROUPS}
        top = max([float(v.max()) for v in shares.values() if not v.empty] or [1]) or 1

        def rate_txt(t):
            r = sorted({TOU_RATES[m][t] for m in m_in if m in TOU_RATES})
            return "" if not r else (f"${r[0]:.2f}" if len(r) == 1 else f"${r[0]:.2f}&ndash;{r[-1]:.2f}")

        hd = "padding:8px 10px;font-size:12px;color:" + MUTED + ";text-align:center;font-weight:600"
        head = (f'<th style="{hd};text-align:left">Time of day &middot; Uber plan price</th>' + "".join(
            f'<th style="{hd}"><span style="color:{c}">{lbl.split(" · ")[0]}</span><br><span style="font-weight:400">{lbl.split(" · ")[1]}</span></th>'
            for _, _, lbl, c, _ in GROUPS))
        body = ""
        for t, hrs in TOU_PERIODS:
            cells = ""
            for dt, per, _, col, _ in GROUPS:
                v = float(shares[(dt, per)].get(t, 0.0)) if not shares[(dt, per)].empty else 0.0
                a_ = 0.10 + 0.75 * v / top
                hexc = col.lstrip("#")
                rgb = ",".join(str(int(hexc[i:i + 2], 16)) for i in (0, 2, 4))
                note = "&nbsp;"
                if per == "Since" and not shares.get((dt, "Before"), pd.Series(dtype=float)).empty:
                    note = f'was {float(shares[(dt, "Before")].get(t, 0.0)):.0f}%'
                cells += (f'<td style="padding:4px"><div style="background:rgba({rgb},{a_:.2f});border-radius:10px;padding:10px 6px;'
                          f'text-align:center"><div style="font-size:21px;font-weight:700">{v:.0f}%</div>'
                          f'<div style="font-size:11px;opacity:.85;height:15px">{note}</div></div></td>')
            body += (f'<tr><td style="padding:6px 10px;white-space:nowrap"><div style="font-weight:{700 if t == "Peak" else 600}">'
                     f'<span style="display:inline-block;width:9px;height:9px;border-radius:2px;background:{PER_COL[t]};margin-right:6px"></span>{t}</div>'
                     f'<div style="font-size:12px;color:{MUTED}">{hrs} &middot; {rate_txt(t)}/kWh</div></td>{cells}</tr>')
        mrow = lambda lbl_, sub_, f: (f'<tr style="border-top:1px solid rgba(128,128,128,0.3)"><td style="padding:8px 10px">'
                                      f'<div style="font-weight:600">{lbl_}</div><div style="font-size:11px;color:{MUTED}">{sub_}</div></td>'
                                      + "".join(f'<td style="padding:8px 4px;text-align:center;font-size:15px">{f(ec[(dt, per)])}</td>'
                                                for dt, per, *_ in GROUPS) + "</tr>")
        body += (mrow("Paid / kWh", "what they paid, any plan", lambda e: "&mdash;" if e is None else f'${e["paid"]:.3f}')
                 + mrow("Energy cost / kWh", "each partner site&rsquo;s utility rate for the hour", lambda e: "&mdash;" if e is None else f'${e["cost"]:.3f}')
                 + mrow("Profit / kWh", "paid &minus; energy cost &middot; selected metros pooled",
                        lambda e: "&mdash;" if e is None else f'<b style="color:{GREEN if e["margin"] >= 0 else RED}">${e["margin"]:.3f}</b>'))
        render(f'<table style="width:100%;border-collapse:collapse;border-spacing:0;table-layout:fixed;margin-top:8px">'
               f'<colgroup><col style="width:22%"><col><col><col><col><col></colgroup><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>')

        # One plain takeaway (all selected metros): price-period shift, then what it did to profit per kWh
        pk = lambda dt, per: float(shares[(dt, per)].get("Peak", 0.0)) if not shares[(dt, per)].empty else 0.0
        eb, es = ec[("Existing", "Before")], ec[("Existing", "Since")]
        if eb and es:
            reg_moved = pk("Regular", "Since") - pk("Regular", "Before")
            render(f'<div style="font-size:13px;color:{MUTED};margin-top:10px">Existing Uber drivers moved charging '
                   f'{"out of" if pk("Existing", "Since") < pk("Existing", "Before") else "into"} peak '
                   f'({pk("Existing", "Before"):.0f}% &rarr; {pk("Existing", "Since"):.0f}%). Their profit per kWh went from '
                   f'${eb["margin"]:.3f} to ${es["margin"]:.3f}: they pay ${eb["paid"] - es["paid"]:.3f} less per kWh, '
                   f'and cheaper hours save only ${eb["cost"] - es["cost"]:.3f}. '
                   + ("Customers not on Uber didn't change, so the shift isn't seasonal." if abs(reg_moved) < 2 else
                      f"Customers not on Uber also moved ({pk('Regular', 'Before'):.0f}% &rarr; {pk('Regular', 'Since'):.0f}%), so part of it may be seasonal.")
                   + '</div>')

        with st.expander("Utility rates by site (utility rate file)", icon=":material/bolt:"):
            th_ = f"padding:5px 10px;font-size:12px;color:{MUTED};text-align:left;font-weight:600;vertical-align:bottom"
            td_ = "padding:6px 10px;border-top:1px solid rgba(128,128,128,0.2);vertical-align:top"
            if util_src.empty:
                st.caption("Site rates not loaded.")
            else:
                def season_txt(r, sz):
                    # "Peak 4pm-9pm $0.39" lines as written in the rate file; "all hours" = one rate all day
                    if str(r[f"{sz}_on_peak"]).strip().lower() == "all hours":
                        return f"All hours <b>${float(r[f'{sz}_on_peak_price']):.2f}</b>"
                    out = []
                    for k_, nm in (("on", "Peak"), ("mid", "Mid"), ("off", "Off-peak")):
                        h_, p_ = r[f"{sz}_{k_}_peak"], r[f"{sz}_{k_}_peak_price"]
                        if pd.isna(h_) or pd.isna(p_):
                            continue
                        p_ = str(p_).strip()
                        p_txt = re.sub(r"\d*\.\d+", lambda m_: f"${float(m_[0]):.2f}", p_).replace("/", " / ").replace("  ", " ")
                        out.append(f'{nm} <span style="color:{MUTED}">{h_}</span> <b>{p_txt}</b>')
                    return "<br>".join(out)
                u_ = (util_src.groupby(["utility_name"], dropna=False)
                      .agg(metro=("pilot_city", "first"), sites=("site_id", "nunique"), r=("site_id", "first")).reset_index())
                first_ = util_src.drop_duplicates("utility_name").set_index("utility_name")
                u_ = u_.sort_values(["metro", "sites"], ascending=[True, False])
                rows_ = "".join(
                    f'<tr><td style="{td_}"><b>{u.utility_name}</b><div style="font-size:11px;color:{MUTED}">{u.metro} &middot; {u.sites} site{"s" if u.sites != 1 else ""}</div></td>'
                    f'<td style="{td_}">{season_txt(first_.loc[u.utility_name], "winter")}</td>'
                    f'<td style="{td_}">{season_txt(first_.loc[u.utility_name], "summer")}</td></tr>'
                    for u in u_.itertuples())
                render(f'<table style="border-collapse:collapse;font-size:12px;width:100%"><thead><tr><th style="{th_}">Utility</th>'
                       f'<th style="{th_}">Oct&ndash;May $/kWh</th><th style="{th_}">Jun&ndash;Sep $/kWh</th></tr></thead><tbody>{rows_}</tbody></table>'
                       + note_rows([("Source", "Energy rates only (illustrative), costed by each charge&rsquo;s site, start hour and season.")]))


# ── 4. Uber sites: are Uber drivers adding volume or crowding out regular users? ──
st.markdown("")
GEN_COLOR = "#e9c46a"  # = Existing regular customers
REST_COLOR = GREY
x_dates = alt.X("date:T", title=None, axis=alt.Axis(format="%b %d", tickCount=6, labelAngle=0))


def launch_rule(y_top=None):
    rule = alt.Chart(pd.DataFrame({"date": [launch_ts]})).mark_rule(color=AMBER, strokeDash=[4, 4]).encode(x="date:T")
    return rule.encode(tooltip=alt.value(None))


def chg_pill(v, neutral=False):
    if pd.isna(v):
        return ""
    txt = f"{v:+.1f}%" if abs(v) < 10 else f"{v:+.0f}%"
    # Grey when it's a difference between groups (not a change over time) or too small to matter (under 1%)
    if neutral or abs(v) < 1:
        return pill(txt, GREY, "rgba(128,128,128,0.2)")
    return pill(txt, GREEN if v >= 0 else RED, "rgba(60,207,145,0.18)" if v >= 0 else "rgba(255,107,107,0.15)")


# Matched non-partner sites and last year: regular kWh per day, 30 days before launch vs since launch (through yesterday)
matched["session_date"] = pd.to_datetime(matched["session_date"])
for c_ in ("reg_kwh", "reg_visits"):
    matched[c_] = matched[c_].astype(float)
mt_piv = matched.pivot_table(index="session_date", columns="grp", values="reg_kwh", aggfunc="sum")
mt_piv = mt_piv[mt_piv.index <= pd.Timestamp(last_full_day)]
MT_GROUPS = ["Partner sites", "Matched sites", "Partner sites, last year"]
mt_piv = mt_piv.reindex(columns=MT_GROUPS)
mt_pre = mt_piv[(mt_piv.index < launch_ts) & (mt_piv.index >= launch_ts - pd.Timedelta(days=BASELINE_DAYS))]
mt_post = mt_piv[mt_piv.index >= launch_ts]
mt_chg = {g: chg(mt_post[g].mean(), mt_pre[g].mean()) if len(mt_post) and len(mt_pre) else float("nan") for g in MT_GROUPS}

with st.container(key="market_card", border=False):
    # Lead with the answer, three supporting numbers, and the methodology in a dropdown
    if pd.isna(did):
        render('<div style="font-size:17px;font-weight:600">Are Uber drivers adding volume, or crowding out regular customers?</div>'
               '<div style="font-size:15px;margin-top:8px">No post-launch data yet.</div>')
    else:
        reg_pv = lambda ix: daily_seg.loc[ix, GEN_SEGS].values.sum() / drv_seg.loc[ix, GEN_SEGS].values.sum() if len(ix) else float("nan")
        pv_pre, pv_post = reg_pv(pre_ix), reg_pv(post_ix)
        pv_chg = chg(pv_post, pv_pre)
        wait_pre = pct(cw_pre["took_last_waiting"].sum(), cw_pre["sessions"].sum()) if cw_pre["sessions"].sum() else float("nan")
        no_crowding = uber_kwh_share < 2 and abs(pv_chg) < 2 and not (uber_rate_q > wait_pre)
        headline = ("No sign Uber drivers are crowding out regular customers" if no_crowding
                    else "Possible crowding out: check the details below")

        def m_tile(label, value, sub):
            return (f'<div style="{CARD}padding:12px 16px;min-width:0"><div style="font-size:13px;color:{MUTED};font-weight:600">{label}</div>'
                    f'<div style="font-size:26px;font-weight:700;line-height:1.2;margin-top:2px">{value}</div>'
                    f'<div style="font-size:12px;color:{MUTED}">{sub}</div></div>')
        render(f'<div style="font-size:17px;font-weight:600">Are Uber drivers adding volume, or crowding out regular customers?</div>'
               f'<div style="font-size:20px;font-weight:700;margin:8px 0 10px;color:{GREEN if no_crowding else AMBER}">{headline}</div>'
               '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px">'
               + m_tile("Uber's share of partner-site kWh", f"{uber_kwh_share:.1f}%", "since launch")
               + m_tile("Regular customers' kWh per visit", "unchanged" if abs(pv_chg) < 1 else f"{pv_chg:+.1f}%",
                        f"{pv_pre:,.1f} &rarr; {pv_post:,.1f} kWh &middot; 30 days before launch &rarr; since")
               + m_tile("Times a regular driver likely waited", f"{int(crowd_n)}",
                        f"{uber_rate_q:.1f}% of Uber sessions &middot; {wait_pre:.1f}% for everyone before launch")
               + "</div>")
        render('<div style="height:14px"></div>')   # breathing room above the dropdown
        with st.expander("How this is measured", icon=":material/info:"):
            eff = mt_chg["Partner sites"] - mt_chg["Matched sites"]
            fmt_ = lambda v: "&mdash;" if pd.isna(v) else f"{v:+.1f}%"
            td_ = "padding:6px 10px;text-align:right"
            render(f'<div style="font-size:13px;font-weight:600;margin-bottom:4px">Regular customers\' kWh per day, '
                   f'30 days before launch &rarr; since launch</div>'
                   f'<div style="overflow-x:auto"><table style="border-collapse:collapse;font-size:14px;min-width:420px">'
                   f'<thead><tr style="color:{MUTED};font-size:12px"><th style="text-align:left;padding:6px 10px"></th>'
                   f'<th style="{td_}">Partner sites</th><th style="{td_}">Similar sites</th><th style="{td_}">Same weeks last year</th></tr></thead>'
                   f'<tbody><tr style="border-top:1px solid rgba(128,128,128,0.25)"><td style="padding:6px 10px">Change</td>'
                   f'<td style="{td_};font-weight:700">{fmt_(mt_chg["Partner sites"])}</td><td style="{td_}">{fmt_(mt_chg["Matched sites"])}</td>'
                   f'<td style="{td_}">{fmt_(mt_chg["Partner sites, last year"])}</td></tr></tbody></table></div>'
                   + (f'<div style="font-size:13px;margin-top:6px">Partner sites are <b>{abs(eff):.1f}% {"behind" if eff < 0 else "ahead of"}</b> similar sites. '
                      f'Uber is only {uber_kwh_share:.1f}% of partner-site kWh, so it can\'t explain a gap that size. '
                      + (f'Regular charging changed {da_busy:+.1f}% at the busiest third of Uber sites vs {da_quiet:+.1f}% at the quietest'
                         + (", so it isn\'t Uber." if da_ok else ", so watch the busiest sites.") if not pd.isna(da_busy) else "")
                      + '</div>'
                      if not pd.isna(eff) else "")
                   + note_rows([("Similar sites", "3 non-partner sites per partner site with similar kWh and trend before launch."),
                                ("Likely waited", "An Uber session took the last free charger and a regular driver plugged in &le;5 min after it ended.")], 10))

    # New customers per day: first-ever network sessions at partner sites (and how many came through Uber) vs rest of CA
    first_rest = piv(sg_rest, "first_sessions")
    fpd = lambda df, ix, cols_: df.loc[ix, cols_].values.sum() / len(ix) if len(ix) else float("nan")
    # Uber ID.4s are left out: Uber issues a new ID every session, so every one looks like a first-time customer
    NO_ID4 = [c for c in ALL_SEGS if c != "Uber ID.4"]
    p_pre, p_post = fpd(first_seg, pre_ix, NO_ID4), fpd(first_seg, post_ix, NO_ID4)
    p_uber = fpd(first_seg, post_ix, ["New Uber drivers"])
    r_pre = fpd(first_rest, first_rest.index[is_pre(first_rest.index)], ALL_SEGS)
    r_post = fpd(first_rest, first_rest.index[first_rest.index >= launch_ts], ALL_SEGS)
    # "New network customers per day" tile removed Dec 2 (not needed); the numbers above are kept for the hidden deep dive

    # Deep dive hidden for now (Dec 2): it added confusion. Set SHOW_GROUP_DEEP_DIVE = True to bring it back.
    if SHOW_GROUP_DEEP_DIVE:
        with st.expander("Deep dive: kWh by customer group, and vs similar sites & last year", icon=":material/insights:"):
            # Four groups: kWh per charging day before vs since launch. Uber groups are compared with the matching regular group before launch.
            pre_ref = {"New Uber drivers": "New general users", "Existing Uber drivers": "Existing general users",
                       "New general users": "New general users", "Existing general users": "Existing general users"}
            subs = {"New Uber drivers": "vs new regular customers before launch", "Existing Uber drivers": "vs existing regular customers before launch",
                    "New general users": "first 30 days after their first network session", "Existing general users": "everyone else not on the Uber plan"}
            per_dd = lambda ix, seg: (daily_seg.loc[ix, seg].sum() / drv_seg.loc[ix, seg].sum()) if len(ix) and drv_seg.loc[ix, seg].sum() else float("nan")
            rev_dd = lambda ix, seg: (rev_seg.loc[ix, seg].sum() / drv_seg.loc[ix, seg].sum()) if len(ix) and drv_seg.loc[ix, seg].sum() else float("nan")
            series_dd = (daily_seg / drv_seg.where(drv_seg > 0))
            win = series_dd[series_dd.index >= launch_ts - pd.Timedelta(days=BASELINE_DAYS)]
            y_max = max(float(win[[c for c in ALL_SEGS if c != "Uber ID.4"]].max().max() or 0), 1) * 1.1
            render(f'<div style="font-size:13px;color:{MUTED};margin:18px 0 8px">kWh per charging day (one driver charging on one day): '
                   f'30 days before launch &rarr; since launch</div>')
            cols = st.columns(4, gap="small")
            for col, seg in zip(cols, ["New Uber drivers", "Existing Uber drivers", "New general users", "Existing general users"]):
                color = SEG_COLORS[seg]
                before, after = per_dd(pre_ix, pre_ref[seg]), per_dd(post_ix, seg)
                with col:
                    with st.container(key=f"seg_{seg.replace(' ', '_')}", border=False):
                        render(f"""<div style="border-top:3px solid {color};padding-top:10px">
        <div style="font-size:13px;font-weight:600;color:{color}">{SEG_LABEL[seg]}</div>
        <div style="font-size:12px;color:{MUTED}">{subs[seg]}</div>
        <div style="display:flex;gap:18px;margin-top:6px;align-items:flex-end">
        <div><div style="font-size:11px;color:{MUTED}">{"Comparison group" if seg in UBER_SEGS else "Before launch"}</div>
        <div style="font-size:18px;color:{MUTED}">{before:,.1f}</div></div>
        <div><div style="font-size:11px;color:{MUTED}">Since launch</div>
        <div style="font-size:26px;font-weight:700;line-height:1.1">{after:,.1f} {chg_pill(chg(after, before), neutral=seg in UBER_SEGS)}</div></div></div>
        <div style="font-size:12px;color:{MUTED};margin-top:2px">kWh per charging day &middot; ${rev_dd(post_ix, seg):,.2f} per charging day</div></div>""")
                        ser = win.loc[win.index >= launch_ts, seg]   # same time range on all four charts
                        dfc = ser.rename("kwh").reset_index().rename(columns={"session_date": "date"}).dropna()
                        if len(dfc):
                            area = alt.Chart(dfc).mark_area(color=color, opacity=0.18, line={"color": color, "strokeWidth": 2.5}).encode(
                                x=x_dates, y=alt.Y("kwh:Q", title=None, axis=alt.Axis(tickCount=4), scale=alt.Scale(domain=[0, y_max])),
                                tooltip=[alt.Tooltip("date:T", title="Date", format="%b %d"), alt.Tooltip("kwh:Q", title="kWh / charging day", format=",.1f")])
                            ref = alt.Chart(pd.DataFrame({"y": [before]})).mark_rule(color=GREY, strokeDash=[4, 4]).encode(y="y:Q", tooltip=alt.value(None))
                            st.altair_chart(style_chart(alt.layer(area, ref), 140), width="stretch")
            render(f'<div style="font-size:12px;color:{MUTED};margin-top:-4px">Daily since launch. Dashed line = the left-hand number. '
                   f'Uber cards compare with the matching regular group in the 30 days before launch.</div>')

            # Daily kWh by group, stacked: before launch there are only regular customers
            stack = (daily_seg[daily_seg.index >= launch_ts - pd.Timedelta(days=BASELINE_DAYS)][ALL_SEGS]
                     .reset_index().rename(columns={"session_date": "date"}).melt(id_vars="date", var_name="seg", value_name="kwh"))
            stack["group"] = stack["seg"].map(SEG_LABEL)
            stack["order"] = stack["seg"].map({s_: i for i, s_ in enumerate(ALL_SEGS)})
            dom = [SEG_LABEL[s_] for s_ in ALL_SEGS]
            rng = [SEG_COLORS[s_] for s_ in ALL_SEGS]
            render(f'<div style="font-size:13px;color:{MUTED};margin-top:10px">Daily kWh at partner sites, by group</div>')
            st.altair_chart(style_chart(alt.layer(
                alt.Chart(stack).mark_area(opacity=1, line={"color": "#1e1e1e", "strokeWidth": 0.5}).encode(
                    x=x_dates, y=alt.Y("kwh:Q", title="kWh", stack=True, axis=alt.Axis(format="~s")),
                    color=alt.Color("group:N", title=None, scale=alt.Scale(domain=dom, range=rng),
                                    legend=alt.Legend(orient="top", columns=3, symbolType="square")),
                    order=alt.Order("order:Q"),
                    tooltip=[alt.Tooltip("date:T", format="%b %d"), "group:N", alt.Tooltip("kwh:Q", format=",.0f")]),
                launch_rule()), 280), width="stretch")

            # Partner sites vs rest of CA: regular customers' daily kWh as % of their own 4-week baseline (7-day average)
            def idx(series, ix_pre):
                b = series.loc[ix_pre].mean() if len(ix_pre) else float("nan")
                return (series.rolling(7, min_periods=7).mean() / b - 1) * 100
            mt_pre_ix = mt_piv.index[(mt_piv.index < launch_ts) & (mt_piv.index >= launch_ts - pd.Timedelta(days=BASELINE_DAYS))]
            comp = pd.DataFrame({g: idx(mt_piv[g], mt_pre_ix) for g in MT_GROUPS})
            comp = comp[comp.index >= launch_ts - pd.Timedelta(days=BASELINE_DAYS)].reset_index().rename(columns={"session_date": "date"})
            comp = comp.melt(id_vars="date", var_name="area", value_name="pct").dropna()
            render(f'<div style="font-size:13px;color:{MUTED};margin-top:6px">Regular customers\' charging vs their 30 days before launch &middot; 7-day average, so weekday swings don\'t hide the trend</div>')
            st.altair_chart(style_chart(alt.layer(
                alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=GREY, opacity=0.5).encode(y="y:Q"),
                alt.Chart(comp).mark_line(strokeWidth=2.5).encode(
                    x=x_dates, y=alt.Y("pct:Q", title="% vs before launch"),
                    strokeDash=alt.StrokeDash("area:N", scale=alt.Scale(domain=MT_GROUPS, range=[[1, 0], [1, 0], [5, 4]]), legend=None),
                    color=alt.Color("area:N", title=None, scale=alt.Scale(domain=MT_GROUPS, range=[GEN_COLOR, "#8fa3bf", GREY]),
                                    legend=alt.Legend(orient="top", symbolType="stroke")),
                    tooltip=[alt.Tooltip("date:T", format="%b %d"), "area:N", alt.Tooltip("pct:Q", format="+.1f", title="% vs before")]),
                launch_rule()), 240), width="stretch")

# ── 4b. Charger capacity: are Uber drivers taking stalls from regular customers? ──
st.markdown("")
with st.container(key="capacity_card", border=False):
    card_title("Charger capacity",
               "Full house = every charger at a site in use at once. Partner sites, 30 days before launch vs since launch.")
    if occ.empty or turn.empty:
        st.caption("Capacity data isn't built yet. It appears after the next refresh.")
    else:
        for df_ in (occ, turn):
            df_["session_date"] = pd.to_datetime(df_["session_date"])
        last_full = min(occ["session_date"].max(), pd.Timestamp(data_through)) - pd.Timedelta(days=1)
        occ, turn = occ[occ["area"] == "Partner sites"], turn[turn["area"] == "Partner sites"]
        o = occ[(occ["session_date"] >= launch_ts - pd.Timedelta(days=BASELINE_DAYS)) & (occ["session_date"] <= last_full)].copy()
        t = turn[(turn["session_date"] >= launch_ts - pd.Timedelta(days=BASELINE_DAYS)) & (turn["session_date"] <= last_full)].copy()
        for df_ in (o, t):
            df_["period"] = (df_["session_date"] >= launch_ts).map({True: "post", False: "pre"})
        for c_ in ("full_events", "full_minutes"):
            o[c_] = o[c_].astype(float)
        for c_ in ("sessions", "idle_sessions", "idle_minutes", "gap_0_5", "gap_5_10", "gap_10_30", "gap_30p"):
            t[c_] = t[c_].astype(float)
        og = o.groupby(["area", "period"]).agg(ev=("full_events", "sum"), mins=("full_minutes", "sum"), site_days=("site_id", "size"))
        tg = t.groupby(["area", "period"])[["sessions", "idle_sessions", "gap_0_5", "gap_5_10"]].sum()

        def cap_val(area, period, what):
            try:
                if what == "events":
                    return og.loc[(area, period), "ev"] / og.loc[(area, period), "site_days"]
                if what == "minutes":
                    return og.loc[(area, period), "mins"] / og.loc[(area, period), "site_days"]
                r_ = tg.loc[(area, period)]
                return r_["idle_sessions"] / r_["sessions"] * 100 if what == "idle" else (r_["gap_0_5"] + r_["gap_5_10"]) / r_["sessions"] * 100
            except KeyError:
                return float("nan")

        def cap_tile(label, what, fmt, unit):
            rows_ = ""
            changes = {}
            for area in ("Partner sites",):
                b_, a_ = cap_val(area, "pre", what), cap_val(area, "post", what)
                changes[area] = chg(a_, b_)
                rows_ += (f'<div style="display:flex;justify-content:space-between;font-size:13px;margin-top:4px">'
                          f'<span style="color:{MUTED}">{area}</span><span>{fmt.format(b_)} &rarr; <b>{fmt.format(a_)}</b> {chg_pill(changes[area])}</span></div>')
            return (f'<div style="{CARD}padding:12px 16px;min-width:0"><div style="font-size:13px;font-weight:600">{label}</div>'
                    f'<div style="font-size:11px;color:{MUTED}">{unit}</div>{rows_}</div>')

        def crowd_tile():
            # Share of sessions that took the last free charger while a regular driver started on it within 5 min
            def r_(df_):
                return pct(df_["took_last_waiting"].sum(), df_["sessions"].sum()) if df_["sessions"].sum() else float("nan")
            row = lambda lbl, v: (f'<div style="display:flex;justify-content:space-between;font-size:13px;margin-top:4px">'
                                  f'<span style="color:{MUTED}">{lbl}</span><b>{v:.1f}%</b></div>')
            return (f'<div style="{CARD}padding:12px 16px;min-width:0"><div style="font-size:13px;font-weight:600">Someone likely waited</div>'
                    f'<div style="font-size:11px;color:{MUTED}">% of sessions that filled the site\'s last charger, then a regular driver '
                    f'plugged into it &lt;5 min after they left</div>'
                    + row("Before launch &middot; everyone", r_(cw_pre))
                    + row("Since launch &middot; regular", r_(cw_post[cw_post["who"] == "Regular"]))
                    + row("Since launch &middot; Uber", r_(cw_uber)) + "</div>")

        render('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin:10px 0 14px">'
               + cap_tile("Full-house events", "events", "{:,.1f}", "per site per day")
               + cap_tile("Full-house minutes", "minutes", "{:,.0f}", "per site per day")
               + cap_tile("Quick turnovers", "quick", "{:,.0f}%", "sessions starting <10 min after the last one ended on that charger")
               + crowd_tile()
               + "</div>")

        with st.expander("Deep dive: full-house minutes and turnover gaps", icon=":material/insights:"):
            c_l, c_r = st.columns([3, 2], gap="large")
            with c_l:
                fd = (o.groupby(["session_date", "area"]).agg(mins=("full_minutes", "sum"), n=("site_id", "size")).reset_index())
                fd["per_site"] = fd["mins"] / fd["n"]
                fd = fd.rename(columns={"session_date": "date"})
                render(f'<div style="font-size:13px;color:{MUTED}">Full-house minutes per site per day</div>')
                st.altair_chart(style_chart(alt.layer(
                    alt.Chart(fd).mark_line(strokeWidth=2.5, point=True).encode(
                        x=x_dates, y=alt.Y("per_site:Q", title="minutes"),
                        color=alt.Color("area:N", title=None, scale=alt.Scale(domain=["Partner sites"], range=[GEN_COLOR]), legend=None),
                        tooltip=[alt.Tooltip("date:T", format="%b %d"), "area:N", alt.Tooltip("per_site:Q", format=",.0f", title="min / site")]),
                    launch_rule()), 260), width="stretch")
            with c_r:
                # Gap before each session started, by who arrived: if Uber drivers queue for stalls their gaps skew short
                tb = t[t["period"] == "post"].groupby(["area", "who"])[["sessions", "gap_0_5", "gap_5_10", "gap_10_30", "gap_30p"]].sum()
                tb_pre = t[t["period"] == "pre"].groupby(["area"])[["sessions", "gap_0_5", "gap_5_10", "gap_10_30", "gap_30p"]].sum()
                rows = []
                for (area, who), r_ in tb.iterrows():
                    rows.append((f"{area} · {who} · since launch", r_))
                for area, r_ in tb_pre.iterrows():
                    rows.append((f"{area} · before launch", r_))
                th = f"font-weight:600;color:{MUTED};font-size:12px;padding:5px 6px;text-align:right"
                body = ""
                for name, r_ in sorted(rows, key=lambda x: x[0]):
                    cells = "".join(f'<td style="padding:5px 6px;text-align:right">{r_[c_] / r_["sessions"] * 100:.0f}%</td>'
                                    for c_ in ("gap_0_5", "gap_5_10", "gap_10_30", "gap_30p"))
                    body += (f'<tr style="border-top:1px solid rgba(128,128,128,0.2)"><td style="padding:5px 6px">{name}</td>{cells}'
                             f'<td style="padding:5px 6px;text-align:right;color:{MUTED}">{int(r_["sessions"]):,}</td></tr>')
                render(f'<div style="font-size:13px;color:{MUTED}">Time since the last session ended on the same charger</div>'
                       f'<table style="width:100%;border-collapse:collapse;font-size:13px;margin-top:6px"><thead><tr>'
                       f'<th style="{th};text-align:left">Who arrived</th><th style="{th}">0–5 min</th><th style="{th}">5–10</th>'
                       f'<th style="{th}">10–30</th><th style="{th}">30+</th><th style="{th}">Sessions</th></tr></thead><tbody>{body}</tbody></table>')

# ── 5. Detail: metro / site / driver tables ──────────────────
st.markdown("")
with st.container(key="detail_card", border=False):
    card_title("Detail", "Click a column header to sort · download any table as CSV")
    t_metro, t_site, t_drv, t_veh = st.tabs(["Metro", "Site", "Drivers", "Vehicle"])

    with t_metro:
        # Same pieces as Program success, per metro. Existing drivers sit in the metro where they charge most on Uber;
        # energy cost uses each site's utility rate. The Total row equals the Program success tiles.
        def mrow_vals(name, t):
            d_ = derive(t)
            return {"Metro": name, "New drivers": t["n_new"], "Existing drivers": t["n_ex"], "kWh": t["K_new"] + t["K_ex"],
                    "Revenue": t["R_new"] + t["R_ex"] + t["F1"], "Energy cost": t["C_new"] + t["C_usual"] + t["C_extra"],
                    "+ New drivers": d_["P_new"], "+ Extra charging": d_["P_extra"], "− Discount": d_["disc"], "= Net profit": d_["net"]}

        m_rows = [mrow_vals(METRO_LABEL.get(m, m), metro_parts[m]) for m in _metros]
        m_rows.sort(key=lambda r: -r["kWh"])
        m_tot = mrow_vals("Total", T)
        hd_ = f"padding:6px 10px;font-size:12px;color:{MUTED};font-weight:600;text-align:right;vertical-align:bottom"
        cc_ = "padding:7px 10px;text-align:right;white-space:nowrap"
        pcol = {"+ New drivers": TEAL, "+ Extra charging": BLUE, "− Discount": RED, "= Net profit": GREEN}

        def mcell(k, v, bold=False):
            w_ = "font-weight:700;" if bold or k == "= Net profit" else ""
            if k in ("New drivers", "Existing drivers"):
                return f'<td style="{cc_}">{int(v):,}</td>'
            if k == "kWh":
                return f'<td style="{cc_}">{v:,.0f}</td>'
            if k == "Energy cost":
                return f'<td style="{cc_}">&minus;{money(v)}</td>'
            if k == "− Discount":
                return f'<td style="{cc_};{w_}color:{RED}">&minus;{money(v)}</td>'
            if k in pcol:
                col_ = (GREEN if v >= 0 else RED) if k == "= Net profit" else pcol[k]
                return f'<td style="{cc_};{w_}color:{col_}">{sgnm(v)}</td>'
            return f'<td style="{cc_};{w_}">{money(v)}</td>'

        cols_ = list(m_tot)[1:]
        head_ = (f'<tr><th style="{hd_};text-align:left">Metro</th>'
                 + "".join(f'<th style="{hd_}">' + (f'<span style="color:{pcol[c]}">{c}</span>' if c in pcol else c) + '</th>' for c in cols_) + '</tr>')
        body_ = "".join(f'<tr style="border-top:1px solid rgba(128,128,128,0.2)"><td style="padding:7px 10px">{r["Metro"]}</td>'
                        + "".join(mcell(c, r[c]) for c in cols_) + '</tr>' for r in m_rows)
        body_ += ('<tr style="border-top:2px solid rgba(128,128,128,0.45);font-weight:700"><td style="padding:7px 10px">Total</td>'
                  + "".join(mcell(c, m_tot[c], bold=True) for c in cols_) + '</tr>')
        render(f'<table style="width:100%;border-collapse:collapse;font-size:14px"><thead>{head_}</thead><tbody>{body_}</tbody></table>'
               + note_rows([("Net profit", "Same as Program success: new drivers + extra charging &minus; discount on usual charging."),
                            ("Metro", "Drivers count where they charge most; new drivers in two metros appear in both.")], 6))
        metro_tbl = pd.DataFrame(m_rows + [m_tot])
        st.download_button("Download CSV", metro_tbl.round(2).to_csv(index=False), "uber_by_metro.csv", "text/csv",
                           icon=":material/download:", key="dl_metro")

    with t_site:
        site_tbl = (s.groupby(["site_name", "city", "metro"])
                    .agg(Sessions=("session_id", "count"),
                         Drivers=("vehicle_identifier", "nunique"), kWh=("kwh", "sum"))
                    .sort_values("Sessions", ascending=False).reset_index())
        site_tbl["metro"] = site_tbl["metro"].map(lambda x: METRO_LABEL.get(x, x))
        site_tbl = site_tbl.rename(columns={"site_name": "Site", "city": "City", "metro": "Metro"})
        st.dataframe(site_tbl, hide_index=True, width="stretch", height=360, column_config={
            "Site": st.column_config.TextColumn(width="large"), "City": st.column_config.TextColumn(width="medium"),
            "kWh": st.column_config.NumberColumn(format="%.0f"),
        })
        st.download_button("Download CSV", site_tbl.to_csv(index=False), "uber_by_site.csv", "text/csv",
                           icon=":material/download:", key="dl_site")

    with t_drv:
        agg = s.groupby("vehicle_identifier").agg(
            uber_sessions=("session_id", "count"), uber_kwh=("kwh", "sum"), uber_revenue=("revenue", "sum"),
            last_uber=("start_date_utc", "max"), home_metro=("metro", lambda x: x.mode().iat[0]),
        ).reset_index()
        tbl = d.merge(agg, on="vehicle_identifier")
        tbl["home_metro"] = tbl["home_metro"].map(lambda x: METRO_LABEL.get(x, x))
        tbl["pre_rate"] = tbl["pre30_revenue"] / tbl["pre30_kwh"].where(tbl["pre30_kwh"] > 0)
        tbl["uber_rate"] = tbl["uber_revenue"] / tbl["uber_kwh"].where(tbl["uber_kwh"] > 0)
        tbl["rate_delta"] = (tbl["uber_rate"] / tbl["pre_rate"] - 1) * 100
        tbl = tbl[[
            "driver_type", "prior_plan_group", "vehicle_make_model", "home_metro", "first_uber_at", "last_uber",
            "uber_sessions", "uber_kwh", "uber_revenue", "pre_rate", "uber_rate", "rate_delta",
            "hist_sessions", "first_seen_at",
        ]].sort_values("first_uber_at").reset_index(drop=True)
        tbl.loc[tbl["driver_type"] != "Existing", "prior_plan_group"] = None
        tbl["driver_type"] = tbl["driver_type"].replace({"Unknown (ID.4)": "ID.4 (1 session)"})
        heat_cols = ["uber_sessions", "uber_kwh", "uber_revenue"]
        styled = tbl.style.apply(lambda col: [heat(v, col.max()) for v in col], subset=heat_cols)
        st.dataframe(
            styled, hide_index=True, width="stretch", height=420,
            column_config={
                "driver_type": "Type", "prior_plan_group": "Prior plan",
                "vehicle_make_model": st.column_config.TextColumn("Vehicle", width="medium"),
                "home_metro": "Metro",
                "first_uber_at": st.column_config.DatetimeColumn("First Uber", format="MMM D, h:mm a"),
                "last_uber": st.column_config.DatetimeColumn("Last Uber", format="MMM D, h:mm a"),
                "uber_sessions": "Uber sessions",
                "uber_kwh": st.column_config.NumberColumn("Uber kWh", format="%.1f"),
                "uber_revenue": st.column_config.NumberColumn("Uber $", format="$%.2f"),
                "pre_rate": st.column_config.NumberColumn("Pre-launch $/kWh", format="$%.3f",
                                                          help="Their own average over the 30 days before launch"),
                "uber_rate": st.column_config.NumberColumn("Uber $/kWh", format="$%.3f"),
                "rate_delta": st.column_config.NumberColumn("$/kWh change", format="%+.0f%%"),
                "hist_sessions": "Pre-launch sessions",
                "first_seen_at": st.column_config.DatetimeColumn("First seen on network", format="MMM D, YYYY"),
            },
        )
        st.download_button("Download CSV", tbl.to_csv(index=False), "uber_drivers.csv", "text/csv",
                           icon=":material/download:", key="dl_drivers")

    with t_veh:
        by_model = st.toggle("Show models", key="veh_models")
        key = "vehicle_model" if by_model else "vehicle_make"
        drv = s.drop_duplicates("vehicle_identifier")[["vehicle_identifier", "driver_type", "vehicle_make", "vehicle_model"]]
        drv = drv.assign(back=drv["vehicle_identifier"].map(uber_days).fillna(0) > 1,
                         trackable=drv["driver_type"].isin(["New", "Existing"]))
        drv["back_t"] = drv["back"] & drv["trackable"]
        dg = drv.groupby(key)
        n_track = dg["trackable"].sum()
        veh_tbl = pd.DataFrame({
            "Drivers": dg["trackable"].sum(),
            "New": dg["driver_type"].apply(lambda x: (x == "New").sum()),
            "Existing": dg["driver_type"].apply(lambda x: (x == "Existing").sum()),
            "Came back": (dg["back_t"].sum() / n_track * 100).where(n_track > 0),
        })
        sg_ = s.groupby(key).agg(Sessions=("session_id", "count"), kWh=("kwh", "sum"))
        veh_tbl = veh_tbl.join(sg_)
        veh_tbl["kWh / session"] = veh_tbl["kWh"] / veh_tbl["Sessions"]
        veh_tbl = (veh_tbl.sort_values("Drivers", ascending=False).reset_index()
                   .rename(columns={key: "Model" if by_model else "Make"}))
        veh_tbl = veh_tbl[[veh_tbl.columns[0], "Drivers", "New", "Existing", "Sessions", "kWh", "kWh / session", "Came back"]]
        st.dataframe(
            veh_tbl.style.apply(lambda col: [heat(v, col.max()) for v in col], subset=["Drivers", "Sessions", "kWh"]),
            hide_index=True, width="stretch", height=420, column_config={
                "kWh": st.column_config.NumberColumn(format="%.0f"),
                "kWh / session": st.column_config.NumberColumn(format="%.1f"),
                "Came back": st.column_config.NumberColumn(format="%.0f%%", help="New + existing drivers who charged again on a later day"),
            })
        st.download_button("Download CSV", veh_tbl.to_csv(index=False), "uber_by_vehicle.csv", "text/csv",
                           icon=":material/download:", key="dl_vehicle")
