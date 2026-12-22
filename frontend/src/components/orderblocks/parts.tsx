import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { Chip, Empty, Note } from "@/components/shell/ui";
import { cn } from "@/lib/utils";
import { rupees } from "@/lib/deskApi";
import {
  CHECK_LABEL,
  EVENT_LABEL,
  OI_LABEL,
  orderBlocks,
  type ObChart as ChartData,
  type ObDesk,
  type ObOptions,
  type ObRow,
} from "@/lib/orderBlockApi";
import { ObChart } from "@/components/orderblocks/ObChart";

export const pct = (v: number | null | undefined, digits = 2) =>
  v == null ? "—" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)}%`;
const num = (v: number | null | undefined, digits = 2) => (v == null ? "—" : v.toFixed(digits));
const tone = (v: number | null | undefined) =>
  v == null || v === 0 ? "" : v > 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";

function checksCount(r: ObRow) {
  const known = Object.values(r.checks).filter((v) => v !== null);
  return { passed: known.filter(Boolean).length, known: known.length };
}

/** Market tiles: indices, volatility, breadth and what data is live. */
export function MarketStrip({ data }: { data: ObDesk }) {
  const m = data.market;
  const tile = (label: string, value: string, sub?: string, cls?: string) => (
    <div className="rounded-md bg-muted/50 p-3 min-w-0">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("font-mono text-lg tabular-nums", cls)}>{value}</p>
      {sub && <p className="text-[11px] text-muted-foreground truncate">{sub}</p>}
    </div>
  );
  const idx = (name: string, x: ObDesk["market"]["nifty"]) =>
    x?.available
      ? tile(name, (x.last ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 2 }), `${pct(x.change_pct)} today${x.above_200dma == null ? "" : x.above_200dma ? " · above 200-day avg" : " · below 200-day avg"}`, tone(x.change_pct))
      : tile(name, "—", "Couldn't read it");
  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        {idx("Nifty 50", m.nifty)}
        {idx("Bank Nifty", m.banknifty)}
        {idx("India VIX", m.vix)}
        {tile("Clean movers", `${m.counts.bullish} up · ${m.counts.bearish} down`, `${m.counts.choppy} choppy of ${data.stocks}`)}
        {tile("F&O ban today", m.ban_list == null ? "—" : String(m.ban_list.length), m.ban_list == null ? "Couldn't read NSE's list" : m.ban_list.slice(0, 6).join(", ") || "None")}
      </div>
      {m.vix_note && <Note tone="warn">{m.vix_note}</Note>}
    </div>
  );
}

/** Today's cleanest one-way movers, as order-block.com ranks them. */
export function LiquidityBoard({ data, onOpen }: { data: ObDesk; onOpen: (s: string) => void }) {
  const col = (title: string, rows: ObRow[], up: boolean) => (
    <section className="space-y-2">
      <h2 className={cn("font-semibold", up ? "text-emerald-700 dark:text-emerald-400" : "text-rose-700 dark:text-rose-400")}>{title}</h2>
      {rows.length ? (
        <ol className="space-y-1.5">
          {rows.map((r, i) => (
            <li key={r.symbol}>
              <button type="button" onClick={() => onOpen(r.symbol)} className="w-full text-left rounded-md border border-border p-2.5 hover:bg-muted/40 space-y-1">
                <div className="flex items-center gap-2 text-sm">
                  <span className="w-5 text-xs text-muted-foreground tabular-nums">{i + 1}</span>
                  <span className="font-semibold">{r.symbol}</span>
                  <span className="font-mono text-xs">{rupees(r.last, 2)}</span>
                  <span className={cn("font-mono text-xs", tone(r.from_open_pct))}>{pct(r.from_open_pct)} from open</span>
                  <span className="ml-auto font-mono text-xs">score {r.score.toFixed(2)}</span>
                </div>
                <div className="h-1.5 rounded bg-muted ml-7" aria-hidden>
                  <div className={cn("h-1.5 rounded", up ? "bg-emerald-600" : "bg-rose-600")} style={{ width: `${Math.min(100, Math.abs(r.score) * 25)}%` }} />
                </div>
                <p className="ml-7 text-[11px] text-muted-foreground">
                  {r.block && r.block.side === r.bias
                    ? `Block ${rupees(r.block.bottom, 2)}–${rupees(r.block.top, 2)}, ${r.block.distance_atr} ATR away`
                    : "No waiting block on this side"}
                  {r.oi?.label ? ` · ${OI_LABEL[r.oi.label]}` : ""}
                  {r.flags.ban ? " · in F&O ban" : ""}
                </p>
              </button>
            </li>
          ))}
        </ol>
      ) : (
        <Empty>{up ? "No clean risers right now." : "No clean fallers right now."}</Empty>
      )}
    </section>
  );
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Score = today's move from the open divided by the stock's average daily range (last 34 sessions), counted only when one side of the open is more than twice the other. 1.0 = an average day's range in one direction. Tap a stock for its chart.
      </p>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {col("Bullish board", data.bullish, true)}
        {col("Bearish board", data.bearish, false)}
      </div>
    </div>
  );
}

export function Checklist({ r }: { r: ObRow }) {
  return (
    <ul className="flex flex-wrap gap-1.5 text-[11px]">
      {Object.entries(r.checks).map(([k, ok]) => (
        <li
          key={k}
          className={cn(
            "rounded border px-1.5 py-0.5",
            ok === true && "border-emerald-700/50 text-emerald-700 dark:text-emerald-300",
            ok === false && "border-border text-muted-foreground line-through",
            ok === null && "border-dashed border-border text-muted-foreground",
          )}
          title={ok === null ? "No data for this check" : undefined}
        >
          {CHECK_LABEL[k] ?? k}
          {ok === null ? " (no data)" : ""}
        </li>
      ))}
    </ul>
  );
}

export function PlanLine({ r }: { r: ObRow }) {
  const p = r.plan;
  if (!p) return <p className="text-xs text-muted-foreground">No waiting order block with a usable stop.</p>;
  const buy = p.side === "LONG";
  return (
    <p className="text-xs font-mono leading-relaxed">
      <span className="font-sans font-medium">{buy ? "Buy zone" : "Sell zone"}</span> {rupees(p.entry, 2)} ·{" "}
      <span className="text-rose-600 dark:text-rose-400">stop {rupees(p.stop, 2)}</span> ({pct(p.risk_pct)}) ·{" "}
      <span className="text-emerald-600 dark:text-emerald-400">TP1 {rupees(p.tp1, 2)} · TP2 {rupees(p.tp2, 2)} · TP3 {rupees(p.tp3, 2)}</span>
      {p.liquidity_target && <span className="font-sans text-muted-foreground"> · next liquidity {rupees(p.liquidity_target.price, 2)} ({p.liquidity_target.r}R)</span>}
    </p>
  );
}

/** Ranked setups: clean movers sitting close to a waiting order block on the same side. */
export function Setups({ data, onOpen }: { data: ObDesk; onOpen: (s: string) => void }) {
  if (!data.setups.length) return <Empty>No stock is moving cleanly toward a waiting order block right now.</Empty>;
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Rank = score × (0.55 + 0.45 × closeness), where closeness is 1 at the block's edge and 0 at 3 ATR away. Bullish places go calmest first: lower volatility, normal volume, a smaller move today, nearer the 52-week high and an older block. In a 2013 to 2026 test the biggest up-moves did worse the next week. The checklist shows why, item by item. It isn't a probability.
      </p>
      <ol className="grid grid-cols-1 md:grid-cols-2 gap-3">
        {data.setups.map((r, i) => {
          const c = checksCount(r);
          return (
            <li key={r.symbol} className="rounded-md border border-border p-3 space-y-2">
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-foreground tabular-nums">#{i + 1}</span>
                <button type="button" className="font-semibold underline-offset-2 hover:underline" onClick={() => onOpen(r.symbol)}>{r.symbol}</button>
                <span className={cn("text-xs rounded border px-1.5 py-0.5", r.bias === "LONG" ? "text-emerald-700 dark:text-emerald-400 border-emerald-700/40" : "text-rose-700 dark:text-rose-400 border-rose-700/40")}>
                  {r.bias === "LONG" ? "Bullish" : "Bearish"}
                </span>
                <span className="ml-auto text-xs font-mono">{r.setup_order != null ? `calm ${r.setup_order.toFixed(0)}` : `rank ${r.rank.toFixed(2)}`} · {c.passed}/{c.known} checks</span>
              </div>
              <p className="text-xs text-muted-foreground">
                {rupees(r.last, 2)} ({pct(r.change_pct)}) · score {r.score.toFixed(2)} · block {rupees(r.block?.bottom, 2)}–{rupees(r.block?.top, 2)} from {r.block?.candle}, {r.block?.distance_atr} ATR away
              </p>
              <PlanLine r={r} />
              <Checklist r={r} />
            </li>
          );
        })}
      </ol>
    </div>
  );
}

type SortKey = "rank" | "score" | "change_pct" | "distance" | "rsi" | "rel_volume" | "rs_vs_nifty_pct" | "atr_pct" | "efficiency" | "symbol";

const SORTS: Record<SortKey, (r: ObRow) => number | string | null> = {
  rank: (r) => r.rank,
  score: (r) => r.score,
  change_pct: (r) => r.change_pct,
  distance: (r) => r.block?.distance_atr ?? null,
  rsi: (r) => r.rsi,
  rel_volume: (r) => r.rel_volume,
  rs_vs_nifty_pct: (r) => r.rs_vs_nifty_pct,
  atr_pct: (r) => r.atr_pct,
  efficiency: (r) => r.efficiency,
  symbol: (r) => r.symbol,
};

/** Every stock in one table, with filters. */
export function XRay({ data, onOpen }: { data: ObDesk; onOpen: (s: string) => void }) {
  const [q, setQ] = useState("");
  const [side, setSide] = useState<"all" | "LONG" | "SHORT">("all");
  const [near, setNear] = useState(false);
  const [oiOk, setOiOk] = useState(false);
  const [trendOk, setTrendOk] = useState(false);
  const [noBan, setNoBan] = useState(true);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "rank", desc: true });

  const rows = useMemo(() => {
    const f = data.rows.filter(
      (r) =>
        (!q || r.symbol.includes(q.toUpperCase())) &&
        (side === "all" || r.block?.side === side) &&
        (!near || r.checks.near_block === true) &&
        (!oiOk || r.checks.oi_confirms === true) &&
        (!trendOk || r.checks.trend_aligned === true) &&
        (!noBan || !r.flags.ban),
    );
    const get = SORTS[sort.key];
    return [...f].sort((a, b) => {
      const x = get(a);
      const y = get(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const d = typeof x === "string" ? x.localeCompare(String(y)) : x - (y as number);
      return sort.desc ? -d : d;
    });
  }, [data.rows, q, side, near, oiOk, trendOk, noBan, sort]);

  const th = (label: string, k?: SortKey, title?: string) => (
    <th className="px-2 py-1.5 text-left font-medium whitespace-nowrap" title={title}>
      {k ? (
        <button type="button" className="inline-flex items-center gap-0.5" onClick={() => setSort((s) => ({ key: k, desc: s.key === k ? !s.desc : k !== "symbol" && k !== "distance" }))}>
          {label}
          {sort.key === k && (sort.desc ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" />)}
        </button>
      ) : (
        label
      )}
    </th>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label="Filters">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a stock" aria-label="Find a stock" className="min-h-9 w-36 rounded-full border border-border bg-background px-3 text-sm" />
        {(["all", "LONG", "SHORT"] as const).map((s) => (
          <Chip key={s} active={side === s} onClick={() => setSide(s)}>{s === "all" ? "Both sides" : s === "LONG" ? "Bullish blocks" : "Bearish blocks"}</Chip>
        ))}
        <Chip active={near} onClick={() => setNear((v) => !v)}>Near a block</Chip>
        <Chip active={trendOk} onClick={() => setTrendOk((v) => !v)}>Trend agrees</Chip>
        <Chip active={oiOk} onClick={() => setOiOk((v) => !v)}>OI agrees</Chip>
        <Chip active={noBan} onClick={() => setNoBan((v) => !v)}>Hide F&O ban</Chip>
        <span className="text-xs text-muted-foreground">{rows.length} of {data.rows.length}</span>
      </div>
      {!data.data.open_interest && <p className="text-xs text-muted-foreground">Open interest needs your Kite login on the server, so the OI columns and filter are empty for now.</p>}
      <div className="overflow-x-auto rounded-md border border-border">
        <table className="w-full text-xs tabular-nums">
          <thead className="bg-muted/50 text-muted-foreground">
            <tr>
              {th("Stock", "symbol")}
              {th("Price")}
              {th("Chg", "change_pct", "Change from yesterday's close")}
              {th("Score", "score", "Movers score: today's clean move in average-day units")}
              {th("Rank", "rank", "Score × closeness to the block")}
              {th("Checks")}
              {th("Order block")}
              {th("Away", "distance", "Distance to the block edge, in ATR")}
              {th("Entry · Stop")}
              {th("TP1 · TP2 · TP3")}
              {th("Liquidity", undefined, "Nearest untouched swing level in the trade's direction")}
              {th("Support · Resist.")}
              {th("OI")}
              {th("vs Nifty", "rs_vs_nifty_pct", "20-day return minus the Nifty's")}
              {th("RSI", "rsi")}
              {th("Rel vol", "rel_volume", "Volume vs its 20-day average")}
              {th("ATR %", "atr_pct")}
              {th("Eff.", "efficiency", "Efficiency ratio over 10 days: 1 is a straight line, 0 is noise")}
              {th("Gap")}
              {th("From 52w high")}
              {th("Latest")}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const c = checksCount(r);
              const p = r.plan;
              return (
                <tr key={r.symbol} className="border-t border-border hover:bg-muted/30">
                  <td className="px-2 py-1.5 whitespace-nowrap">
                    <button type="button" className="font-semibold hover:underline" onClick={() => onOpen(r.symbol)}>{r.symbol}</button>
                    {r.flags.ban && <span className="ml-1 text-[10px] text-amber-700 dark:text-amber-300">ban</span>}
                  </td>
                  <td className="px-2 py-1.5 font-mono">{num(r.last)}</td>
                  <td className={cn("px-2 py-1.5 font-mono", tone(r.change_pct))}>{pct(r.change_pct)}</td>
                  <td className={cn("px-2 py-1.5 font-mono", tone(r.score))}>{r.score.toFixed(2)}</td>
                  <td className="px-2 py-1.5 font-mono">{r.rank ? r.rank.toFixed(2) : "—"}</td>
                  <td className="px-2 py-1.5 font-mono">{c.known ? `${c.passed}/${c.known}` : "—"}</td>
                  <td className={cn("px-2 py-1.5 font-mono whitespace-nowrap", r.block?.side === "LONG" ? "text-emerald-700 dark:text-emerald-400" : r.block ? "text-rose-700 dark:text-rose-400" : "")}>
                    {r.block ? `${r.block.side === "LONG" ? "Bull" : "Bear"} ${num(r.block.bottom)}–${num(r.block.top)}${r.block.sweep && r.block.gap ? " +" : ""}` : "—"}
                  </td>
                  <td className="px-2 py-1.5 font-mono">{r.block?.inside ? "inside" : num(r.block?.distance_atr ?? null)}</td>
                  <td className="px-2 py-1.5 font-mono whitespace-nowrap">{p ? `${num(p.entry)} · ${num(p.stop)}` : "—"}</td>
                  <td className="px-2 py-1.5 font-mono whitespace-nowrap">{p ? `${num(p.tp1)} · ${num(p.tp2)} · ${num(p.tp3)}` : "—"}</td>
                  <td className="px-2 py-1.5 font-mono whitespace-nowrap">{p?.liquidity_target ? `${num(p.liquidity_target.price)} (${p.liquidity_target.r}R)` : "—"}</td>
                  <td className="px-2 py-1.5 font-mono whitespace-nowrap">{num(r.support)} · {num(r.resistance)}</td>
                  <td className="px-2 py-1.5 whitespace-nowrap">{r.oi?.label ? OI_LABEL[r.oi.label] : r.oi ? `OI ${r.oi.oi.toLocaleString("en-IN")}` : "—"}</td>
                  <td className={cn("px-2 py-1.5 font-mono", tone(r.rs_vs_nifty_pct))}>{pct(r.rs_vs_nifty_pct, 1)}</td>
                  <td className="px-2 py-1.5 font-mono">{num(r.rsi, 0)}</td>
                  <td className="px-2 py-1.5 font-mono">{r.rel_volume == null ? "—" : `${r.rel_volume.toFixed(1)}×`}</td>
                  <td className="px-2 py-1.5 font-mono">{num(r.atr_pct, 1)}</td>
                  <td className="px-2 py-1.5 font-mono">{num(r.efficiency)}</td>
                  <td className={cn("px-2 py-1.5 font-mono", tone(r.gap_pct))}>{pct(r.gap_pct, 1)}</td>
                  <td className="px-2 py-1.5 font-mono">{pct(r.from_52w_high_pct, 1)}</td>
                  <td className="px-2 py-1.5 whitespace-nowrap text-muted-foreground">{r.event ? `${EVENT_LABEL[r.event.kind] ?? r.event.kind}, ${r.event.date}` : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-[11px] text-muted-foreground">A “+” after a block means the move into it swept a 20-day low (or high) and left a price gap: the one variant that edged out random levels in our test, likely by luck.</p>
    </div>
  );
}

/** One stock: chart with zones, the plan, the checklist, indicators and option walls. */
export function ChartView({ symbol, symbols, onPick }: { symbol: string; symbols: string[]; onPick: (s: string) => void }) {
  const [interval, setIntervalKind] = useState<"1d" | "5m">("1d");
  const [data, setData] = useState<ChartData | null>(null);
  const [error, setError] = useState("");
  const [typed, setTyped] = useState(symbol);
  const [opt, setOpt] = useState<ObOptions | null>(null);
  const [optLoading, setOptLoading] = useState(false);

  useEffect(() => setTyped(symbol), [symbol]);
  useEffect(() => {
    if (!symbol) return;
    let alive = true;
    setData(null);
    setError("");
    setOpt(null);
    orderBlocks
      .chart(symbol, interval)
      .then((r) => alive && setData(r.data))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "Couldn't load the chart."));
    return () => {
      alive = false;
    };
  }, [symbol, interval]);

  const loadOptions = () => {
    setOptLoading(true);
    orderBlocks
      .options(symbol)
      .then((r) => setOpt(r.data))
      .catch((e) => setOpt({ available: false, reason: e instanceof Error ? e.message : "Couldn't load options." }))
      .finally(() => setOptLoading(false));
  };

  const r = data?.row ?? null;
  return (
    <div className="space-y-3">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (typed.trim()) onPick(typed.trim().toUpperCase());
        }}
      >
        <input list="ob-symbols" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Stock, e.g. RELIANCE" aria-label="Stock" className="min-h-9 w-44 rounded-full border border-border bg-background px-3 text-sm uppercase" />
        <datalist id="ob-symbols">{symbols.map((s) => <option key={s} value={s} />)}</datalist>
        <button type="submit" className="min-h-9 px-3 rounded-full border border-border text-sm">Show</button>
        <Chip active={interval === "1d"} onClick={() => setIntervalKind("1d")}>Daily</Chip>
        <Chip active={interval === "5m"} onClick={() => setIntervalKind("5m")}>5-minute</Chip>
      </form>
      {!symbol ? (
        <Empty>Pick a stock, or tap one on the board.</Empty>
      ) : error ? (
        <Note tone="bad">{error}</Note>
      ) : !data ? (
        <p className="text-sm text-muted-foreground">Loading {symbol}…</p>
      ) : !data.available ? (
        <Note tone="bad">{data.reason ?? "No data for this stock."}</Note>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-[1fr_300px] gap-4">
          <div className="min-w-0 space-y-1">
            <h2 className="font-semibold">{symbol} <span className="text-xs font-normal text-muted-foreground">{interval === "1d" ? "daily" : "5-minute"} · {data.source === "kite" ? "live from Kite" : data.source === "yahoo" ? "Yahoo, delayed" : "NSE close"}</span></h2>
            <ObChart data={data} />
            {data.note && <p className="text-[11px] text-muted-foreground">{data.note}</p>}
          </div>
          <aside className="space-y-3 text-sm">
            {r ? (
              <>
                <div className="space-y-1">
                  <p className="font-mono text-lg">{rupees(r.last, 2)} <span className={cn("text-sm", tone(r.change_pct))}>{pct(r.change_pct)}</span></p>
                  <p className="text-xs text-muted-foreground">Movers score {r.score.toFixed(2)}{r.rank ? ` · rank ${r.rank.toFixed(2)}` : ""} · as of {r.as_of}</p>
                </div>
                <PlanLine r={r} />
                {r.block && <Checklist r={r} />}
                <dl className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
                  <dt className="text-muted-foreground">Support block</dt><dd className="font-mono">{r.support_block ? `${num(r.support_block.bottom)}–${num(r.support_block.top)}` : "—"}</dd>
                  <dt className="text-muted-foreground">Resistance block</dt><dd className="font-mono">{r.resistance_block ? `${num(r.resistance_block.bottom)}–${num(r.resistance_block.top)}` : "—"}</dd>
                  <dt className="text-muted-foreground">Swing support</dt><dd className="font-mono">{num(r.support)}</dd>
                  <dt className="text-muted-foreground">Swing resistance</dt><dd className="font-mono">{num(r.resistance)}</dd>
                  <dt className="text-muted-foreground">RSI (14)</dt><dd className="font-mono">{num(r.rsi, 0)}</dd>
                  <dt className="text-muted-foreground">Relative volume</dt><dd className="font-mono">{r.rel_volume == null ? "—" : `${r.rel_volume.toFixed(1)}×`}</dd>
                  <dt className="text-muted-foreground">ATR</dt><dd className="font-mono">{num(r.atr_pct, 1)}%</dd>
                  <dt className="text-muted-foreground">Efficiency (10d)</dt><dd className="font-mono">{num(r.efficiency)}</dd>
                  <dt className="text-muted-foreground">vs Nifty (20d)</dt><dd className={cn("font-mono", tone(r.rs_vs_nifty_pct))}>{pct(r.rs_vs_nifty_pct, 1)}</dd>
                  <dt className="text-muted-foreground">Trend</dt><dd>{r.trend == null ? "—" : r.trend === "up" ? "Above 200-day avg" : "Below 200-day avg"}</dd>
                  <dt className="text-muted-foreground">Futures OI</dt><dd>{r.oi?.label ? OI_LABEL[r.oi.label] : r.oi ? "No change yet" : "Needs Kite"}</dd>
                </dl>
              </>
            ) : interval === "5m" ? (
              <p className="text-xs text-muted-foreground">The plan and checklist use daily bars. Switch to Daily to see them.</p>
            ) : null}
            <div className="rounded-md border border-border p-2.5 space-y-1.5 text-xs">
              <p className="font-medium">Option walls</p>
              {opt == null ? (
                <button type="button" onClick={loadOptions} disabled={optLoading} className="underline text-muted-foreground">{optLoading ? "Loading…" : "Load option walls and PCR"}</button>
              ) : !opt.available ? (
                <p className="text-muted-foreground">{opt.reason}</p>
              ) : (
                <dl className="grid grid-cols-2 gap-x-3 gap-y-1">
                  <dt className="text-muted-foreground">Call wall (resistance)</dt><dd className="font-mono">{num(opt.call_wall ?? null, 0)}</dd>
                  <dt className="text-muted-foreground">Put wall (support)</dt><dd className="font-mono">{num(opt.put_wall ?? null, 0)}</dd>
                  <dt className="text-muted-foreground">PCR</dt><dd className="font-mono">{num(opt.pcr ?? null)}</dd>
                  <dt className="text-muted-foreground">Max pain</dt><dd className="font-mono">{num(opt.max_pain ?? null, 0)}</dd>
                  <dt className="text-muted-foreground">Expiry</dt><dd className="font-mono">{opt.expiry}</dd>
                </dl>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
