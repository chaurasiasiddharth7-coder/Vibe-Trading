import { describe, expect, it } from "vitest";
import type { PaperTrade } from "@/lib/api";
import type { LiveTick } from "@/lib/deskApi";
import { distancePct, withLivePrices } from "../liveTrades";

const trade = (over: Partial<PaperTrade> = {}): PaperTrade => ({
  id: "1", symbol: "TCS.NS", side: "LONG", entry: 100, stop: 95, target: 110, qty: 10, risk_inr: 50,
  opened_at: "2026-01-01", opened_bar: null, status: "OPEN", current_price: 102, unrealized_inr: 20, ...over,
});
const tick = (ltp: number): Record<string, LiveTick> => ({ TCS: { symbol: "TCS", ltp, prev_close: 100, change_pct: 0, ts: 0 } });

describe("withLivePrices", () => {
  it("moves a long trade's result with the live price", () => {
    const [t] = withLivePrices([trade()], tick(105));
    expect(t.current_price).toBe(105);
    expect(t.unrealized_inr).toBe(50); // 20 + 10 * (105 - 102)
  });

  it("moves a short the other way", () => {
    const [t] = withLivePrices([trade({ side: "SHORT", unrealized_inr: -20 })], tick(105));
    expect(t.unrealized_inr).toBe(-50);
  });

  it("only re-prices the part still open after a partial exit", () => {
    const [t] = withLivePrices([trade({ qty_open: 5 } as Partial<PaperTrade>)], tick(104));
    expect(t.unrealized_inr).toBe(30); // 20 + 5 * 2
  });

  it("leaves closed trades and unpriced symbols alone", () => {
    const closed = trade({ status: "CLOSED", pnl_inr: 80 });
    const other = trade({ symbol: "INFY" });
    expect(withLivePrices([closed, other], tick(200))).toEqual([closed, other]);
  });
});

describe("distancePct", () => {
  it("is positive while a level is still ahead and negative once passed", () => {
    expect(distancePct("LONG", 100, 110, "target")).toBeCloseTo(10);
    expect(distancePct("LONG", 100, 95, "stop")).toBeCloseTo(5);
    expect(distancePct("LONG", 100, 90, "target")).toBeCloseTo(-10);
    expect(distancePct("SHORT", 100, 90, "target")).toBeCloseTo(10);
    expect(distancePct("SHORT", 100, 105, "stop")).toBeCloseTo(5);
  });
});
