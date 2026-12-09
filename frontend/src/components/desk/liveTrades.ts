import type { PaperTrade } from "@/lib/api";
import type { LiveTick } from "@/lib/deskApi";
import { cleanSymbol } from "@/hooks/useLiveTicks";

/**
 * Open trades re-priced with the live price. The server's number already includes what earlier partial exits
 * banked, so only the part still open moves: live = server result + open qty × (live price − server price) × side.
 * Closed trades, and trades the server has no price for, are returned untouched.
 */
export function withLivePrices(trades: PaperTrade[], ticks: Record<string, LiveTick>): PaperTrade[] {
  return trades.map((t) => {
    const tick = ticks[cleanSymbol(t.symbol)];
    if (t.status !== "OPEN" || !tick || t.current_price === undefined || t.unrealized_inr === undefined) return t;
    const sign = t.side === "LONG" ? 1 : -1;
    const qtyOpen = (t as PaperTrade & { qty_open?: number }).qty_open ?? t.qty;
    return {
      ...t,
      current_price: tick.ltp,
      unrealized_inr: Math.round((t.unrealized_inr + qtyOpen * sign * (tick.ltp - t.current_price)) * 100) / 100,
    };
  });
}

/** How far the live price is from a level, as a percent of the price: positive means the level is still ahead. */
export function distancePct(side: PaperTrade["side"], price: number, level: number, kind: "target" | "stop"): number {
  const up = side === "LONG" ? kind === "target" : kind === "stop";
  return ((up ? level - price : price - level) / price) * 100;
}
