"""
bets_digestor.py

Processes nightly bet CSVs from user + bots into running bankroll tapes.
Mirrors the NHL digestor pattern: drop files in a folder, run, get clean outputs.

Add new bots with one line:
    register_bot("momentum", "momentum_bets_")
    # files named momentum_bets_YYYYMMDD.csv will be tracked as "momentum"

Output: bankrolls/bankroll_{source}.csv + bankroll_all.csv
Columns: date, daily_profit, n_bets, cumulative, source
"""

import json
import pandas as pd
import os
import re
from pathlib import Path

DEFAULT_DIR = "bets_digestor"
OUTPUT_DIR = "bankrolls"
STARTING_BANKROLL = 0.0
# Dec 15-20 were rebuilt from the two summary sheets. From Dec 21 the daily
# coach_results file is the only source, and it should hold live and pregame.
COACH_SPLIT = pd.Timestamp("2026-12-15")
COACH_DAILY_START = pd.Timestamp("2026-12-21")
COACH_UNIT = 25
PROJECT_ROOT = Path(__file__).parent

# source_name -> list of filename prefixes (matched case-insensitive, longest wins)
BOT_REGISTRY: dict[str, list[str]] = {
    "user": ["system_bets_"],
    "degen": ["bets_"],
    "candlestick": ["bot_system_bets_", "bot_systems_bets_"],
    "momentum": ["momentum_bets_", "momentum_graded_"],
    "coach": ["coach_results_"],
}


def register_bot(name: str, prefixes: str | list[str]) -> None:
    """
    Register (or update) a bot.
    prefixes: filename start string(s). Example: "new_system_bets_"
    Files matching any prefix are attributed to this bot.
    """
    if isinstance(prefixes, str):
        prefixes = [prefixes]
    BOT_REGISTRY[name] = [p.lower() for p in prefixes]
    print(f"Registered: {name} → {BOT_REGISTRY[name]}")


# Alias the user asked for
new_bot_tracker = register_bot


def classify_file(filename: str) -> str | None:
    """Return the source name for a filename, or None if unrecognized.
    Longest matching prefix wins (avoids 'bets_' swallowing 'bot_system_bets_').
    """
    name = filename.lower()
    matches: list[tuple[int, str]] = []

    for source, prefixes in BOT_REGISTRY.items():
        for prefix in prefixes:
            if name.startswith(prefix):
                matches.append((len(prefix), source))

    if not matches:
        return None

    # Longest prefix wins
    matches.sort(key=lambda x: x[0], reverse=True)
    return matches[0][1]


def process_file(path: Path, source: str) -> pd.DataFrame:
    try:
        df = pd.read_csv(path)
    except Exception as e:
        print(f"  ⚠️  Failed to read {path.name}: {e}")
        return pd.DataFrame()

    if df.empty:
        return pd.DataFrame()

    df.columns = [c.strip().lower() for c in df.columns]
    # User tapes name the money column pnl. Treat that as profit.
    if "profit" not in df.columns and "pnl" in df.columns:
        df = df.rename(columns={"pnl": "profit"})
    if "date" not in df.columns or "profit" not in df.columns:
        print(f"  ⚠️  Missing date/profit in {path.name}, skipping")
        return pd.DataFrame()

    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["profit"] = pd.to_numeric(df["profit"], errors="coerce")
    df = df.dropna(subset=["date", "profit"])

    if df.empty:
        return pd.DataFrame()

    df["source"] = source
    df["file"] = path.name
    return df[["date", "profit", "source", "file"]]


def coach_file_date(filename: str) -> pd.Timestamp | None:
    match = re.search(r"(\d{4}-\d{2}-\d{2})", filename)
    if not match:
        return None
    return pd.Timestamp(match.group(1))


def load_final_scores() -> dict[tuple[str, str], tuple[int, int]]:
    """Team goals for and against, keyed by (YYYY-MM-DD, team)."""
    root = PROJECT_ROOT / "nhl_digestor"
    paths = list((root / "processed_files").glob("games_*.json"))
    paths += list(root.glob("games_*.json"))
    scores: dict[tuple[str, str], tuple[int, int]] = {}
    for path in paths:
        match = re.search(r"(\d{4})(\d{2})(\d{2})", path.name)
        if not match:
            continue
        day = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        data = json.loads(path.read_text())
        games = data.get("games", []) if isinstance(data, dict) else data
        for game in games:
            if str(game.get("status", "")).lower() != "final":
                continue
            away, home = game["away"], game["home"]
            teams = game["teams"]
            scores[(day, away)] = (int(teams[away]["gf"]), int(teams[home]["gf"]))
            scores[(day, home)] = (int(teams[home]["gf"]), int(teams[away]["gf"]))
    return scores


def parse_units(value) -> int:
    if pd.isna(value):
        return 0
    text = str(value).strip().lower().replace("u", "")
    if text in ("", "nan"):
        return 0
    return int(float(text))


def grade_pregame_row(row, scores: dict[tuple[str, str], tuple[int, int]]) -> float | None:
    """Dollar profit for one pregame puck-line bet. None means it is not a graded bet."""
    units = parse_units(row.get("units"))
    if units <= 0 or pd.isna(row.get("pick")) or pd.isna(row.get("line")) or pd.isna(row.get("odds")):
        return None
    day = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
    team = str(row["pick"]).strip().upper()
    scored = scores.get((day, team))
    if scored is None:
        print(f"  ⚠️  No final score for pregame {day} {team}, skipping")
        return None
    gf, ga = scored
    line = float(row["line"])
    stake = units * COACH_UNIT
    margin = gf - ga
    if margin + line == 0:
        return 0.0
    if margin + line < 0:
        return -float(stake)
    odds = float(row["odds"])
    if odds >= 0:
        return round(stake * odds / 100, 2)
    return round(stake * 100 / abs(odds), 2)


