"""Betting board: team form, and how each bettor has done by line and market."""

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bets_digestor as bd

TEAM_DIR = ROOT / "nhl_digestor" / "nhl_team_data"
BETS_DIR = ROOT / "bets_digestor"
TEAM_FIX = {"NJ": "NJD", "SJ": "SJS", "LA": "LAK", "TB": "TBL"}
MARKET_NAME = {
    "puck_line": "Puck line",
    "alt_puck_line": "Alt puck line",
    "live_puck_line": "Live puck line",
    "live_alt_puck_line": "Live alt",
    "moneyline": "Moneyline",
    "live_moneyline": "Live moneyline",
}
RANK_OPTIONS = [
    "Win by 2 %",
    "Last 6 win by 2 %",
    "Win %",
    "Last 6 GD",
    "Season GD",
    "GA/G",
]


def _clean_bet_frame(df: pd.DataFrame, source: str) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    if "profit" not in df.columns and "pnl" in df.columns:
        df = df.rename(columns={"pnl": "profit"})
    if "date" not in df.columns or "profit" not in df.columns:
        return pd.DataFrame()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["profit"] = pd.to_numeric(df["profit"], errors="coerce")
    df["stake"] = pd.to_numeric(df.get("stake"), errors="coerce")
    df["line"] = pd.to_numeric(df.get("line"), errors="coerce")
    df = df.dropna(subset=["date", "profit"])
    if df.empty:
        return df
    df["source"] = source
    df["team"] = df["pick"].map(_team_of) if "pick" in df.columns else None
    df["market_name"] = df["market"].map(lambda m: MARKET_NAME.get(str(m), str(m))) if "market" in df.columns else "Unknown"
    df["line_label"] = df["line"].map(_line_label)
    df["won"] = df["profit"] > 0
    return df


def _team_of(pick) -> str | None:
    if pd.isna(pick):
        return None
    token = str(pick).split()[0].upper()
    return TEAM_FIX.get(token, token)


def _line_label(value) -> str | None:
    if pd.isna(value) or abs(float(value)) > 10:
        return None
    number = float(value)
    sign = "+" if number > 0 else ""
    return f"{sign}{number:g}"


@st.cache_data(show_spinner=False)
def load_bets() -> pd.DataFrame:
    frames = []
    for path in sorted(BETS_DIR.rglob("*.csv")):
        source = bd.classify_file(path.name)
        if not source:
            continue
        if source == "coach":
            file_day = bd.coach_file_date(path.name)
            if file_day is not None and bd.COACH_SPLIT <= file_day < bd.COACH_DAILY_START:
                continue
        try:
            raw = pd.read_csv(path)
        except Exception:
            continue
        cleaned = _clean_bet_frame(raw, source)
        if not cleaned.empty:
            frames.append(cleaned)
    frames.extend(_coach_backfill())
    if not frames:
        return pd.DataFrame()
    bets = pd.concat(frames, ignore_index=True)
    bets["stake"] = bets["stake"].fillna(25)
    return bets


def _coach_backfill() -> list[pd.DataFrame]:
    """Dec 15-20 coach bets live in the two summary sheets, not the daily files."""
    results = ROOT / "coach" / "results"
    frames = []
    live_path = results / "live_bets_since_2026-12-01.csv"
    if live_path.exists():
        live = _clean_bet_frame(pd.read_csv(live_path), "coach")
        if not live.empty:
            live = live[(live["date"] >= bd.COACH_SPLIT) & (live["date"] < bd.COACH_DAILY_START)]
            if not live.empty:
                frames.append(live)

    pre_path = results / "coach_pregame_picks_since_dec1.csv"
    if not pre_path.exists():
        return frames
    scores = bd.load_final_scores()
    pre = pd.read_csv(pre_path)
    pre.columns = [str(c).strip().lower() for c in pre.columns]
    graded = []
    for _, row in pre.iterrows():
        day = pd.Timestamp(row["date"])
        if day < bd.COACH_SPLIT or day >= bd.COACH_DAILY_START:
            continue
        profit = bd.grade_pregame_row(row, scores)
        if profit is None:
            continue
        units = bd.parse_units(row.get("units"))
        graded.append({
            "date": day,
            "game": row.get("game"),
            "pick": row.get("pick"),
            "market": row.get("market"),
            "line": row.get("line"),
            "odds": row.get("odds"),
            "stake": units * bd.COACH_UNIT,
            "result": "W" if profit > 0 else "L",
            "profit": profit,
        })
    if graded:
        frames.append(_clean_bet_frame(pd.DataFrame(graded), "coach"))
    return frames


