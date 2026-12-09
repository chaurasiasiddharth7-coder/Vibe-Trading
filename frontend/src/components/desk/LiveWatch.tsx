import type { PaperTrade } from "@/lib/api";
import type { LiveTick } from "@/lib/deskApi";
import type { TickStatus } from "@/hooks/useLiveTicks";
import { cleanSymbol } from "@/hooks/useLiveTicks";
import { cn } from "@/lib/utils";
import { inr } from "@/components/desk/plain";
import { distancePct } from "@/components/desk/liveTrades";

const STATUS_TEXT: Record<TickStatus, string> = {
  off: "",
  connecting: "Connecting to live prices…",
  live: "Live prices",
  polling: "Prices every 10 seconds",
};

const pct = (v: number | null | undefined, signed = true) =>
  v === null || v === undefined ? "—" : `${signed && v >= 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}%`;

/**
 * One line per open trade with its live price, today's move and how far it is from take-profit and cut-loss.
 * Numbers change in place, with no animation: a flashing money figure is on the design's "never" list.
 */
export function LiveWatch({ trades, ticks, status }: { trades: PaperTrade[]; ticks: Record<string, LiveTick>; status: TickStatus }) {
  const open = trades.filter((t) => t.status === "OPEN");
  if (status === "off" || open.length === 0) return null;
  const priced = open.filter((t) => ticks[cleanSymbol(t.symbol)]);
  return (
    <section aria-label="Open trades, live prices" className="rounded-md border border-border">
      <div className="flex items-center justify-between gap-3 px-3 py-2 text-xs text-muted-foreground">
        <h2 className="font-semibold text-foreground text-sm">Open trades right now</h2>
        <span role="status">{STATUS_TEXT[status]}</span>
      </div>
      {priced.length === 0 ? (
        <p className="px-3 pb-3 text-sm text-muted-foreground">Waiting for the first prices…</p>
      ) : (
        <ul className="divide-y divide-border">
          {priced.map((t) => {
            const tick = ticks[cleanSymbol(t.symbol)];
            const result = t.unrealized_inr ?? 0;
            return (
              <li key={t.id} className="grid grid-cols-[minmax(5rem,1fr)_auto_auto] sm:grid-cols-[minmax(6rem,1fr)_auto_auto_auto_auto] items-center gap-x-4 gap-y-0.5 px-3 py-2 text-sm">
                <span className="font-semibold">
                  {t.symbol} <span className="text-xs font-normal text-muted-foreground">{t.side === "LONG" ? "Buy" : "Short"}</span>
                </span>
                <span className="font-mono text-right">{inr(tick.ltp, 2)}</span>
                <span className="font-mono text-right text-xs text-muted-foreground" title="Today's move">
                  {pct(tick.change_pct)}
                </span>
                <span className="hidden sm:block font-mono text-right text-xs text-muted-foreground" title="Distance to take-profit and cut-loss">
                  Target {pct(distancePct(t.side, tick.ltp, t.target, "target"), false)} · Cut-loss {pct(distancePct(t.side, tick.ltp, t.stop_now ?? t.stop, "stop"), false)}
                </span>
                <span
                  className={cn("font-mono text-right", result >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400")}
                >
                  {result >= 0 ? "+" : "−"}
                  {inr(Math.abs(result), 0)}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
