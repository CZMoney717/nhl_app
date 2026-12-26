# Coach ↔ Kalshi connection

Starter equipment for the NHL Goal-Diff Coach to place and track live bets on Kalshi.

Lives at: `NHL_PROJECT/NHL_PROJECT/coach/kalshi/`
(so Syncthing keeps the laptop and the future Raspberry Pi identical)

## What this gives the Coach

- Authenticated client (`kalshi_client.py`) that signs requests.
- Market discovery helpers (`markets.py`) for NHL-related contracts.
- Guarded order placement (`orders.py`) with size and price limits.
- Balance, positions, and resting-order snapshot.
- No game picking, no grading. Pure execution plumbing.

## Setup

1. Create a Kalshi API key on the live account:
   - Account → Account & security → API Keys → Create Key
   - Save the API Key ID and the downloaded private key. Kalshi will not show the private key again.

2. Keep the private key **out of this synced folder** when you can:

   ```bash
   mkdir -p ~/.kalshi
   mv /path/to/downloaded.key ~/.kalshi/kalshi.key
   chmod 600 ~/.kalshi/kalshi.key
   ```

3. Install deps:

   ```bash
   cd NHL_PROJECT/NHL_PROJECT/coach/kalshi
   pip install -r requirements.txt
   ```

4. Point the client at the key and check the balance. This does not place an order.

   ```bash
   export KALSHI_API_KEY_ID=your-uuid
   export KALSHI_PRIVATE_KEY_PATH=$HOME/.kalshi/kalshi.key
   python check_balance.py
   ```

The client always uses `https://external-api.kalshi.com/trade-api/v2`. A demo URL is rejected.

If those variables are unset, `from_env()` reads `api_key_id.txt` and `coach.txt` in this folder. That fallback is only so the current laptop layout still runs. `coach.txt` is a live private key inside a folder Syncthing copies. Move it to `~/.kalshi/kalshi.key` and delete `coach.txt`.

## Order shape

Create Order V2 is `POST /portfolio/events/orders`.

- `side`: `bid` buys YES. `ask` sells YES, which is the same as buying NO at `1 - price`.
- `price`: YES price in dollars, from `0.01` to `0.99`, sent as a string like `0.5600`.
- `count`: contract count, sent as a string like `10.00`.
- `self_trade_prevention_type`: required. Default is `taker_at_cross`.
- A `201` means Kalshi accepted the order. Read `remaining_count` to see if it is still resting.

`place_limit` refuses more than 50 contracts.