def load_coach_combined() -> pd.DataFrame:
    """Live bets and pregame picks from COACH_SPLIT forward, one row per bet."""
    results = PROJECT_ROOT / "coach" / "results"
    scores = load_final_scores()
    frames = []

    live_path = results / "live_bets_since_2026-12-01.csv"
    if live_path.exists():
        live = pd.read_csv(live_path)
        live.columns = [c.strip().lower() for c in live.columns]
        live["date"] = pd.to_datetime(live["date"], errors="coerce")
        live["profit"] = pd.to_numeric(live["profit"], errors="coerce")
        live = live.dropna(subset=["date", "profit"])
        live = live[(live["date"] >= COACH_SPLIT) & (live["date"] < COACH_DAILY_START)]
        if not live.empty:
            live = live.copy()
            live["source"] = "coach"
            live["file"] = live_path.name
            frames.append(live[["date", "profit", "source", "file"]])
            print(f"  coach        ← {live_path.name} ({len(live)} live bets, {COACH_SPLIT.date()} through {COACH_DAILY_START.date() - pd.Timedelta(days=1)})")

    pre_path = results / "coach_pregame_picks_since_dec1.csv"
    if pre_path.exists():
        pre = pd.read_csv(pre_path)
        pre.columns = [c.strip().lower() for c in pre.columns]
        graded = []
        for _, row in pre.iterrows():
            row_day = pd.Timestamp(row["date"])
            if row_day < COACH_SPLIT or row_day >= COACH_DAILY_START:
                continue
            profit = grade_pregame_row(row, scores)
            if profit is None:
                continue
            graded.append({"date": pd.Timestamp(row["date"]), "profit": profit, "source": "coach", "file": pre_path.name})
            note = "" if pd.isna(row.get("pnl_notes")) else str(row.get("pnl_notes"))
            print(f"    pregame {pd.Timestamp(row['date']).date()} {row['pick']} {row['line']} {row['units']} → {profit:+.2f}  sheet: {row.get('result')} {note}")
        if graded:
            frames.append(pd.DataFrame(graded))
            print(f"  coach        ← {pre_path.name} ({len(graded)} graded pregame bets)")

    if not frames:
        return pd.DataFrame(columns=["date", "profit", "source", "file"])
    return pd.concat(frames, ignore_index=True)


def build_bankrolls(raw: pd.DataFrame) -> dict[str, pd.DataFrame]:
    results = {}
    for source, group in raw.groupby("source"):
        daily = (
            group.groupby("date")
            .agg(daily_profit=("profit", "sum"), n_bets=("profit", "count"))
            .reset_index()
            .sort_values("date")
        )
        daily["daily_profit"] = daily["daily_profit"].round(2)
        daily["cumulative"] = (daily["daily_profit"].cumsum() + STARTING_BANKROLL).round(2)
        daily["source"] = source
        results[source] = daily
    return results


def main(input_dir: str = DEFAULT_DIR):
    input_path = Path(input_dir)
    if not input_path.exists():
        print(f"Creating {input_dir}/ — drop your CSVs here (or in subfolders)")
        input_path.mkdir(parents=True, exist_ok=True)
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    all_rows = []
    coach_combined = load_coach_combined()
    covered_days = set()
    if not coach_combined.empty:
        covered_days = set(coach_combined["date"].dt.normalize())
        all_rows.append(coach_combined)

    for path in input_path.rglob("*.csv"):
        source = classify_file(path.name)
        if not source:
            print(f"  skip (unrecognized name): {path.relative_to(input_path)}")
            continue

        if source == "coach":
            file_day = coach_file_date(path.name)
            if file_day is not None and file_day < COACH_DAILY_START and file_day in covered_days:
                print(f"  coach        skip {path.name} (already in the Dec 15-20 rebuild)")
                continue

        print(f"  {source:12} ← {path.relative_to(input_path)}")
        df = process_file(path, source)
        if not df.empty:
            all_rows.append(df)

    if not all_rows:
        print("No usable bet CSVs found.")
        return

    raw = pd.concat(all_rows, ignore_index=True)
    bankrolls = build_bankrolls(raw)

    print("\n=== Bankroll tapes written ===")
    for source, df in bankrolls.items():
        out_path = Path(OUTPUT_DIR) / f"bankroll_{source}.csv"
        df.to_csv(out_path, index=False)
        final = df["cumulative"].iloc[-1] if not df.empty else STARTING_BANKROLL
        n_days = len(df)
        total_bets = int(df["n_bets"].sum())
        print(f"  {source:12} {n_days} days | {total_bets} bets | final ${final:,.2f} → {out_path}")

    combined = pd.concat(bankrolls.values(), ignore_index=True)
    combined_path = Path(OUTPUT_DIR) / "bankroll_all.csv"
    combined.to_csv(combined_path, index=False)
    print(f"  combined     → {combined_path}")

    print("\n✅ Done. Drop new nightly CSVs in the digestor folder and re-run.")


if __name__ == "__main__":
    # --- Register any extra bots here (or leave empty) ---
    # register_bot("momentum", "momentum_bets_")
    # register_bot("fade", ["fade_bets_", "fade_"])

    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=DEFAULT_DIR, help="Folder containing bet CSVs (searches recursively)")
    args = parser.parse_args()
    main(args.dir)