@st.cache_data(show_spinner=False)
def load_teams() -> pd.DataFrame:
    rows = []
    for path in sorted(TEAM_DIR.glob("*.csv")):
        df = pd.read_csv(path)
        if df.empty:
            continue
        df["team"] = path.stem
        for side, part in (("All", df), ("Home", df[df["home"] == 1]), ("Away", df[df["home"] == 0])):
            if part.empty:
                continue
            last6 = part.tail(6)
            rows.append({
                "Team": path.stem,
                "Side": side,
                "Games": len(part),
                "Win %": part["win"].mean() * 100,
                "Win by 2 %": part["win_by_2"].mean() * 100,
                "Last 6 GD": float((last6["gf"] - last6["ga"]).sum()),
                "Last 6 win by 2 %": last6["win_by_2"].mean() * 100,
                "Season GD": float(df["Close"].iloc[-1]) if side == "All" else float((part["gf"] - part["ga"]).sum()),
                "GF/G": part["gf"].mean(),
                "GA/G": part["ga"].mean(),
            })
    return pd.DataFrame(rows)


def _money(value) -> str:
    return f"${value:,.2f}"


def _bar(df, x, y, title, color=None):
    fig = px.bar(df, x=x, y=y, color=color, title=title, barmode="relative")
    fig.update_layout(hovermode="x unified", margin=dict(t=50, b=20))
    return fig


st.title("Coach")
st.caption("Team form for the next card, and how the bets have actually paid by line and market.")

teams = load_teams()
bets = load_bets()

st.sidebar.header("Teams")
rank_by = st.sidebar.selectbox("Rank teams by", RANK_OPTIONS, index=0)
side = st.sidebar.radio("Split", ["All", "Home", "Away"], horizontal=True)
show_n = st.sidebar.slider("Teams on the chart", min_value=8, max_value=32, value=16)

st.sidebar.header("Bets")
bettors = sorted(bets["source"].unique()) if not bets.empty else []
picked_bettors = st.sidebar.multiselect("Bettors", bettors, default=bettors)
markets = sorted(bets["market_name"].dropna().unique()) if not bets.empty else []
picked_markets = st.sidebar.multiselect("Markets", markets, default=markets)
window = st.sidebar.selectbox("Bet window", ["Season", "Last 14 days", "Last 7 days"])

# --- Teams ---
st.subheader("Who is covering")
st.caption("Win by 2% is how often the team won by two or more. That is a -1.5 cover.")

board = teams[teams["Side"] == side].copy()
ascending = rank_by == "GA/G"
board = board.sort_values(rank_by, ascending=ascending)
chart_teams = board.head(show_n).sort_values(rank_by, ascending=not ascending)
fig_teams = px.bar(
    chart_teams,
    x=rank_by,
    y="Team",
    orientation="h",
    color=rank_by,
    color_continuous_scale="RdYlGn_r" if ascending else "RdYlGn",
    title=f"{side} teams by {rank_by}",
)
fig_teams.update_layout(yaxis=dict(categoryorder="array", categoryarray=chart_teams["Team"]), margin=dict(t=50, b=20))
fig_teams.update_coloraxes(showscale=False)
st.plotly_chart(fig_teams)

show_cols = ["Team", "Games", "Win %", "Win by 2 %", "Last 6 GD", "Last 6 win by 2 %", "Season GD", "GF/G", "GA/G"]
pretty = board[show_cols].copy()
for col in ["Win %", "Win by 2 %", "Last 6 win by 2 %", "GF/G", "GA/G"]:
    pretty[col] = pretty[col].map(lambda v: f"{v:.1f}")
pretty["Last 6 GD"] = pretty["Last 6 GD"].map(lambda v: f"{v:+.0f}")
pretty["Season GD"] = pretty["Season GD"].map(lambda v: f"{v:+.0f}")
st.dataframe(pretty, hide_index=True, height=420)

# --- Bets ---
st.subheader("What has cashed")
if bets.empty or not picked_bettors or not picked_markets:
    st.info("No bets match those filters.")
    st.stop()

