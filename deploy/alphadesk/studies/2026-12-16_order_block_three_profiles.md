# Order blocks, three risk profiles: daily NSE backtest

> Added to the desk on 16 Dec 2026 as paper-only strategies. All three failed this study. Paper traded
> briefly from 17 Dec, then retired as strategies the same day at Sid's request: order blocks stay on the
> Suggestions page as a board of ideas only. A follow-up test of four filters (sweep, price gap, time exits,
> weekly blocks; 30 versions) found none that beat holding the Nifty 200.

Goal: build an order block (OB) strategy in the style of order-block.com, run it at three
profit ratios (low, medium and high risk), and build a suggestion board like the site's
"Liquidity Board". Everything here was rebuilt from the site's public pages and its published
formula notes. None of its code, data or paid content was used.

Code: `agent/src/alphadesk/order_blocks.py` (detector, plans, board, paper scan),
`agent/scripts/ob_study.py` (this study), tests in `agent/tests/test_alphadesk_order_blocks.py`.
Run: `cd agent && python3 -I scripts/ob_study.py <eod2_data dir> <out dir>`.

## Bottom line

- **All three profiles lose money after costs.** Longs made -5.3%, -4.0% and -4.2% a year
  from 2013 to Dec 2026, with falls of 50% to 56%. The Nifty 200 made +11.9% a year.
- **They do worse than random levels.** The same trades placed on random past price levels
  (same side, same zone width and distance in ATR) made +0.4% to +1.4% a year. So the order
  block itself adds nothing on daily NSE data; if anything it picks slightly worse levels.
- **Changing the profit ratio barely matters.** 1.5R, 2.5R with breakeven and 4R with a
  trailing stop all land at about -4% to -5% a year. The win rate moves (41%, 25%, 33%) and
  the average R stays near zero before costs.
- **Costs push it from flat to clearly negative.** Average R is about +0.05 before costs.
  At double costs every profile loses 11% to 12.5% a year.
- **Shorts are worse** (-8.8% to -9.7% a year) and no better than random levels.
- **The board score doesn't pick winners on daily data.** Buying the top 5 bullish movers at
  the close did worse than buying the average stock. The bearish list did fall more than the
  average stock, but shorting it still lost money after costs.

## Method

- **Data:** NSE daily bhavcopy (eod2_data), split and bonus adjusted. Universe each day is the
  top 200 stocks by 60-day median traded value, known that day (point in time).
- **Period:** 1 Jan 2013 to 4 Dec 2026. Rs 10 lakh, 10 slots, risk-sized, costs 0.125% a side
  (same as the earlier swing test), and a double-cost run.
- **Order block:** the last opposite-colour candle before a move that breaks the latest swing
  high (bullish) or swing low (bearish). Swings are 2-bar fractals and only count 2 bars after
  they form, so there is no look-ahead. The move must close at least 1.5 ATR past the block's
  far edge, and the block must sit within 10 bars of the move. Bullish zone is the candle's open
  to its low; bearish zone is its open to its high.
- **Entry:** limit order at the near edge of the zone, live for 10 sessions. A gap into the
  zone fills at the open. A close through the far edge, or a gap past the stop, cancels it.
  A newer block on the same side replaces the older one.
- **Stop:** far edge plus 0.2 ATR (ATR when the block formed). Skip if risk is under 0.15 ATR
  or over 4 ATR. If stop and target are both touched in one bar, the stop counts (worst case).
- **Filters:** stock above its 200-day average and Nifty above its 200-day average for longs,
  the reverse for shorts.
- **Profiles:** all exit after 20 sessions at the latest.

| Profile | Target | Management |
|---|---|---|
| Low risk (`ob_low`) | 1.5R | fixed stop and target |
| Medium risk (`ob_medium`) | 2.5R | stop moves to entry at 1R |
| High risk (`ob_high`) | 4R | 1.5 ATR trailing stop |

## Results, longs

| Profile | CAGR | Worst fall | Trades | Win rate | Avg trade | Profit factor | Random levels CAGR | Double costs CAGR |
|---|---|---|---|---|---|---|---|---|
| Low risk 1.5R | -5.3% | -56% | 4,407 | 41.4% | -0.14% | 0.94 | +0.4% | -12.5% |
| Medium risk 2.5R | -4.0% | -50% | 4,173 | 25.4% | -0.09% | 0.95 | +1.4% | -10.9% |
| High risk 4R | -4.2% | -55% | 4,810 | 32.6% | -0.09% | 0.95 | +1.3% | -12.1% |
| Nifty 200 buy and hold | +11.9% | -38% | | | | | | |

Random levels is the mean of 5 seeds. First and second half (2013-2019, 2020-2026): low -5.9% / -4.7%,
medium -6.4% / -1.6%, high -3.5% / -4.9%. Worst years were 2018, 2022 and 2024 (-17% to -27%).

Only taking a block when the stock is on that day's bullish board raised the result to about
-3% a year, still a loss.

## Results, shorts

| Profile | CAGR | Worst fall | Trades | Random levels CAGR |
|---|---|---|---|---|
| Low risk 1.5R | -9.6% | -79% | 1,699 | -9.3% |
| Medium risk 2.5R | -9.7% | -80% | 1,639 | -9.9% |
| High risk 4R | -8.8% | -75% | 1,863 | -9.2% |

Shorts would need futures or intraday shorting in practice. Paper trading takes longs only.

## Board score test

Score = (last - open) / open %, divided by the average daily (high - low) / open % over 34 sessions,
and set to 0 unless the move on one side of the open is more than twice the other side. Top 5
each day, entry at the next open, 0.25% round trip.

| List | Hold | Avg net | Win rate | Average stock, same days |
|---|---|---|---|---|
| Bullish, buy | 1 day | -0.51% | 37% | -0.37% |
| Bullish, buy | 5 days | -0.32% | 45% | -0.14% |
| Bearish, short | 1 day | -0.05% | 49% | -0.13% |
| Bearish, short | 5 days | -0.19% | 49% | -0.37% |

## Caveats

- **Daily data only.** order-block.com works on intraday charts. Intraday order blocks need 1 or
  5 minute candles from the broker, which the desk doesn't store yet. The board score itself only
  needs today's open, high, low and last price, so with Kite quotes the board runs live through
  the day; the order blocks under it still come from daily candles.
- The board formula is my reading of the site's public description; its exact settings may differ.
- Stocks delisted more than a year before the data snapshot are missing (some survivorship bias).
  Dividends are not included, which slightly understates the longs and the benchmark.
- The paper ledger charges 0.15% a side, a little more than this study.
- 12 configurations were tested (3 profiles x 2 sides x base, board filter); none passed, so no
  tuning was done afterwards.
