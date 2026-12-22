import { request } from "@/lib/api";

/** The order block suggestion page (Suggestions > Order blocks). Read-only: nothing here places an order. */

export type Side = "LONG" | "SHORT";

export interface ObBlock {
  side: Side;
  top: number;
  bottom: number;
  candle: string;
  formed: string;
  impulse_atr: number;
  /** Sessions since the block formed. */
  age?: number;
  distance_atr: number | null;
  inside: boolean;
  sweep: boolean;
  gap: boolean;
}

export interface ObPlan {
  side: Side;
  entry: number;
  stop: number;
  risk: number;
  risk_pct: number | null;
  tp1: number;
  tp2: number;
  tp3: number;
  liquidity_target: { price: number; r: number } | null;
}

export interface ObOi {
  future: string;
  oi: number;
  price_change_pct: number | null;
  oi_change_pct: number | null;
  label: "long_buildup" | "short_buildup" | "short_covering" | "long_unwinding" | null;
}

export interface ObRow {
  symbol: string;
  as_of: string;
  live: boolean;
  last: number;
  open: number;
  high: number;
  low: number;
  prev_close: number;
  change_pct: number | null;
  from_open_pct: number | null;
  gap_pct: number | null;
  score: number;
  avg_range_pct: number | null;
  bias: Side | null;
  rsi: number | null;
  efficiency: number | null;
  rel_volume: number | null;
  atr_pct: number | null;
  trend: "up" | "down" | null;
  above_sma50: boolean | null;
  rs_vs_nifty_pct: number | null;
  from_52w_high_pct: number | null;
  oi: ObOi | null;
  flags: { ban?: boolean | null };
  support: number | null;
  resistance: number | null;
  block: ObBlock | null;
  support_block: ObBlock | null;
  resistance_block: ObBlock | null;
  plan: ObPlan | null;
  checks: Record<string, boolean | null>;
  conviction: number | null;
  rank: number;
  /** Bullish setups only: 0-100 calmest-first order (higher is listed first). */
  setup_order?: number;
  proximity: number | null;
  event: { kind: string; date: string; level?: number } | null;
}

export interface IndexTile {
  name?: string;
  available?: boolean;
  last?: number;
  change_pct?: number;
  above_200dma?: boolean | null;
  ret20_pct?: number | null;
}

export interface ObDesk {
  universe: string;
  asked: string;
  source: "kite" | "nse_eod";
  stocks: number;
  as_of: string | null;
  market: {
    nifty: IndexTile;
    banknifty: IndexTile;
    vix: IndexTile;
    index_up: boolean | null;
    vix_note: string | null;
    ban_list: string[] | null;
    counts: { bullish: number; bearish: number; choppy: number; with_block: number };
  };
  data: { live_prices: boolean; open_interest: boolean; ban_list: boolean; results_calendar: boolean };
  bullish: ObRow[];
  bearish: ObRow[];
  setups: ObRow[];
  rows: ObRow[];
  cannot_predict: string[];
  disclaimer: string;
}

export type ChartTime = string | number;

export interface ObChart {
  symbol: string;
  interval: "1d" | "5m";
  available: boolean;
  reason?: string;
  source?: string;
  note?: string;
  candles: { time: ChartTime; open: number; high: number; low: number; close: number; volume: number | null }[];
  blocks: {
    side: Side;
    top: number;
    bottom: number;
    from: ChartTime;
    formed: ChartTime;
    to: ChartTime;
    status: "waiting" | "untested" | "tested" | "broken";
    impulse_atr: number;
    sweep: boolean;
    gap: boolean;
  }[];
  liquidity: { side: "above" | "below"; price: number; from: ChartTime }[];
  gaps: { side: Side; top: number; bottom: number; from: ChartTime }[];
  sma: Record<string, { time: ChartTime; value: number }[]>;
  row: ObRow | null;
}

export interface ObOptions {
  available: boolean;
  reason?: string;
  symbol?: string;
  expiry?: string;
  spot?: number;
  pcr?: number | null;
  max_pain?: number | null;
  call_wall?: number | null;
  put_wall?: number | null;
}

type Ok<T> = { ok: boolean; data: T };

export const orderBlocks = {
  desk: (universe = "fno") => request<Ok<ObDesk>>(`/api/desk/orderblock/desk?universe=${encodeURIComponent(universe)}`),
  chart: (symbol: string, interval: "1d" | "5m" = "1d") =>
    request<Ok<ObChart>>(`/api/desk/orderblock/chart/${encodeURIComponent(symbol)}?interval=${interval}`),
  options: (symbol: string) => request<Ok<ObOptions>>(`/api/desk/orderblock/options/${encodeURIComponent(symbol)}`),
};

/** Plain-words labels shared by the page's tabs. */
export const CHECK_LABEL: Record<string, string> = {
  clean_move: "Clean one-way move today",
  trend_aligned: "Stock above/below its 200-day average, same way",
  index_aligned: "Nifty trend agrees",
  near_block: "Price within 0.5 ATR of the block",
  strong_break: "Strong break (2.5 ATR or more)",
  sweep_and_gap: "Sweep and price gap before the break",
  oi_confirms: "Futures open interest agrees",
  not_in_ban: "Not in the F&O ban",
};

export const OI_LABEL: Record<string, string> = {
  long_buildup: "Long build-up",
  short_buildup: "Short build-up",
  short_covering: "Short covering",
  long_unwinding: "Long unwinding",
};

export const EVENT_LABEL: Record<string, string> = {
  bullish_block: "Bullish block formed",
  bearish_block: "Bearish block formed",
  swept_low: "Swept a swing low and recovered",
  swept_high: "Swept a swing high and fell back",
};
