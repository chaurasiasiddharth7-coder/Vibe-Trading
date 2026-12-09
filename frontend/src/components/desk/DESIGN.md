# AlphaDesk Desk — DESIGN.md

Scope: the `/desk` route only. Reference: Refero **Mercury** ("Alpine banking at blue hour") for restraint and number-first hierarchy; the host app's Tailwind tokens win for color and type.

## North star

A trading slip, not a dashboard. Three lists answer one question: what does the model say to buy, short, and avoid today, and how much should I trust it.

## Theme / tokens

Host tokens only: `background`, `card`, `border`, `muted`, `muted-foreground`, `foreground`. Semantic accents:

| Role | Class | Use |
|---|---|---|
| Long | `emerald-400/500` | Long list header, long targets |
| Short | `rose-400/500` | Short list header, stops |
| Steer clear | `amber-400/500` | Avoid list, trust warnings |
| Neutral evidence | `muted-foreground` | Votes, reasons |

No other hues. No gradients, glows, pills-everywhere, or emoji.

## Type

Host sans for labels; `font-mono` (tabular) for every price, R, score, and date. Hierarchy by weight and size: symbol `text-sm font-semibold`, numbers `font-mono text-sm`, evidence `text-xs`.

## Layout

1. Trust strip: track record, data as-of, Kronos status. Always first.
2. Board: three columns (Long / Short / Steer clear) ≥1024px; stacked below.
3. Detail for the selected symbol: chart and evidence, with levels.
4. "Desk tools" `<details>`, closed by default: Arena, Committee, paper orders, live ticket, scorecard, ops.

Cards only where they hold interaction (rows are buttons). Max one border level.

## Components

- Board row: button, full width, ≥44px tall. Symbol, score (e.g. `3/4`), entry → target / stop, one-line reasons.
- Vote chips: four fixed slots (T S M K) as `+`, `−`, `·`.

## Motion budget (3D: none — internal tool)

- 3D ambition: **none / poster** (dashboard rule in the FCC doctrine).
- Motion 1: the selected row gets a background shift (opacity/transform only, 150ms, `ease-out`).
- Motion 2: the Scan button spinner while the universe scan runs (the only loading motion; no layout shift).
- `prefers-reduced-motion`: Tailwind `motion-reduce:transition-none`, so there are no transitions.

## Motion storyboard

| Moment | What moves | Why |
|---|---|---|
| Scan running | Spinner on the Scan button only | Shows work without layout shift |
| Board ready | Lists swap in place, "as of" date updates | Freshness is shown by the date, not by animation |
| Row select | Row tint, detail panel swaps content (no animation) | Shows the current selection |

## A11y

Rows are `<button>` elements with `aria-pressed`. Color is never the only signal: side labels and `+`/`−` glyphs carry meaning. Body contrast ≥4.5:1 on host tokens.

## Don't

- Show a "confidence %" that isn't backed by outcomes.
- Show allocation sleeves or MF playbooks on the main view.
- Put live/ops controls above the board.

## `/guide` — My Guide (plain-language page)

Same tokens and bans as the Desk. Audience: someone who doesn't know trading jargon.

- Order: trust card (practice-trade progress to 30, past-test result) → settings (max loss per trade, show/hide lists, funds, "worked in the past" filter, sort, look-up) → idea cards → my practice trades → glossary → not-advice note.
- Copy: no indicator names in the main text. Votes become sentences ("The price trend is pointing up"). R multiples become "₹X per ₹100 risked". Every tradeable card states the rupees gained if right and lost if wrong, sized from the user's max-loss setting.
- Cards hold interaction (the practice button), so cards are allowed here. One border level.
- Motion: toggle background change (150ms, `ease-out`), spinner on "Check prices again". Nothing else. `motion-reduce` disables both.
- Settings persist per browser in `localStorage` (try/catch; defaults if blocked).
- Universe picker (core, Nifty 50/100/200/500, Midcap 150, Smallcap 250), industry filter, name search, and "Show more" paging (24 cards at a time). Wide scans run as background jobs with a thin progress bar (`width` transition, 300ms, `ease-out`, disabled under reduced motion).

