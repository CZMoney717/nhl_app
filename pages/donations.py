"""Optional crypto tips. Addresses live in wallets.json next to this file."""

import json
from pathlib import Path

import streamlit as st

# Replace a value in wallets.json to point at a different wallet.
WALLETS_PATH = Path(__file__).resolve().parent / "wallets.json"
COINS = (
    ("BTC", "Bitcoin"),
    ("LTC", "Litecoin"),
    ("ADA", "Cardano"),
)

st.set_page_config(page_title="Support the Site", layout="centered")
st.title("Support the Site")
st.markdown(
    "This site is free. Charts, goal-diff data, and daily consensus picks are free.\n\n"
    "If you’ve found the information useful and want to help cover server costs or keep it running, "
    "you can donate with crypto. No paid picks, no paywalls — just an optional tip if the site has been valuable to you."
)

if not WALLETS_PATH.exists():
    st.warning("Add wallet addresses in pages/wallets.json.")
    st.stop()

wallets = json.loads(WALLETS_PATH.read_text())
for key, label in COINS:
    st.subheader(label)
    # Drop the address for this coin into wallets.json under this key.
    address = str(wallets.get(key, "")).strip()
    if address:
        st.code(address, language=None)
    else:
        st.text(f"Add the {key} address in wallets.json")
