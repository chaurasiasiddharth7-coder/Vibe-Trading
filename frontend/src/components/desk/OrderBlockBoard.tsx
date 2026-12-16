import { useCallback, useEffect, useState } from "react";
import { StockLink } from "@/components/desk/StockSheet";
import { desk, rupees, type OrderBlockBoard as Board, type OrderBlockRow } from "@/lib/deskApi";
import { Empty, Note } from "@/components/shell/ui";
import { cn } from "@/lib/utils";

const REFRESH_MS = 60_000;
const CHECK_LABEL: Record<string, string> = {
  clean_move: "Clean one-way move today",
  trend_aligned: "Stock trend agrees",
  index_aligned: "Nifty trend agrees",
  near_block: "Price near the block",
  strong_break: "Strong break",
};

/** Liquidity board: today's cleanest one-way movers, each with the order block it would trade from. Paper only. */
export function OrderBlockBoard() {
  const [data, setData] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => {
    desk
      .orderBlockBoard()
      .then((r) => { setData(r.data); setError(""); })
      .catch((e) => setError(e instanceof Error ? e.message : "Couldn't load the board."));
  }, []);

  useEffect(() => { load(); }, [load]);
  // Live quotes refresh every minute; end-of-day data doesn't change, so there is nothing to poll.
  useEffect(() => {
    if (data?.source !== "kite") return;
    const id = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [data?.source, load]);

  if (error) return <Note tone="bad">{error}</Note>;
  if (!data) return <p className="text-sm text-muted-foreground">Loading…</p>;

  const row = (r: OrderBlockRow) => <BoardRow key={r.symbol} r={r} data={data} open={open === r.symbol} onToggle={() => setOpen((o) => (o === r.symbol ? null : r.symbol))} />;

  return (
    <div className="space-y-3">
      <Note tone="warn">
        {data.study.verdict} Backtest {data.study.on}, Nifty 200 stocks since 2013. These are paper-trading ideas only.
      </Note>
      <p className="text-xs text-muted-foreground">
        {data.source === "kite" ? "Live quotes, refreshed every minute" : "Last close from NSE data"} · {data.stocks} stocks · {data.choppy} choppy today
        {data.as_of ? ` · as of ${data.as_of}` : ""}
        {data.index_up == null ? "" : data.index_up ? " · Nifty above its 200-day average" : " · Nifty below its 200-day average"}
      </p>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <section className="space-y-2">
          <h2 className="font-semibold text-emerald-700 dark:text-emerald-400">Bullish, strongest first</h2>
          {data.bullish.length ? <ul className="space-y-2">{data.bullish.map(row)}</ul> : <Empty>No clean risers.</Empty>}
        </section>
        <section className="space-y-2">
          <h2 className="font-semibold text-rose-700 dark:text-rose-400">Bearish, strongest first</h2>
          {data.bearish.length ? <ul className="space-y-2">{data.bearish.map(row)}</ul> : <Empty>No clean fallers.</Empty>}
        </section>
      </div>
      <p className="text-[11px] text-muted-foreground">{data.disclaimer}</p>
    </div>
  );
}

function BoardRow({ r, data, open, onToggle }: { r: OrderBlockRow; data: Board; open: boolean; onToggle: () => void }) {
  const up = r.score > 0;
  const width = Math.min(100, Math.abs(r.score) * 25);
  return (
    <li className="rounded-md border border-border p-2.5 space-y-1.5">
      <div className="flex items-center gap-2">
        <StockLink symbol={r.symbol} className="font-semibold" />
        <span className={cn("font-mono text-sm", up ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400")}>
          {r.change_from_open_pct > 0 ? "+" : ""}{r.change_from_open_pct.toFixed(2)}% from open
        </span>
        <span className="ml-auto text-xs text-muted-foreground font-mono">score {r.score.toFixed(2)}</span>
      </div>
      <div className="h-1.5 rounded bg-muted" aria-hidden>
        <div className={cn("h-1.5 rounded", up ? "bg-emerald-600" : "bg-rose-600")} style={{ width: `${width}%` }} />
      </div>
      {r.block ? (
        <div className="text-xs space-y-1">
          <p>
            Order block {rupees(r.block.bottom, 2)} to {rupees(r.block.top, 2)} (candle {r.block.candle}), {r.block.distance_atr} ATR away
            {r.conviction != null && <> · <span className="font-medium">{r.conviction}/5 checks</span></>}
          </p>
          <button type="button" onClick={onToggle} className="underline text-muted-foreground" aria-expanded={open}>
            {open ? "Hide plans" : "Show plans"}
          </button>
          {open && (
            <div className="space-y-1.5 pt-1">
              {r.plans && Object.entries(r.plans).map(([pid, p]) => (
                <p key={pid} className="font-mono">
                  <span className="font-sans font-medium">{data.profiles[pid]?.name ?? pid}</span> · {r.side === "SHORT" ? "sell" : "buy"} {rupees(p.entry, 2)} ·{" "}
                  <span className="text-rose-600 dark:text-rose-400">stop {rupees(p.stop, 2)}</span> ·{" "}
                  <span className="text-emerald-600 dark:text-emerald-400">target {rupees(p.target, 2)}</span> · {p.rr}
                  {data.study.longs[pid] && <span className="font-sans text-muted-foreground"> · tested {data.study.longs[pid].cagr_pct}% a year</span>}
                </p>
              ))}
              {r.checks && (
                <ul className="flex flex-wrap gap-1.5">
                  {Object.entries(r.checks).map(([k, ok]) => (
                    <li key={k} className={cn("rounded border px-1.5 py-0.5", ok ? "border-emerald-700/40" : "border-border text-muted-foreground line-through")}>
                      {CHECK_LABEL[k] ?? k}
                    </li>
                  ))}
                </ul>
              )}
              {r.side === "SHORT" && <p className="text-muted-foreground">Shorts need futures and also failed the test. Paper trading takes longs only.</p>}
            </div>
          )}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">No order block waiting near the price.</p>
      )}
    </li>
  );
}
