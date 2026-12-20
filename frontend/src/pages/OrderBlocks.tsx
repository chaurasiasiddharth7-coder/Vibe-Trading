import { useCallback, useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Chip, Note, Page, PageHeader } from "@/components/shell/ui";
import { ChartView, LiquidityBoard, MarketStrip, Setups, XRay } from "@/components/orderblocks/parts";
import { orderBlocks, type ObDesk } from "@/lib/orderBlockApi";

const TABS = [
  { id: "board", label: "Liquidity Board" },
  { id: "setups", label: "Setups" },
  { id: "chart", label: "Order Block Charts" },
  { id: "xray", label: "Market X-Ray" },
] as const;
type Tab = (typeof TABS)[number]["id"];

const UNIVERSES = [
  { id: "fno", label: "F&O stocks" },
  { id: "nifty200", label: "Nifty 200" },
  { id: "nifty500", label: "Nifty 500" },
] as const;

const REFRESH_MS = 60_000;

/** Order block suggestions: where to look today, with a plan and a checklist for each stock. Nothing is traded. */
export function OrderBlocks() {
  const [params, setParams] = useSearchParams();
  const tab = (TABS.some((t) => t.id === params.get("tab")) ? params.get("tab") : "board") as Tab;
  const symbol = (params.get("symbol") ?? "").toUpperCase();
  const [universe, setUniverse] = useState("fno");
  const [data, setData] = useState<ObDesk | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const go = (next: { tab?: Tab; symbol?: string }) => {
    const p = new URLSearchParams(params);
    if (next.tab) p.set("tab", next.tab);
    if (next.symbol !== undefined) p.set("symbol", next.symbol);
    setParams(p, { replace: false });
  };
  const open = (s: string) => go({ tab: "chart", symbol: s });

  const load = useCallback(() => {
    setLoading(true);
    orderBlocks
      .desk(universe)
      .then((r) => {
        setData(r.data);
        setError("");
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Couldn't load the page."))
      .finally(() => setLoading(false));
  }, [universe]);

  useEffect(() => {
    load();
  }, [load]);
  // Live Kite prices move through the day; the end-of-day view doesn't, so there is nothing to poll then.
  useEffect(() => {
    if (data?.source !== "kite") return;
    const id = window.setInterval(load, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [data?.source, load]);

  return (
    <Page>
      <PageHeader
        title="Order blocks"
        sub="Where to look today: the cleanest one-way movers and the order blocks they sit near, each with a plan and a checklist. Suggestions only, not advice. Nothing here places an order."
        right={
          <div className="flex items-center gap-2">
            <Link to="/suggestions" className="text-sm text-muted-foreground underline">Back to ideas</Link>
            <select value={universe} onChange={(e) => setUniverse(e.target.value)} aria-label="Stock list" className="min-h-9 rounded-full border border-border bg-background px-3 text-sm">
              {UNIVERSES.map((u) => <option key={u.id} value={u.id}>{u.label}</option>)}
            </select>
          </div>
        }
      />
      {error && <Note tone="bad">{error}</Note>}
      {data && (
        <>
          <MarketStrip data={data} />
          <p className="text-xs text-muted-foreground">
            {data.source === "kite" ? "Live Kite prices, refreshed every minute" : "Last NSE close (log in to Kite on the server for live prices)"}
            {" · "}{data.stocks} stocks{data.asked === "fno" && data.universe !== "fno" ? " (Nifty 200: the F&O list needs Kite)" : ""}
            {data.as_of ? ` · as of ${data.as_of}` : ""}
            {loading ? " · refreshing…" : ""}
          </p>
          <details className="rounded-md border border-amber-700/50 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
            <summary className="cursor-pointer font-medium">What this ranking can and can't tell you</summary>
            <ul className="mt-2 list-disc pl-5 space-y-1">
              {data.cannot_predict.map((line) => <li key={line}>{line}</li>)}
            </ul>
          </details>
        </>
      )}
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Views">
        {TABS.map((t) => (
          <Chip key={t.id} active={tab === t.id} onClick={() => go({ tab: t.id })}>{t.label}</Chip>
        ))}
      </div>
      {tab === "chart" ? (
        <ChartView symbol={symbol || data?.setups[0]?.symbol || data?.bullish[0]?.symbol || ""} symbols={(data?.rows ?? []).map((r) => r.symbol)} onPick={(s) => go({ symbol: s })} />
      ) : !data ? (
        !error && <p className="text-sm text-muted-foreground">Loading… the first load reads every stock's daily bars and can take a little while.</p>
      ) : tab === "board" ? (
        <LiquidityBoard data={data} onOpen={open} />
      ) : tab === "setups" ? (
        <Setups data={data} onOpen={open} />
      ) : (
        <XRay data={data} onOpen={open} />
      )}
      {data && <p className="text-[11px] text-muted-foreground">{data.disclaimer}</p>}
    </Page>
  );
}
