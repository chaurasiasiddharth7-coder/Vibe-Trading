# Adding a strategy picker to the screener ("Your settings" panel)

## What the user sees
1. A new dropdown **Strategy** next to "Which stocks to check":
   - `All checks (current behaviour)` (default, unchanged)
   - then one option per strategy from `/api/rank/index.json`, labelled `name · status` (e.g. "Base breakout · paper")
2. When a strategy is picked, a **research card** appears above the results:
   - How it works (`research.how`)
   - Profit factor by period: 2016-21 / 2022-24 / 2025-26 (`research.pf`), trade counts (`research.trades`)
   - Verdict and weak spot (`research.verdict`, `research.weak_spot`)
   - Status badge: Paper / Paper (track-record switch: ON/OFF) / Watch only
3. The results list is **ranked by that strategy** (`ideas`, already sorted):
   - score 100 -> "Buy idea" chip, with entry (next open or limit price), stop, 2R target
   - 1-99 -> "Setting up" chip with the reason
   - stocks with no setup are hidden unless "No clear signal" is ticked
   - share count = `floor(maxLossRupees / risk_per_share)` using the existing "Most I'm willing to lose" box
   - "Which stocks to check" and "Industry" still filter the list
   - "Sort ideas by" gets a new option "Strategy score" (default when a strategy is picked)
4. The existing "How to exit trades" box shows the picked strategy's exit (read-only text from `research.how`), because each strategy was tested with its own exit.

## Data flow
Browser -> your app's server route `/api/strategy-rank?id=...` -> `http://<VPS>:8787/api/rank/<id>.json` with header `X-VT-Key`.
Keep `VT_KEY` in your app's server env (`VT_API_BASE`, `VT_KEY`), never in client code. Cache 10 minutes (data changes once a day).

## Server route (Next.js App Router example)
```ts
// app/api/strategy-rank/route.ts
export async function GET(req: Request) {
  const id = new URL(req.url).searchParams.get("id") ?? "index";
  if (!/^[A-Z0-9_]+$|^index$/.test(id)) return new Response("bad id", { status: 400 });
  const r = await fetch(`${process.env.VT_API_BASE}/api/rank/${id}.json`, {
    headers: { "X-VT-Key": process.env.VT_KEY! }, next: { revalidate: 600 },
  });
  return new Response(await r.text(), { status: r.status, headers: { "content-type": "application/json" } });
}
```

## Prompt for Cursor / Claude Code in the screener repo
> Add a "Strategy" dropdown to the "Your settings" panel, after "Which stocks to check". Options: "All checks (current behaviour)" (default, keeps today's logic) plus the strategies from GET /api/strategy-rank?id=index (`strategies[]`: id, name, status, pf, verdict). Create the server route in SCREENER_INTEGRATION.md. When a strategy is selected, fetch /api/strategy-rank?id=<id>, show a research card (how, profit factor for 2016-21 / 2022-24 / 2025-26, trades, verdict, weak spot, status badge, and switch on/off if present), and replace the result list with `ideas` (already ranked): score 100 = "Buy idea" with entry, entry type, stop, target_2r and shares = floor(maxLoss / risk_per_share); 1-99 = "Setting up" with reason. Keep the stock-list and industry filters applied on top. Add "Strategy score" to "Sort ideas by" and make it the default when a strategy is picked. Show the strategy's exit as read-only text in place of the "How to exit trades" select while a strategy is picked. No other behaviour changes.
