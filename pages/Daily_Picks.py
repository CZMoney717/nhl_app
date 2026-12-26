"""Tonight's card. One folder per bettor under daily_picks/."""

from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
PICKS_DIR = ROOT / "daily_picks"
BETTOR = {
    "coach_picks": "coach",
    "cs_picks": "candlestick",
    "degen_picks": "degen",
    "mo_picks": "momentum",
    "user_picks": "user",
}
TEAM_FIX = {"NJ": "NJD", "SJ": "SJS", "LA": "LAK", "TB": "TBL"}
MARKET_NAME = {
    "puck_line": "Puck line",
    "alt_puck_line": "Alt puck line",
    "live_puck_line": "Live puck line",
    "live_alt_puck_line": "Live alt",
    "moneyline": "Moneyline",
    "live_moneyline": "Live moneyline",
}


def bettor_name(folder: str) -> str:
    if folder in BETTOR:
        return BETTOR[folder]
    return folder.removesuffix("_picks")


def team_of(pick) -> str | None:
    if pd.isna(pick):
        return None
    token = str(pick).split()[0].upper()
    return TEAM_FIX.get(token, token)


def line_label(value) -> str:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return ""
    sign = "+" if float(number) > 0 else ""
    return f"{sign}{float(number):g}"


def odds_label(value) -> str:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return "" if pd.isna(value) else str(value)
    whole = int(number) if float(number).is_integer() else number
    return f"+{whole}" if float(number) > 0 else str(whole)


def has_values(series: pd.Series) -> bool:
    text = series.fillna("").astype(str).str.strip()
    return bool((~text.str.lower().isin({"", "nan", "none"})).any())


@st.cache_data(show_spinner=False)
def load_picks() -> pd.DataFrame:
    frames = []
    if not PICKS_DIR.exists():
        return pd.DataFrame()
    for folder in sorted(p for p in PICKS_DIR.iterdir() if p.is_dir() and not p.name.startswith(".")):
        source = bettor_name(folder.name)
        for path in sorted(folder.rglob("*.csv")):
            try:
                raw = pd.read_csv(path)
            except Exception:
                continue
            if raw.empty:
                continue
            raw.columns = [str(c).strip().lower() for c in raw.columns]
            if "profit" not in raw.columns and "pnl" in raw.columns:
                raw = raw.rename(columns={"pnl": "profit"})
            if "date" not in raw.columns:
                continue
            raw["date"] = pd.to_datetime(raw["date"], errors="coerce")
            raw = raw.dropna(subset=["date"])
            if raw.empty:
                continue
            raw["source"] = source
            raw["team"] = raw["pick"].map(team_of) if "pick" in raw.columns else None
            raw["line_label"] = raw["line"].map(line_label) if "line" in raw.columns else ""
            raw["market_name"] = (
                raw["market"].map(lambda m: MARKET_NAME.get(str(m), str(m)))
                if "market" in raw.columns else ""
            )
            frames.append(raw)
    if not frames:
        return pd.DataFrame()
    picks = pd.concat(frames, ignore_index=True)
    keys = [c for c in ("date", "source", "game", "pick", "market", "line", "odds") if c in picks.columns]
    return picks.drop_duplicates(subset=keys).sort_values(["date", "game", "source"])


BAR_COLOR = "#4FC3F7"


def pick_counts(day: pd.DataFrame) -> pd.DataFrame:
    """One row per side. Count is how many bettors are on it."""
    grouped = (
        day.dropna(subset=["team"])
        .groupby(["game", "team", "line_label"], dropna=False)
        .agg(Bettors=("source", lambda s: ", ".join(sorted(set(s)))), Count=("source", "nunique"))
        .reset_index()
    )
    grouped["Pick"] = grouped["game"] + "   " + grouped["team"] + " " + grouped["line_label"]
    return grouped.sort_values(["Count", "game"], ascending=[False, True])


def consensus_table(counts: pd.DataFrame) -> pd.DataFrame:
    """Sides with at least two bettors."""
    agreed = counts[counts["Count"] >= 2].copy()
    agreed["Side"] = agreed["team"] + " " + agreed["line_label"]
    return agreed.rename(columns={"game": "Game"})[["Game", "Side", "Count", "Bettors"]]


def bettor_picks(day: pd.DataFrame) -> pd.DataFrame:
    """One row per bettor pick for the selected day."""
    show = pd.DataFrame({
        "Bettor": day["source"],
        "Game": day["game"] if "game" in day.columns else "",
        "Pick": day["team"].fillna(day["pick"] if "pick" in day.columns else ""),
        "Line": day["line_label"],
        "Market": day["market_name"],
        "Odds": day["odds"].map(odds_label) if "odds" in day.columns else "",
        "Stake": day["stake"] if "stake" in day.columns else "",
    })
    if "result" in day.columns and has_values(day["result"]):
        show["Result"] = day["result"].values
    if "profit" in day.columns and has_values(day["profit"]):
        show["Profit"] = pd.to_numeric(day["profit"], errors="coerce").values
    return show.sort_values(["Bettor", "Game", "Line"])


st.title("Daily Picks")
st.caption("Each bettor's file lives in its own folder under daily_picks. Pick a date.")

picks = load_picks()
if picks.empty:
    st.warning(f"No pick CSVs in {PICKS_DIR}")
    st.stop()

dates = sorted(picks["date"].dt.date.unique(), reverse=True)
st.sidebar.header("Card")
choice = st.sidebar.selectbox("Date", ["Latest"] + [str(d) for d in dates])
selected = dates[0] if choice == "Latest" else pd.Timestamp(choice).date()
day = picks[picks["date"].dt.date == selected].copy()

bettors = sorted(day["source"].unique())
picked = st.sidebar.multiselect("Bettors", bettors, default=bettors)
day = day[day["source"].isin(picked)]
if day.empty:
    st.info("No picks for that date.")
    st.stop()

counts = pick_counts(day)
games = day["game"].nunique() if "game" in day.columns else 0
c1, c2, c3, c4 = st.columns(4)
c1.metric("Date", str(selected))
c2.metric("Picks", len(day))
c3.metric("Games", int(games))
c4.metric("Shared sides", int((counts["Count"] >= 2).sum()) if not counts.empty else 0)

st.subheader("Card")
if counts.empty:
    st.info("No picks for that date.")
else:
    fig = px.bar(
        counts,
        x="Pick",
        y="Count",
        text="Count",
        hover_data={"Bettors": True, "Pick": False, "Count": False},
        title="How many bettors are on each side",
    )
    fig.update_layout(
        xaxis_title="",
        yaxis_title="Bettors",
        yaxis=dict(dtick=1, rangemode="tozero"),
        margin=dict(t=50, b=120),
        height=520,
    )
    fig.update_traces(marker_color=BAR_COLOR, textposition="outside", cliponaxis=False)
    fig.update_xaxes(tickangle=-40)
    st.plotly_chart(fig)

    st.subheader("Consensus")
    agreed = consensus_table(counts)
    if agreed.empty:
        st.info("Nobody is on the same team and line.")
    else:
        st.dataframe(agreed, hide_index=True)

st.subheader("By bettor")
st.dataframe(bettor_picks(day), hide_index=True)
