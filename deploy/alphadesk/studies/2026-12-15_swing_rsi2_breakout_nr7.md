# Three NSE swing strategies: RSI(2) pullback, 52-week-high breakout, NR7 inside-day

> Retired on the desk on 16 Dec 2026 as failed strategies. Study run 15 Dec 2026. Code:
> `agent/scripts/swing_study_backtest.py` (portfolio backtest) and `agent/scripts/swing_study_lab_check.py`
> (the Lab's own backtester on the parts its rule language can express).


Verdict: none of the three beats simply holding the Nifty 200 after costs. The breakout and NR7 setups lose money. RSI(2) without a stop roughly matches the index with a deeper drawdown, and its edge disappears at double costs. Nothing here passes Vibe-Trading's own Lab gate.

## How it was tested
- Data: eod2_data (public GitHub dataset built from NSE daily bhavcopies, adjusted for splits and bonus issues, not dividends), last bar 4 Dec 2026. Yahoo Finance could not be reached when the study ran.
- Period: 1 Jan 2013 to 4 Dec 2026 (about 14 years).
- Universe on each date: top 200 NSE equities by 60-day median traded value, price at least Rs 20, at least 260 sessions of history. Picked from data up to that date, so it does not use today's index list. Stocks delisted for more than a year are missing from the dataset, so some survivorship bias remains.
- Portfolio: Rs 10 lakh, equal slots (5 for RSI(2) and NR7, 10 for breakout), entries at the next open, best-ranked signals first.
- Costs: 0.125% a side (0.25% round trip, same as the Lab's default), plus a double-cost run.
- Benchmark: Nifty 200 index, price only (no dividends): +11.9% a year, max drawdown -38.2%. With dividends it would be about 1 to 1.5 points higher.

## Results (base costs)

| Strategy | CAGR | Max DD | Trades | Win rate | Profit factor | Avg trade | Double costs CAGR |
|---|---|---|---|---|---|---|---|
| RSI(2) pullback, 5% stop (as written) | -19.6% | -96.8% | 5,607 | 55% | 0.89 | -0.22% | -31.7% |
| RSI(2) pullback, no stop, 10-day limit (Connors original) | +13.8% | -43.4% | 3,967 | 64% | 1.15 | +0.28% | -1.3% |
| 52-week-high breakout | -1.2% | -53.9% | 1,872 | 34% | 0.97 | +0.05% | -4.4% |
| NR7 inside-day breakout (worst case inside a bar) | -31.7% | -99.5% | 3,863 | 20% | 0.54 | -0.67% | -31.7% |
| NR7 inside-day breakout (best case inside a bar) | -12.8% | -86.3% | 5,483 | 28% | 0.86 | -0.15% | -28.3% |

Notes:
- RSI(2): the 5% stop is what kills it; Connors said stops hurt this system, and the test agrees. Without a stop it beat the index in 8 of 14 years but lost 22.8% in 2025 and has a deeper drawdown than the index. Half the gross edge goes to costs.
- Breakout: gross average trade +0.23%, eaten by costs. Lost 20 to 27% in 2018, 2022 and 2024.
- NR7: with daily bars it's impossible to know whether the day's low came before or after the breakout, so both bounds are shown. Both lose.

## Vibe-Trading's own Lab backtester
I ran the repo's `strategies.backtest` (branch alphadesk/snapshot) on the parts the Lab rule language can express, over 10 years, on today's 100 most traded stocks (like the Lab's nifty100 list, which also uses today's members):

- RSI(2) Lab version (above 200-day average, RSI(2) below 10, 15% stop, out after 5 days): 6,770 trades, +0.11% average, gate FAILED (first half loses, loses at double costs, loses without its best 5% of trades).
- 52-week-high breakout Lab version (close above the 250-day high, volume 1.5x, above 200-day average, 2 ATR stop, 3 ATR trailing stop, 20 days): 1,701 trades, +0.91% average, gate FAILED only on "still profitable without its best 5% of trades".

The breakout looks good on today's biggest stocks and loses on the point-in-time universe. That gap is survivorship bias: today's top 100 are the stocks that went on to win.

The Lab language can't yet express: exit on a close above the 5-day average, exit on a close below the 20-day EMA, the top-20% relative strength rank, the Nifty 200 trend filter, or the NR7 inside-day pattern. The paper ledger also settles only on stop and target.

## What I couldn't control for
- Delisted stocks gone for over a year are missing from the data.
- Dividends are not in the prices (small effect on 3 to 13 day trades).
- Order within a day's bar is unknown; stops are assumed hit first except where marked.
- Variants tested: 5 rule sets in total (the 3 as written plus RSI(2) without a stop and the NR7 best case). Few, so overfitting risk is low, but the no-stop RSI(2) was a second try.

## Files
- `agent/scripts/swing_study_backtest.py`: run `python3 -I agent/scripts/swing_study_backtest.py DATA_DIR OUT_DIR`, where DATA_DIR is a clone of eod2_data
- `agent/scripts/swing_study_lab_check.py`: run `python3 -I agent/scripts/swing_study_lab_check.py agent DATA_DIR OUT_JSON`

Data source: https://github.com/BennyThadikaran/eod2_data
