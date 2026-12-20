import { useEffect, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { useDarkMode } from "@/hooks/useDarkMode";
import type { ChartTime, ObChart as ChartData } from "@/lib/orderBlockApi";

const UP = "#26a69a";
const DOWN = "#ef5350";
const BULL = "#22c55e";
const BEAR = "#f43f5e";
const GAP = "#a78bfa";
const LIQ = "#38bdf8";

const t = (v: ChartTime) => v as Time;
const key = (v: ChartTime) => String(v);

/** Candles with order block zones, untouched swing levels (liquidity), open price gaps and the plan's lines. */
export function ObChart({ data, showPlan = true, height = 460 }: { data: ChartData; showPlan?: boolean; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const { dark } = useDarkMode();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const el = box.current;
    if (!el || data.candles.length === 0) return;
    const text = dark ? "#a1a1aa" : "#52525b";
    const grid = dark ? "#1f1f23" : "#f1f1f3";
    let chart: IChartApi;
    try {
      chart = createChart(el, {
        autoSize: true,
        layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: text, fontSize: 11 },
        grid: { vertLines: { color: grid }, horzLines: { color: grid } },
        crosshair: { mode: CrosshairMode.Normal },
        rightPriceScale: { borderColor: dark ? "#27272a" : "#e4e4e7" },
        timeScale: { borderColor: dark ? "#27272a" : "#e4e4e7", rightOffset: 8, barSpacing: 7, timeVisible: data.interval === "5m" },
      });
    } catch {
      setFailed(true);
      return;
    }
    setFailed(false);

    const candles = chart.addSeries(CandlestickSeries, { upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false });
    candles.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.2 } });
    candles.setData(data.candles.map((c) => ({ time: t(c.time), open: c.open, high: c.high, low: c.low, close: c.close })));

    if (data.candles.some((c) => c.volume)) {
      const vol = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "", lastValueVisible: false, priceLineVisible: false });
      vol.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
      vol.setData(data.candles.map((c) => ({ time: t(c.time), value: c.volume ?? 0, color: c.close >= c.open ? "rgba(38,166,154,0.4)" : "rgba(239,83,80,0.4)" })));
    }

    for (const [n, pts] of Object.entries(data.sma)) {
      const s = chart.addSeries(LineSeries, { color: n === "200" ? "#f59e0b" : "#a1a1aa", lineWidth: 1, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
      s.setData(pts.map((x) => ({ time: t(x.time), value: x.value })));
    }

    // Zones are drawn as their top and bottom edges over the days they were live.
    const times = data.candles.map((c) => key(c.time));
    const lastTime = data.candles[data.candles.length - 1].time;
    const seg = (from: ChartTime, to: ChartTime, price: number, color: string, style: LineStyle, width: 1 | 2 = 1) => {
      const a = times.indexOf(key(from));
      let b = times.indexOf(key(to));
      if (a < 0) return;
      if (b <= a) b = Math.min(times.length - 1, a + 1);
      if (b <= a) return;
      const l = chart.addSeries(LineSeries, { color, lineWidth: width, lineStyle: style, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
      l.setData([{ time: t(data.candles[a].time), value: price }, { time: t(data.candles[b].time), value: price }]);
    };
    const markers: SeriesMarker<Time>[] = [];
    for (const b of data.blocks) {
      const base = b.side === "LONG" ? BULL : BEAR;
      const live = b.status === "waiting" || b.status === "untested";
      const color = b.status === "broken" ? "rgba(161,161,170,0.55)" : base;
      const style = live ? LineStyle.Solid : b.status === "tested" ? LineStyle.Dashed : LineStyle.Dotted;
      const end = live ? lastTime : b.to;
      seg(b.from, end, b.top, color, style, live ? 2 : 1);
      seg(b.from, end, b.bottom, color, style, live ? 2 : 1);
      markers.push({ time: t(b.formed), position: b.side === "LONG" ? "belowBar" : "aboveBar", shape: b.side === "LONG" ? "arrowUp" : "arrowDown", color: base, size: 0.6, text: b.sweep && b.gap ? "OB+" : "OB" });
    }
    for (const g of data.gaps) {
      seg(g.from, lastTime, g.top, GAP, LineStyle.SparseDotted);
      seg(g.from, lastTime, g.bottom, GAP, LineStyle.SparseDotted);
    }
    for (const lv of data.liquidity) seg(lv.from, lastTime, lv.price, LIQ, LineStyle.Dashed);

    const p = data.row?.plan;
    if (showPlan && p) {
      const line = (price: number, title: string, color: string, style = LineStyle.Solid) =>
        candles.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title });
      line(p.entry, "Entry", "#e4e4e7", LineStyle.Dashed);
      line(p.stop, "Stop", DOWN);
      line(p.tp1, "TP1", BULL, LineStyle.Dotted);
      line(p.tp2, "TP2", BULL, LineStyle.Dotted);
      line(p.tp3, "TP3", BULL, LineStyle.Dotted);
    }
    markers.sort((a, b) => String(a.time).localeCompare(String(b.time), undefined, { numeric: true }));
    if (markers.length) createSeriesMarkers(candles, markers);

    const n = data.candles.length;
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - (data.interval === "5m" ? 150 : 120)), to: n + 8 });
    return () => chart.remove();
  }, [data, dark, showPlan]);

  if (failed) return <p className="text-sm text-muted-foreground">This browser couldn't draw the chart.</p>;
  return (
    <div className="space-y-2">
      <div ref={box} style={{ height }} className="w-full" />
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
        <li><span style={{ color: BULL }}>━</span> Bullish block</li>
        <li><span style={{ color: BEAR }}>━</span> Bearish block</li>
        <li>Solid: not yet revisited · dashed: price came back · dotted grey: broken</li>
        <li><span style={{ color: LIQ }}>╍</span> Liquidity (untouched swing high or low)</li>
        <li><span style={{ color: GAP }}>┄</span> Open price gap</li>
        <li>OB+ = sweep and gap before the break</li>
      </ul>
    </div>
  );
}