## Practice trades: row actions and glance (Guide page)

- Each row is three targets: symbol button (opens "at a glance": key numbers, chart with entry / cut-loss / take-profit, suggested exit), the details button, and an Actions menu (open trades only).
- Actions: Exit now (inline confirm), Move cut-loss (tighten only, applies next session), Exit style (the four existing styles). Menu closes on Escape or outside click.
- Closed trades show "What we learned" (best/worst move, same trade under each exit style). Suggestions are text only; nothing changes without the user's action.
- Motion: none added. The chevron rotation stays the only transition (150ms, `motion-reduce:transition-none`).

## Unified Dashboard (`/dashboard`)

- Replaces the separate My Guide and AlphaDesk pages. `/guide` and `/desk` redirect (`/desk` opens `?tab=chart`). Mode: Operate.
- Order: summary strip (open / finished result, winning count, track-record sentence, "needs a look" banner) → dismissible three-step welcome → tabs: Today's ideas · My practice trades · Chart and tools.
- Tabs are `role=tablist` with arrow-key navigation and the tab in the URL. The Guide instance stays mounted across the first two tabs so state is kept; Chart and tools mounts on first visit.
- The embedded pages keep their titles as screen-reader-only `h2`s so the page has one `h1`.
- Below 768px the app sidebar starts collapsed (unless the user chose otherwise).
- Motion budget unchanged: no new animation.

## At-a-glance analysis panel

Inside the glance panel (symbol click): chart with 20/50-day average lines and a pin for the latest named candle pattern; then "What the analysis says": a bullish / neutral / bearish bar with a one-line verdict, a signal list (short-term trend, long-term position, RSI, MACD, SuperTrend, Bollinger band, daily move, AI forecast), "Candle analysis" (named pattern plus the last three candles in words), and for trades "does it still hold?" (entry votes vs today). Direction is always a glyph plus a word (▲ Bullish, ▼ Bearish, ● Neutral, ⚠ Stretched), never colour alone. Logic lives in `analysisView.ts` (unit-tested).

## Shared analysis: `SymbolInsight`

One component feeds both the practice-trade glance and the "See the analysis" section on every idea card (collapsed, loads only when opened). It adds, on top of the analysis panel:
- Volume: today vs the 20-day average and 10-day buying vs selling volume (a signal row), plus a volume strip under the candles.
- Support and resistance: swing highs and lows merged within 1.5%, the two nearest each side, dashed lines on the chart, and warnings when a level sits before a take-profit or above a cut-loss.
- AI forecast on demand ("Run fresh forecast"): bypasses the cache, draws the dashed forecast line, replaces the earlier reading and lets "does it still hold" recheck the forecast. Errors are shown in plain words.
- Compact mode (idea cards): single column, no chart legend or level labels.
Backend note: Kronos predictions are serialised with a lock because the shared predictor is not safe to call concurrently.

## `/intraday` — Intraday day log (one-glance day dashboard)

Reference: Refero **Mercury** ("Alpine banking at blue hour"), the same reference as the Desk: number-first, restrained, tabular figures. Host Tailwind tokens win for color and type; this section only adds layout and behavior.

### North star

A trading diary page, not a terminal. One day at a time: what was decided at the open, how each trade moved, what the close settled at. Every day is filed, so any past day can be re-opened and studied.

### Purpose, audience

Owner and a few friends who practise on fake money and want to learn which kinds of day the rules work on. Plain words first (cut-loss, take-profit, "₹ if right / ₹ if wrong"); R multiples shown small beside rupees. Results are paper trades simulated from 5-minute prices, never fills. Real orders are placed by the user in their broker app.

### Layout (≥1024px two columns, below that one column in this order)

