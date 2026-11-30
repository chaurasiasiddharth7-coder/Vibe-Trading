# NSE strategy research, paper engine and screener strategy picker (20-30 Nov 2026)

## What was tested
17 strategy ideas, about 175 versions, on NSE data with Zerodha charges and 0.05% slippage:
- 1-minute bars for 94 F&O stocks, Jan 2022 - Feb 2023 (intraday ideas)
- daily bars for ~95 large caps, 2015 - Nov 2026 (swing ideas): tuned on 2016-21, chosen on 2022-24, checked on 2025-26
- Yahoo 5-minute bars, 1 Sep - 30 Nov 2026 (unseen check for ORB and ORB + FVG)

## Result (profit factor 2016-21 / 2022-24 / 2025-26)
| Strategy | PF | Status |
| --- | --- | --- |
| Volatility squeeze, daily | 1.16 / 1.26 / 1.23 | paper |
| Base breakout (tight 20-day range, 2x volume) | 1.17 / 1.67 / 1.47 | paper |
| RSI-2 dip in strong stocks, limit entry | 1.44 / 1.22 / 1.25 | paper |
| Bollinger dip, limit entry | 1.15 / 1.03 / 1.15 | paper |
| RSI divergence reversal | 1.89 / 1.95 / 1.08 | paper (small sample) |
| Squeeze v5 (strong close + smart stop) | 1.96 / 2.24 / 1.00 | paper beside v4 |
| Relative-strength pullback + track-record switch | 1.64 / 2.71 / 1.67 (14 trades) | paper |
| ETF rotation NIFTY/JUNIOR/GOLD BeES | Sharpe 1.12 / 1.29 / +82% (gold) | paper |
| 52-week-high breakout | 1.29 / 1.45 / 0.63 | watch only |
| 50 EMA pullback | 1.14 / 1.69 / 0.97 | watch only |
| ORB v3 (intraday) | 1.10 / 1.17 / 1.04 on Sep-Nov 2026 | experiment |
| ORB + FVG (r/Trading) | PF 0.44 on Sep-Nov 2026 | rejected |

Rejected: intraday VWAP mean reversion, news-dip buy (price only), intraday/1h squeeze, plain RSI-2, gap-down
absorption, Fibonacci pullback, double bottom (breakeven after a fix), 1R/2R partial exits (lowered PF everywhere).

Main lessons: intraday stops (0.3-0.9%) are too tight for Indian costs; daily bars fixed that. Mean reversion
needed a better entry price (limit order), not new indicators. Momentum strategies broke in 2025-26.
Caveat: the daily universe is today's large caps (survivorship bias flatters swing results).

## What shipped
- `agent/src/alphadesk/strategy_rank.py` + `GET /api/desk/strategy-rank[/catalog]`: rank a desk stock list by one
  tested strategy (buy idea today / setting up), with the strategy's research.
- Screener (Guide page): a Strategy picker in "Your settings"; picking one shows its research card and the ranked list,
  shares sized from "Most I'm willing to lose".
- `deploy/paper_engine/`: standalone paper engine running on the VPS (`/opt/vt_engine`, daily 16:15 IST, port 8787,
  key-protected report and rankings; no order code). Mac helpers in `deploy/paper_engine/mac/`.
