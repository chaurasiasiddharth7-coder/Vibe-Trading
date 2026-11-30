# TradingAgents on the signal board: pre-registered test (v1)

Written and committed **before the first question is asked**. The git commit time of this file is the proof
that the rules below came first. `agent/src/alphadesk/ta_study.py` stores this file's SHA-256 and every
study report says whether the file still matches. If any rule changes, it becomes v2 with a new file, and
the v1 data is reported apart, never pooled with v2.

Paper only. TradingAgents never decides a trade, never changes the board's four votes, and never opens or
closes a practice trade. It is an experiment that runs next to the board.

## Question

Does TradingAgents' BUY / HOLD / SELL view on the board's long ideas tell us anything about the next
10 trading days that the board's own score doesn't already tell us?

## Who is eligible

Each NSE session D, every row that is a long (`side == LONG`), a stock (not a fund) and scores at least 3,
on the first board scanned inside the question window (below). The desk scans the core list at 19:45 IST
on trading days for this, after the evening bhavcopy update. A day is enrolled once; later scans that day
change nothing. That is the **eligible pool** for D.

## Random assignment

- Shuffle the pool with a random generator seeded by `sha256("ta-prereg-v1|" + D)`, so anyone can redo the
  shuffle and check it.
- The first `k` stocks are the **researched arm** (`k` = the daily budget, `TA_DAILY_MAX`, default 5). Every
  other eligible stock is the **control arm**.
- The arm, the shuffle position, the board score, the Kronos forecast and the reference close are saved for
  every eligible stock, in both arms, before any answer comes back.

## When questions may be asked

Only after session D has closed and before the next session opens: from 15:30 IST on D to 09:15 IST on the
next weekday. Outside that window nothing is asked, so no answer can see prices from after the reference
close.

## What is saved per question

The verdict, the confidence, the one-line reason, the full answer, the whole event stream (tool calls,
tool results and sources, capped at 300 kB, gzipped), the tokens used and the time taken.

**Look-ahead flag:** any date written in the answer or the tool results that is later than D marks the
answer as `leak_suspect`. These answers are kept and counted, but left out of every test. This is a text
heuristic: it can miss leaks and can also flag harmless dates (such as a results date that was announced in
advance). If more than 5% of answers are flagged, the report says so at the top.

**Repeat check:** a random 10% of researched stocks (seeded the same way) are asked a second, identical
question the same evening. Agreement is measured as Cohen's kappa on BUY / HOLD / SELL.

## Outcomes

- Prices: the local NSE bhavcopy store, split- and bonus-adjusted with only the factors known at the end of
  each day (`backtest/loaders/nse_store`), plus the NIFTY 500 index from the same store.
- **Forward excess return at h sessions** = (adjusted close at D+h ÷ adjusted close at D − 1) minus the
  same for NIFTY 500. Horizons: **10 sessions (primary)**, 5 and 20 (secondary).
- These are not practice-trade results. No stop, target or exit rule is involved.

## Primary test (H1)

- **Signed score** for each researched answer = vote (BUY +1, HOLD 0, SELL −1) × (confidence ÷ 100, or 0.5
  if no confidence was given).
- **Measure:** partial Spearman correlation (IC) between the signed score and the 10-session forward excess
  return, after taking out the board score. Method: rank both, regress each rank on the board score's
  rank, then correlate what's left over.
- **Null (the dummy indicator):** 10,000 shuffles of the verdicts within each day, which keeps each day's
  mix of BUY / HOLD / SELL. p = the share of shuffles whose IC is at least the real one (one-sided).
- **Confidence range:** a bootstrap over days (resampling whole days, 5,000 times), because stocks on the
  same day share the market.

## Sample size and when to stop

- An IC of 0.10, one-sided α = 0.05, power 0.8: (1.645 + 0.842)² ÷ atanh(0.10)² + 3 ≈ 617 answers. Inflated
  by 1.3 for same-day clustering: **n = 800 usable answers** (not leak-suspect, with a 10-session outcome).
  At 5 a day that is about 160 sessions, roughly 8 months. A bigger daily budget shortens it; n doesn't
  change.
- **Weekly looks** are reported, but success can only be declared early if p < 0.001 with n ≥ 200
  (Haybittle–Peto).
- **Final verdict** at n ≥ 800: "edge" if p < 0.05; otherwise "no edge found".
- **Futility:** at n ≥ 400, if the upper end of the 90% bootstrap range for the IC is below 0.02, stop and
  report "no edge found".

## Secondary checks (reported; none can turn a failed H1 into a pass)

- **H2:** mean 10-session excess return of researched BUYs minus the control arm, and of researched
  HOLD + SELL minus the control arm. Bootstrap ranges over days.
- 5- and 20-session versions of H1.
- **Calibration:** Brier score of BUY confidence against "excess return > 0" at 10 sessions, with a
  reliability table by confidence band.
- **Repeat agreement:** once there are at least 20 repeated pairs, kappa below 0.4 means the view is too
  noisy, and the board shows the badge as "unreliable" whatever H1 says.
- **Missing answers** (errors, timeouts, the window closing) are counted and reported. They aren't replaced.
- **Overlap:** Spearman correlation of the signed score with the board score and with Kronos' forecast. A
  value above 0.6 means it is mostly repeating what the board already knows.
- **Cost:** tokens and minutes per answer.
- **Practice-trade split:** results of practice trades by the view at entry (as for Kronos). Descriptive
  only, because those trades aren't randomised.

## What doesn't count as evidence

Hand-picked examples, the reasons it gives, a good week, or anything checked on past prices (the models
already know what happened later).
