"""Graded bets, one book at a time, from each processed folder."""

import csv
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bets_digestor as bd

# Folder the nightly digest files into. Coach Dec 15-20 is not these files.
SOURCES = {
    "user": ROOT / "bets_digestor/system_bets/user_processed",
    "degen": ROOT / "bets_digestor/degen_dan_bets/processed_degen",
    "candlestick": ROOT / "bets_digestor/bot_system_bets/processed_bot",
    "momentum": ROOT / "bets_digestor/momentum_bets/momentum_processed",
    "coach": ROOT / "bets_digestor/coach_results/coach_processed",
}
MARKET_NAME = {
    "puck_line": "Puck line",
    "alt_puck_line": "Alt puck line",
    "live_puck_line": "Live puck line",
    "live_alt_puck_line": "Live alt",
    "moneyline": "Moneyline",
    "live_moneyline": "Live moneyline",
}
COLUMNS = ["date", "game", "pick", "market", "line", "odds", "stake", "result", "profit"]


def read_bet_csv(path: Path) -> pd.DataFrame:
    """Read one results file. A moneyline with the line field omitted is put back in place."""
    try:
        with path.open(newline="") as handle:
            rows = list(csv.reader(handle))
    except Exception:
        return pd.DataFrame()
    if len(rows) < 2:
        return pd.DataFrame()
    header = [cell.strip().lower() for cell in rows[0]]
    line_at = header.index("line") if "line" in header else None
    fixed = []
    repaired = []
    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue
        was_repaired = False
        if line_at is not None and len(row) == len(header) - 1:
            row = row[:line_at] + [""] + row[line_at:]
            was_repaired = True
        if len(row) != len(header):
            continue
        fixed.append(row)
        repaired.append(was_repaired)
    if not fixed:
        return pd.DataFrame()
    frame = pd.DataFrame(fixed, columns=header)
    frame["repaired"] = repaired
    return frame