view = bets[bets["source"].isin(picked_bettors) & bets["market_name"].isin(picked_markets)].copy()
if window != "Season" and not view.empty:
    days = 14 if window == "Last 14 days" else 7
    cutoff = view["date"].max() - pd.Timedelta(days=days)
    view = view[view["date"] >= cutoff]

if view.empty:
    st.info("No bets in that window.")
    st.stop()

profit = float(view["profit"].sum())
stake = float(view["stake"].sum())
hits = int(view["won"].sum())
n_bets = len(view)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Bets", n_bets)
c2.metric("Profit", _money(profit))
c3.metric("Hit %", f"{hits / n_bets:.0%}")
c4.metric("ROI", f"{profit / stake:.1%}" if stake else "—")

by_line = (
    view.dropna(subset=["line_label"])
    .groupby("line_label", as_index=False)
    .agg(Bets=("profit", "count"), Wins=("won", "sum"), Profit=("profit", "sum"), Stake=("stake", "sum"))
)
by_line["Hit %"] = (by_line["Wins"] / by_line["Bets"] * 100).round(0).astype(int).astype(str) + "%"
by_line["ROI"] = (by_line["Profit"] / by_line["Stake"] * 100).round(1).astype(str) + "%"
by_line = by_line.sort_values("Profit", ascending=False)
line_table = by_line[["line_label", "Bets", "Hit %", "Profit", "ROI"]].rename(columns={"line_label": "Line"})
line_table["Profit"] = line_table["Profit"].map(_money)

by_market = (
    view.groupby("market_name", as_index=False)
    .agg(Bets=("profit", "count"), Profit=("profit", "sum"))
    .sort_values("Profit", ascending=False)
)
by_bettor = (
    view.groupby("source", as_index=False)
    .agg(Bets=("profit", "count"), Profit=("profit", "sum"))
    .sort_values("Profit", ascending=False)
)

left, right = st.columns(2)
with left:
    st.dataframe(line_table, hide_index=True)
with right:
    st.plotly_chart(_bar(by_line, "line_label", "Profit", "Profit by line"), key="by_line")

m1, m2 = st.columns(2)
with m1:
    st.plotly_chart(_bar(by_market, "market_name", "Profit", "Profit by market"), key="by_market")
with m2:
    st.plotly_chart(_bar(by_bettor, "source", "Profit", "Profit by bettor"), key="by_bettor")

split = (
    view.dropna(subset=["line_label"])
    .groupby(["source", "line_label"], as_index=False)["profit"]
    .sum()
)
if not split.empty:
    fig_split = px.bar(
        split,
        x="line_label",
        y="profit",
        color="source",
        barmode="group",
        title="Profit by line, split by bettor",
    )
    fig_split.update_layout(hovermode="x unified", margin=dict(t=50, b=20), xaxis_title="Line", yaxis_title="Profit")
    st.plotly_chart(fig_split, key="split")

st.subheader("Profit on each bet")
hist = view.dropna(subset=["line_label"])
if not hist.empty:
    fig_hist = px.histogram(
        hist,
        x="profit",
        color="line_label",
        nbins=20,
        title="Each bet, stacked by line",
        barmode="stack",
    )
    fig_hist.update_layout(margin=dict(t=50, b=20), xaxis_title="Profit on the bet", yaxis_title="Bets")
    st.plotly_chart(fig_hist, key="hist")

st.subheader("When that team was the pick")
by_team = (
    view.dropna(subset=["team"])
    .groupby("team", as_index=False)
    .agg(Bets=("profit", "count"), Wins=("won", "sum"), Profit=("profit", "sum"))
)
by_team["Hit %"] = (by_team["Wins"] / by_team["Bets"] * 100).round(0)
by_team = by_team.sort_values("Profit", ascending=False)
fig_picks = px.bar(
    by_team,
    x="Profit",
    y="team",
    orientation="h",
    color="Profit",
    color_continuous_scale="RdYlGn",
    hover_data={"Bets": True, "Hit %": True, "Profit": ":.2f"},
    title="Profit by team picked",
)
order = by_team.sort_values("Profit", ascending=True)["team"]
fig_picks.update_layout(
    yaxis=dict(categoryorder="array", categoryarray=order),
    margin=dict(t=50, b=20),
    height=max(420, 22 * len(by_team)),
)
fig_picks.update_coloraxes(showscale=False)
st.plotly_chart(fig_picks, key="picks")
