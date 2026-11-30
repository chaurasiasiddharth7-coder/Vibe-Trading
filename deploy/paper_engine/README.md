# Vibe-Trading paper engine (NSE, paper only)

What it does every trading day at 16:15 IST:
1. Downloads daily bars (Kite if logged in, otherwise Yahoo).
2. Paper-fills yesterday's orders, manages stops and trailing exits, closes trades.
3. Scans for new signals across 9 stock strategies, queues orders for the next session (1% risk, 25% position cap, max 3 open per strategy, one strategy per stock).
4. Runs the ETF rotation on the last trading day of the month.
5. Writes the report (`/`), the screener rankings (`/api/rank/...`) and positions (`/api/positions.json`).
At 16:30 it also re-tests ORB v3 on the last 60 days of 5-minute data (`/orb.html`).

There is no order-placing code in this package, so it cannot trade real money.

## Install (from your Mac)
```
bash ~/vt_mvp/vt_engine/deploy.sh              # VPS root@2.25.236.103
```
It prints your report link and access key at the end.

## Kite (optional, data only)
On the VPS: edit `/opt/vt_engine/.env`, add `KITE_API_KEY` and `KITE_API_SECRET`. Each morning:
```
cd /opt/vt_engine && set -a && . ./.env && set +a
./venv/bin/python kite_login.py           # open the URL, log in, copy request_token
./venv/bin/python kite_login.py <request_token>
```
Without it, Yahoo daily data is used.

## Screener API (for the strategy picker)
All calls need `?key=<VT_KEY>` or header `X-VT-Key`.
- `GET /api/rank/index.json` - every strategy: id, name, status, profit factor by period, verdict, today's buy-idea count.
- `GET /api/rank/<STRATEGY_ID>.json` - `research` (how it works, PF by period, trades, verdict, weak spot), `switch` (track-record switch state) and `ideas`: every stock ranked for that strategy.
  - `score` 100 = buy idea today (order for next session), 1-99 = setting up, absent = no setup
  - buy ideas include `entry`, `entry_type` (next open / limit), `stop`, `risk_per_share`, `target_2r`
  - shares for the screener's "most I'm willing to lose" box: `floor(max_loss / risk_per_share)`
- `GET /api/positions.json` - paper equity, open positions, pending orders, closed trades.

The server is plain HTTP on port 8787. A browser page served over HTTPS (Vercel) can't call it directly: call it from a server route (Next.js API route / server action) and keep the key on the server.