def standardize(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame(columns=COLUMNS + ["repaired", "profit_num", "stake_num"])
    frame = frame.copy()
    frame.columns = [str(c).strip().lower() for c in frame.columns]
    if "profit" not in frame.columns and "pnl" in frame.columns:
        frame = frame.rename(columns={"pnl": "profit"})
    if "repaired" not in frame.columns:
        frame["repaired"] = False
    for column in COLUMNS:
        if column not in frame.columns:
            frame[column] = pd.NA
    out = frame[COLUMNS + ["repaired"]].copy()
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out = out.dropna(subset=["date"])
    out["profit_num"] = pd.to_numeric(out["profit"], errors="coerce")
    out["stake_num"] = pd.to_numeric(out["stake"], errors="coerce")
    return out


def load_folder(folder: Path) -> pd.DataFrame:
    frames = []
    if not folder.exists():
        return pd.DataFrame()
    for path in sorted(folder.glob("*.csv")):
        frame = standardize(read_bet_csv(path))
        if not frame.empty:
            frames.append(frame)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def coach_window() -> pd.DataFrame:
    """Live bets plus graded pregame"""
    frames = []
    live_path = ROOT / "coach/results/live_bets_since_2026-12-01.csv"
    if live_path.exists():
        live = standardize(read_bet_csv(live_path))
        if not live.empty:
            live = live[(live["date"] >= bd.COACH_SPLIT) & (live["date"] < bd.COACH_DAILY_START)]
            frames.append(live)
    pre_path = ROOT / "coach/results/coach_pregame_picks_since_dec1.csv"
    if pre_path.exists():
        pre = pd.read_csv(pre_path)
        pre.columns = [str(c).strip().lower() for c in pre.columns]
        scores = bd.load_final_scores()
        graded = []
        for _, row in pre.iterrows():
            day = pd.Timestamp(row["date"])
            if day < bd.COACH_SPLIT or day >= bd.COACH_DAILY_START:
                continue
            profit = bd.grade_pregame_row(row, scores)
            if profit is None:
                continue
            if profit > 0:
                result = "W"
            elif profit < 0:
                result = "L"
            else:
                result = "Push"
            graded.append({
                "date": day,
                "game": row.get("game"),
                "pick": row.get("pick"),
                "market": row.get("market"),
                "line": row.get("line"),
                "odds": row.get("odds"),
                "stake": bd.parse_units(row.get("units")) * bd.COACH_UNIT,
                "result": result,
                "profit": profit,
                "repaired": False,
            })
        if graded:
            frames.append(standardize(pd.DataFrame(graded)))
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def load_book(name: str) -> pd.DataFrame:
    book = load_folder(SOURCES[name])
    if name == "coach" and not book.empty:
        keep = (book["date"] < bd.COACH_SPLIT) | (book["date"] >= bd.COACH_DAILY_START)
        book = pd.concat([book.loc[keep], coach_window()], ignore_index=True)
    elif name == "coach":
        book = coach_window()
    if book.empty:
        return book
    book = book.sort_values(["date"], kind="mergesort").reset_index(drop=True)
    graded = book["profit_num"].notna()
    book["cumulative"] = pd.NA
    book.loc[graded, "cumulative"] = book.loc[graded, "profit_num"].cumsum().round(2)
    return book


@st.cache_data(show_spinner=False)
def load_all() -> dict[str, pd.DataFrame]:
    return {name: load_book(name) for name in SOURCES}


def signed_number(value) -> str:
    number = pd.to_numeric(value, errors="coerce")
    if pd.isna(number):
        return ""
    sign = "+" if float(number) > 0 else ""
    whole = int(number) if float(number).is_integer() else number
    return f"{sign}{whole:g}" if isinstance(whole, float) else f"{sign}{whole}"


def result_label(value) -> str:
    text = "" if pd.isna(value) else str(value).strip().lower()
    if text in {"", "nan", "none"}:
        return ""
    if text in {"w", "win"}:
        return "W"
    if text in {"l", "loss"}:
        return "L"
    if text in {"push", "tie", "t"}:
        return "Push"
    return str(value).strip()


def market_label(value) -> str:
    if pd.isna(value) or str(value).strip() == "":
        return ""
    key = str(value).strip()
    return MARKET_NAME.get(key, key)


def present(book: pd.DataFrame) -> pd.DataFrame:
    show = pd.DataFrame({
        "Date": book["date"].dt.strftime("%Y-%m-%d"),
        "Game": book["game"].fillna(""),
        "Pick": book["pick"].fillna(""),
        "Line": book["line"].map(signed_number),
        "Market": book["market"].map(market_label),
        "Odds": book["odds"].map(signed_number),
        "Stake": [None if pd.isna(v) else float(v) for v in book["stake_num"]],
        "Result": book["result"].map(result_label),
        "Profit": [None if pd.isna(v) else round(float(v), 2) for v in book["profit_num"]],
        "Cumulative": [None if pd.isna(v) else round(float(v), 2) for v in book["cumulative"]],
    })
    return show


def record(results: pd.Series) -> str:
    wins = int((results == "W").sum())
    losses = int((results == "L").sum())
    return f"{wins}-{losses}"


st.title("Results")
st.caption("Every graded bet in that book's processed folder. Pick a bettor and a date range.")

books = load_all()
loaded = [name for name, frame in books.items() if not frame.empty]
if not loaded:
    st.warning("No processed bet CSVs found.")
    st.stop()

st.sidebar.header("Results")
bettor = st.sidebar.selectbox("Bettor", loaded)
book = books[bettor]
first = book["date"].min().date()
last = book["date"].max().date()
start = st.sidebar.date_input("From", value=first, min_value=first, max_value=last, key=f"from-{bettor}")
end = st.sidebar.date_input("To", value=last, min_value=first, max_value=last, key=f"to-{bettor}")
query = st.sidebar.text_input("Search", placeholder="game, team, market", key=f"find-{bettor}")

folder = SOURCES[bettor].relative_to(ROOT)
st.caption(str(folder))
if bettor == "coach":
    st.caption("BET LOGGED.")

if start > end:
    st.info("From is after To.")
    st.stop()

window = book[(book["date"].dt.date >= start) & (book["date"].dt.date <= end)].copy()
if query.strip():
    needle = query.strip().lower()
    haystack = (
        window["game"].fillna("").astype(str) + " "
        + window["pick"].fillna("").astype(str) + " "
        + window["market"].fillna("").astype(str)
    ).str.lower()
    window = window[haystack.str.contains(needle, regex=False)]

if window.empty:
    st.info("No bets in that window.")
    st.stop()

graded = window["profit_num"].notna()
profit = float(window.loc[graded, "profit_num"].sum()) if graded.any() else 0.0
staked = float(window.loc[graded, "stake_num"].sum()) if graded.any() else 0.0
roi = profit / staked * 100 if staked else 0.0
ungraded = int((~graded).sum())
shown = present(window.sort_values(["date"], ascending=False, kind="mergesort"))

c1, c2, c3, c4 = st.columns(4)
c1.metric("Bets", len(window))
c2.metric("Record", record(window.loc[graded, "result"].map(result_label)))
c3.metric("Profit", f"${profit:,.2f}")
c4.metric("ROI", f"{roi:.1f}%")
#if ungraded:
#    st.caption(f"{ungraded} listed without a profit, left out of the total.")
#repaired = int(window["repaired"].fillna(False).sum())


st.dataframe(
    shown,
    hide_index=True,
    height=min(680, 48 + 35 * len(shown)),
    column_config={
        "Stake": st.column_config.NumberColumn(format="$%.0f"),
        "Profit": st.column_config.NumberColumn(format="$%.2f"),
        "Cumulative": st.column_config.NumberColumn(format="$%.2f"),
    },
)
