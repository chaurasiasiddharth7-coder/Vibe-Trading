# Order block Setups ranking test, 22 Dec 2026

Code: `agent/scripts/ob_rank_study.py` (run from agent/: `python3 -I scripts/ob_rank_study.py DATA_DIR OUT_DIR`). The page uses the refined order in `order_block_desk.setups_list`.

Rebuilt the Order blocks page's Setups list at every NSE close, 2013 to 4 Dec 2026, point-in-time top 200 stocks, end-of-day view (no OI or ban list history). 148,386 past setups (74,401 bullish, 73,985 bearish). Outcomes: next 5 sessions' move in the setup's direction after 0.25% round-trip cost, and the page's plan (limit at block edge, stop, 2R, 10 sessions) in R with unfilled = 0.

Bullish setups, average move over the next 5 sessions after cost:
| Period | All setups | Top 5 by current ranking | Top 5 by refined ranking |
|---|---|---|---|
| 2013-2019 (used to choose) | -0.38% | -0.52% | -0.29% |
| 2020-2026 (check) | -0.12% | -0.26% | -0.14% |

Plan R per suggestion, 2020-2026: all -0.010, current top 5 -0.019, refined top 5 -0.009.
Rank correlation with plan R, 2020-2026: current ranking -0.034 (t -5.1), refined +0.030 (t +4.4).

Refined bullish ranking (equal-weight daily percentile ranks): calmer stock (lower ATR %), normal volume (lower relative volume), smaller clean move today, nearer its 52-week high, older waiting block. Chosen from 2013-2019 signs only.

Bearish setups: the refined ranking did not hold in 2020-2026 (top 5 -0.40% vs all -0.48% and current -0.30%). No change suggested.

Reading: the current ranking puts the biggest clean up-moves first, and those did worse than average the next week. The refined order stops that, but even its top picks lost money on average after costs.