1. **Header row**: h1 "Intraday", day picker (previous / date / next), universe select (Nifty 50, Nifty Bank, All NSE liquid), the three run buttons (Plan open, Refresh prices, Close and settle), schedule line ("Opening scan 9:15, closing 15:35 IST · last ran …").
2. **Day strip** (`<dl>`, 2×3 on mobile, 6 across on desktop): Day type, Net result ₹, Trades taken of planned, Won / Lost / Flat, Best and worst trade, Market move (Nifty 50, Nifty Bank).
3. **Left column, "This day"**: trades in order of decision time. Row = symbol, side word (Buy / Short), decided at HH:MM, entry → cut-loss / take-profit, status (Open, Hit target, Cut-loss hit, Closed at 3:15), result ₹ and R, a path sparkline of R through the day. Below: "Planned, did not trigger" list (symbol, why).
4. **Right column, "All days"**: cumulative win ratio line, a table of days (date, type, trades, win %, net ₹) where each row is a button that opens that day, and "How each kind of day did" (type, days, trades, win %, avg R).
5. **"Schedule and rules" `<details>`**, closed by default: universe, sides, max trades a day, risk per trade, stop and take-profit style, opening range length, plus the cron lines for a system scheduler and a note on the data source (Yahoo now, Zerodha Kite later).

Cards only where they hold interaction. One border level. Rows are buttons (≥44px tall).

### Day types (text labels, no new hues)

Trend up · Trend down · Range day · Reversal day · Gap day. Defined by Nifty 50 5-minute prices (gap, open-to-close, range, where the close sits in the range, first-hour direction vs final). The page shows the rule in a tooltip-free `<details>` so the label is never a black box.

### States

Loading: skeleton lines of fixed height (no layout shift). Empty day: "No record for this day yet. Press Plan open to build it, or Close and settle to replay it from prices." Running job: spinner on the button and a thin progress bar. Offline/blip: plain sentence from `friendlyError`. Never show a P&L before the data exists; "—" instead.

### Motion budget (3D: **none / poster** — internal tool, doctrine dashboard rule)

- Tier A (signature): none. A dashboard does not get a hero scene.
- Tier B (support): (1) row/day selection tint, 150ms, `ease-out`, opacity/background only; (2) spinner on the running button; (3) job progress bar, `width` is replaced by `transform: scaleX` with 300ms `ease-out`.
- Tier C (forbidden): count-up numbers, animated sparklines, chart entrance animations, flashing P&L.
- `prefers-reduced-motion: reduce`: `motion-reduce:transition-none` on every transition and the spinner becomes static text "Working…".

### Motion storyboard

| Moment | What moves | Why | Reduced motion |
|---|---|---|---|
| Open a different day | Row tint on the table, detail swaps in place | Shows the current day | Instant swap |
| A run starts | Spinner on that button, thin bar under the header fills | Work is happening, no layout shift | Text "Working…", bar still fills without easing |
| A run ends | Day strip and trade list swap content; "as of HH:MM" updates | Freshness shown by the time, not by animation | Same |
| Trade status changes (refresh) | Status word and result change, nothing animates | Avoids flashing money figures | Same |

### Performance contract

No chart library for the sparklines or the win-ratio line: inline SVG from the data (a few hundred points at most). Page code-split like the other routes. All lists render ≤ 60 rows without virtualization; the day table pages 30 days at a time. Polling only while a job runs (every 2 s, stops on unmount).

### A11y

One h1. Day picker, run buttons and table rows are real `button`/`input` elements with visible focus rings. Color is never the only signal: Buy / Short and Won / Lost are words, results carry a + or − sign. SVG charts have a text summary in `aria-label` and a data table fallback inside `<details>`. Contrast ≥4.5:1 on host tokens. Works from 375px wide.

### Don't

- Present simulated results as fills or imply advice.
- Show a win % without the trade count beside it.
- Put the run controls anywhere but the header row.
- Add hues beyond emerald (gain), rose (loss), amber (warning, open), muted.

### `/intraday` addendum: Find trades (date-wise search)

A section under the two columns, always visible, one job: find trades across every filed day and read them date by date.

