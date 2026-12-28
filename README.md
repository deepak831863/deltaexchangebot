# Delta GridBot

Full-stack **Futures Grid Bot** dashboard for **Delta Exchange India** (with Global & India Testnet support), built with React + Tailwind + TradingView `lightweight-charts`, FastAPI (Python 3.12+), MongoDB, and a 24/7 background bot worker.

> **Risk Disclaimer:** Trading leveraged perpetual futures carries substantial risk and can result in total loss of margin. Always start in **Paper trading** mode, validate on **India Testnet**, and never enable withdrawal permissions on your API keys.

---

## Features

- **Markets (`/`)**: Live perpetual futures from `GET /v2/products` + `/v2/tickers` with dynamic classification into **All**, **RWA** (count never hardcoded), **Favourites**, **Crypto**, **Commodities**, and **Stocks**. Includes search, refresh, favourite stars, leverage/RWA/fee badges, and one-tap **Create grid**.
- **Grid Create**: Copy Strategy presets (including built-in `SLVONUSD` Long 49–55, step 0.50 / 12 grids, 1 contract, 2x) or Customize. Supports Long / Short / Neutral, ATR-14 **Smart parameters** (fallback ±5%), **Preview Grids** on TradingView chart, net profit per grid formula (`step/price - 2 × fee`), leverage slider, isolated/cross margin, Auto reserve, optional Trigger / Stop-Loss / Take-Profit, **Open initial position** (default off), out-of-range warning, balance/min-size blocking, and confirmation popup before any order.
- **Bulk Create (RWA)**: Creates a grid bot on every dynamically returned RWA perpetual market with a ±% range, previewing every bot, total margin needed, and any skipped market with reason before confirming.
- **My Bots (`/bots`)**: Live stream status pill, **Portfolio profit (all bots)** chart (`1H / 24H / 7D / All`, default `All`) combining running & stopped bots permanently, total investment & PnL, Running / History tabs, **Stop** (prompts whether to close position), **Add margin**, **Details**, and emergency **Stop all**.
- **Bot Details (`/bots/:id`)**: Candlestick chart with grid lines and buy/sell fill markers, open orders, filled orders, and position metrics (size, entry, est. liquidation, unrealized PnL).
- **Delta Orders (`/delta`)**: Live account data (Open orders, Positions, Fills, Order history) with bot orders tagged via client order IDs starting with `g`, plus clear API error text.
- **Settings (`/settings`)**: Paper trading & Testnet toggles, India (`https://api.india.delta.exchange`), Global (`https://api.delta.exchange`), and India Testnet (`https://cdn-ind.testnet.deltaex.org`) endpoints, encrypted API key storage (Fernet), masked key display, **Test Connection** (`GET /v2/wallet/balances`), Delete keys, detected server IP with copy button, daily max loss, and API failure circuit breaker.

---

## Project Structure

```text
delta-gridbot/
├── .env.example
├── requirements.txt
├── pytest.ini
├── backend/
│   ├── main.py              # FastAPI app + SPA serving + safe Ctrl+C shutdown
│   ├── config.py            # Environment & endpoint resolution
│   ├── db.py                # MongoDB async client, indexes, defaults
│   ├── security.py          # bcrypt auth, JWT cookie, Fernet secret encryption
│   ├── logging_setup.py     # Rotating logs (orders, fills, errors, pnl, connection)
│   ├── delta_client.py      # HMAC-SHA256 signer & REST client + failure tracker
│   ├── delta_ws.py          # Private WebSocket client (heartbeat + backoff)
│   ├── market_service.py    # Cached /v2/products, /v2/tickers, /v2/history/candles
│   ├── grid_math.py         # linspace levels, tick/lot rounding, margin & liq math
│   ├── bot_engine.py        # Long/Short/Neutral fill-to-next-order state machine
│   ├── paper_engine.py      # Live-price paper trading simulator
│   ├── worker.py            # 24/7 asyncio worker + 15s REST reconciliation
│   ├── safety.py            # Balance guard, daily max loss, max position, events
│   ├── auth_routes.py       # /api/auth/*
│   ├── routes/              # markets, settings, delta_account, bots, portfolio
│   └── tests/               # pytest unit tests
└── frontend/                # React + Vite + Tailwind + lightweight-charts
```