- Filters, one row that wraps: From and To (the dates the trades were taken), Symbol (part of a name), Buy or Short, Result (won, lost, flat, open), Kind of day, Index (Nifty 50, Nifty Bank). Search and Clear buttons. A backwards range shows a plain sentence and does not search.
- Summary line first: trades, days, win rate with its count, net ₹. Then the list, newest date first, 15 dates at a time with "Show more days".
- Each date is a header button (date, kind of day, trade count, day result) that opens that day above; its trades sit under it as compact rows (symbol, Buy/Short, decided time, entry, status in words, ₹). One border level, no cards.
- Motion: none beyond the existing 150ms row tint. No count-up numbers, no animated list changes.
- A11y: header buttons ≥44px, results region is `aria-live="polite"` so a new result count is announced, labels on every input.

The practice-trades list on the Dashboard gets the same idea in miniature: From and To on the date a trade was invested (opened) and a "list by date invested" switch that puts each date under its own heading with that date's result.

### Practice report (Guide page, above the practice trades)

The same one-glance report the Intraday page gives, for the fake-money trades the user places by hand or from the board. One job: show how those trades have done, day by day, without opening each trade.

- Placement: inside "My practice trades", between the four summary tiles and the filters. A native `<details>`, open by default (no stored state).
- Order: summary line, cumulative win-ratio line, day-by-day list, then three small tables (Buy vs Short, How trades ended, Open now).
- Summary line: win rate always beside its count ("38% won, of 20 trades over 6 days"), then net ₹ and net R. No bare percentages.
- Day by day: one row per date a trade was opened or closed, newest first, 30 at a time with "Show more days". Row = date, "opened N · closed M", win rate with its count, net ₹ of trades that closed that day. A day with only openings shows "—" for the result, never ₹0. Results belong to the close date, openings to the invested date, and the sentence above the list says so.
- Pressing a day row sets the existing From/To "Invested" inputs to that date, so the trades below filter by the day they were invested; pressing it again clears them. No new route.
- Chart: plain SVG, cumulative win ratio, reusing the Intraday geometry; 50% dashed line when inside the axis range; end label. Needs 2+ closing days, otherwise a sentence.
- Honesty copy: under the summary, "Fake money. Small samples swing a lot: judge this on at least 30 closed trades." Shown while fewer than 30 trades are closed.
- Motion budget (3D: none, internal tool): none added. The row tint (150ms ease-out, `motion-reduce:transition-none`) is the only transition. No count-up, no animated chart draw.
- Motion storyboard: (1) page load: report renders in its final state, no entrance; (2) press a day: the list below re-filters instantly, focus stays on the pressed row; (3) open or close the report: the browser's native `<details>`, no animation.
- A11y: chart is `role="img"` with a one-sentence `aria-label`; day rows are buttons ≥44px with `aria-pressed`; ₹ and R carry a +/− sign so colour is never the only signal; tables have header cells.
- Don't: cards inside cards, gradients, glow, new hues (reuse the emerald/rose already on the page), rounded-full pills.

## `/dashboard` — Profiles and Customize

**Who it is for:** a person with their own desk (a test user such as Ayushi, a client) next to the owner. Same pages, own data, own view.

**Data:** each profile has its own folder (`~/.vibe-trading/desk_profiles/<id>/alphadesk`): practice trades, intraday days and rules, caches, and `prefs.json`. The owner's desk is unchanged. A profile key only opens `/api/desk/*`, `/api/analysis/*` and `/api/kronos/*`, never live trading, audit export, settings or agent runs.

**Customize (one disclosure under the header, closed by default):**
1. Choices: page (Tabs / One page), spacing (Comfortable / Compact), summary tiles (Cards / One line).
2. Three tick-box dropdowns: Sections, Filters, Information rows. Each shows "n of m shown", has Show all / Hide all, closes on Esc or an outside click.
3. Summary tiles list: tick to show, arrows to reorder (no drag, so it works by keyboard).
4. "Back to the standard view". Changes apply at once and save to the profile after half a second ("Saved to your profile").

**Rules:** unticked lists store what is *hidden*, so tiles or rows added later appear by themselves. At least one tab always stays. A hidden filter stops filtering (a date range nobody can clear must not hide trades). Defaults reproduce the pre-profile dashboard exactly.

**Motion storyboard:** no new motion. The dropdown chevron turns 180° in 150 ms (ease-out, off under reduced motion). Layout switches are instant.

**Motion budget (3D: none, internal tool):** unchanged from the Desk rules above.

## `/btst` — Overnight (BTST) top-gainer picks

Same reference and tokens as `/intraday` (Mercury restraint, host tokens, no new hues). Mode: Operate.

### North star

One decision a day, made at 15:20: which top gainer to buy for tomorrow, at what two exit prices, and how much to trust it. The warnings explain why the other gainers were passed over.

### Layout (≥1024px two columns, below that one column in this order)

1. **Header**: h1 "Overnight (BTST)", Scan now, Settle (only for a past, unsettled day), schedule line (scan 15:20, settle 15:40 IST, on/off, stored prices to …). Thin progress bar while a job runs (`transform: scaleX`, 300ms `ease-out`).
2. **Trust sentence** (always first): no live trades / "Too early to trust: N of 30" / live average after costs. Replayed results are called a hypothesis until live days agree.
3. **Left, "Latest scan"**: pick card (symbol, Buy, today's gain; Buy around, Take-profit, Safety stop, Costs or Result; the three broker steps; money-per-trade input saved per browser), scan line (time, liquid stocks, % up, price source, coverage), notes in amber, then the candidate list.
4. **Candidate rows** are buttons (≥44px, `aria-expanded`): rank, symbol, gain, warning labels with ⚠ glyphs or "✓ No warnings", next-day result once settled. Expanded: each warning's sentence plus its measured 5%+ loss rate with and without it, and the plain numbers behind it.
5. **Right, "Track record"**: tablist Live days / Replayed from stored prices (never blended). Four stats; with the stop on, the per-trade figure is a range (stop first … take-profit first) because a daily bar cannot order two fills; "Same picks, no stop" beside it. By-year table (with the stop as a range, no stop), and "How the warnings did" on every settled candidate.
6. **Live days** list (rows are buttons, `aria-pressed`), then "How the rules work" `<details>` closed by default (rules, research result, stop/trailing findings, limits, not-advice line), and the cron lines when the schedule is off.

### States

No scan yet: one sentence on when it runs. Skipped day: "No trade for DATE" + why. Waiting for tomorrow: outcome text "Waiting for tomorrow's prices". No replay: button "Build the replay" (needs the NSE store; says so when missing). Errors via `friendlyError`.

### Motion

Row tint and chevron rotation (150ms `ease-out`), spinner on the running button, progress bar. `motion-reduce` disables all of them. No count-ups, no chart animation.

## Dashboard: live prices ("Open trades right now")

- A section under the summary tiles, only when the account may see live prices (owner) and there is an open trade. One line per open trade: symbol and Buy/Short word, live price, today's move, distance to take-profit and cut-loss (sm and up), and the result in rupees. Result keeps its sign (+ or −) next to the colour.
- The "Open trades" and "Winning now" tiles and the "could use a look" count use the live result. Source: one server-sent-events stream shared by all viewers (`/api/desk/ticks/stream`); if it cannot stay up it asks every 10 seconds. Status text: "Live prices" / "Prices every 10 seconds" / "Connecting to live prices…".
- Motion: none added. Numbers change in place. No flash, no count-up (Tier C stays forbidden for money figures).
- Closed trades and symbols with no price keep the server's end-of-day numbers.

| Moment | What moves | Why | Reduced motion |
|---|---|---|---|
| A tick arrives | The price, day move and result text change in place | Freshness is the number itself, not an effect | Same |
| Stream drops | Status text changes to "Prices every 10 seconds" | Tells the person prices are slower, no banner | Same |