---

## Quick Setup

### 1. Prerequisites
- **Python 3.12+**
- **Node.js 20+** and `npm`
- **MongoDB** running locally (`mongodb://localhost:27017`) or MongoDB Atlas URI

### 2. Configure Environment
Copy `.env.example` to `.env` and fill in secrets:

```powershell
Copy-Item .env.example .env
# Generate a strong Fernet encryption key:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Generate a JWT secret:
python -c "import secrets; print(secrets.token_hex(32))"
```

Update `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `JWT_SECRET`, and `ENCRYPTION_KEY` in `.env`.
> If `ADMIN_PASSWORD` is left blank or `change-me-strong-password`, the web UI presents a first-run admin setup screen on your first visit.

### 3. Install Backend Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

### 4. Build Frontend

```powershell
cd frontend
npm install
npm run build
cd ..
```

### 5. Run the Server (Production Single-Process)
FastAPI automatically serves the built `frontend/dist` bundle alongside `/api/*`:

```powershell
.\.venv\Scripts\uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser and sign in.

### Development Mode (Hot Reload)
Terminal 1 (backend):
```powershell
.\.venv\Scripts\uvicorn backend.main:app --reload --port 8000
```
Terminal 2 (frontend):
```powershell
cd frontend
npm run dev
```
Open `http://localhost:5173`.

---

## Running Unit Tests

```powershell
.\.venv\Scripts\pytest -v
```

Covers:
- HMAC-SHA256 request signing (`GET` query strings, `POST` JSON body, headers, leading slash)
- Fernet secret encryption round-trip and API key masking
- `linspace` grid levels (including `SLVONUSD` 49–55 / 12 grids preset)
- Tick size rounding, fee-adjusted profit per grid, required margin, liquidation estimate
- `g`-prefixed client order IDs and validation blockers
- Long / Short / Neutral initial orders, initial position checkbox, fill-to-next-order logic, duplicate-level guards, position accounting, and SL/TP triggers

---

## Moving from Paper → Testnet → Live

1. **Paper Trading (default on first run):** Create single or bulk RWA bots using live public prices. Simulated fills appear in **Bot Details** and **Portfolio profit**.
2. **India Testnet:**
   - Create a Testnet API key on Delta Exchange India Testnet.
   - **Enable only Trade permission. Disable withdrawal. Whitelist your server IP** (shown in **Settings** with a copy button).
   - In **Settings**, leave **Testnet** ON, paste your key & secret, click **Save**, then **Test Connection** (`GET /v2/wallet/balances`).
   - Switch **Paper trading** OFF to test real signed post-only/reduce-only orders against `https://cdn-ind.testnet.deltaex.org` and `wss://socket-ind.testnet.deltaex.org`.
3. **Live Trading:**
   - Only after verifying Testnet behavior, add your Live API key (Trade only, withdrawal disabled, IP whitelisted).
   - Turn **Testnet** OFF (confirmation prompt shown) to target `https://api.india.delta.exchange` (or `https://api.delta.exchange` for Global).

### Shutdown & Restart Behavior
- **Pressing `Ctrl+C` / stopping the server** cleanly shuts down the worker and **leaves all live orders active on Delta Exchange**.
- **Restarting the server** reloads active bots from MongoDB, reconciles against Delta open orders, fills, and positions (by `g`-prefixed client order IDs), and resumes without duplicates.
- **Clicking Stop on a bot** cancels that bot's open orders and asks whether to close its position.

---

## Rotating Logs
Written to `backend/logs/` (5 MB × 5 backups each):
- `orders.log` — order placements, replacements, cancellations
- `fills.log` — executed fills, fees, realized PnL
- `errors.log` — API errors, rejections, circuit-breaker alerts
- `pnl.log` — periodic PnL snapshots
- `connection.log` — market feed, WS connect/reconnect, startup/shutdown events
