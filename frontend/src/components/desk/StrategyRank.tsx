import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { StockLink } from "@/components/desk/StockSheet";
import { inr } from "@/components/desk/plain";
import { api, type StrategyRankIdea, type StrategyRankResult } from "@/lib/api";
import { cn } from "@/lib/utils";

const PERIODS = ["2016-21", "2022-24", "2025-26"] as const;

const STATUS_LABEL: Record<string, string> = {
  paper: "Practice trading",
  paper_switch: "Practice trading (switches itself off after a bad 6 months)",
  paper_watch: "Watch only: lost money in 2025-26",
};

function pfClass(v?: number) {
  if (v == null) return "text-muted-foreground";
  return v >= 1.1 ? "text-emerald-600 dark:text-emerald-400" : v >= 1 ? "" : "text-rose-600 dark:text-rose-400";
}

/** Research card + every stock in the list ranked by the picked strategy. */
export function StrategyRank({
  strategy,
  universe,
  sector,
  riskInr,
  search,
}: {
  strategy: string;
  universe: string;
  sector: string;
  riskInr: number;
  search: string;
}) {
  const [data, setData] = useState<StrategyRankResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    api
      .getStrategyRank(strategy, universe)
      .then((r) => alive && setData(r.data))
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : "Couldn't rank this list."))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [strategy, universe]);

  const q = search.trim().toLowerCase();
  const ideas: StrategyRankIdea[] = (data?.ideas ?? []).filter(
    (r) =>
      (!sector || r.industry === sector) &&
      (!q || r.symbol.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)),
  );
  const buys = ideas.filter((r) => r.score === 100);
  const near = ideas.filter((r) => r.score < 100);
  const res = data?.research;

  return (
    <section aria-labelledby="strategy-rank-h" className="space-y-4">
      {loading && (
        <p className="text-sm text-muted-foreground inline-flex items-center gap-2" aria-live="polite">
          <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden /> Ranking the list by this
          strategy… the first time for a big list takes up to a minute.
        </p>
      )}
      {error && <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>}
      {data && res && (
        <div className="rounded-lg border border-border p-4 space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="strategy-rank-h" className="text-base font-semibold">
              {data.name}
            </h2>
            <span
              className={cn(
                "text-xs rounded-full px-2 py-0.5 border",
                data.status === "paper_watch" ? "border-amber-500 text-amber-700 dark:text-amber-400" : "border-emerald-600 text-emerald-700 dark:text-emerald-400",
              )}
            >
              {STATUS_LABEL[data.status] ?? data.status}
            </span>
          </div>
          {res.how && <p className="text-sm">{res.how}</p>}
          {res.pf && Object.keys(res.pf).length > 0 ? (
            <div className="overflow-x-auto">
              <table className="text-xs min-w-[22rem]">
                <caption className="text-left text-muted-foreground pb-1">
                  Past test on NSE large caps, after charges (profit factor above 1 = made money)
                </caption>
                <thead className="text-muted-foreground">
                  <tr>
                    <th className="text-left font-normal pr-4 py-1">Period</th>
                    {PERIODS.map((p) => (
                      <th key={p} className="text-right font-normal pr-4 py-1">
                        {p}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td className="pr-4 py-1">Profit factor</td>
                    {PERIODS.map((p) => (
                      <td key={p} className={cn("text-right font-mono pr-4", pfClass(res.pf?.[p]))}>
                        {res.pf?.[p]?.toFixed(2) ?? "—"}
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <td className="pr-4 py-1">Trades</td>
                    {PERIODS.map((p) => (
                      <td key={p} className="text-right font-mono pr-4">
                        {res.trades?.[p] ?? "—"}
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            </div>
          ) : (
            res.extra && (
              <p className="text-xs text-muted-foreground">
                {Object.entries(res.extra)
                  .map(([k, v]) => `${k}: ${v}`)
                  .join(" · ")}
              </p>
            )
          )}
          {res.verdict && (
            <p className="text-sm">
              <span className="font-semibold">Verdict:</span> {res.verdict}
            </p>
          )}
          {res.weak_spot && (
            <p className="text-sm text-muted-foreground">
              <span className="font-semibold">Weak spot:</span> {res.weak_spot}
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            {data.scanned} stocks ranked · prices as of {data.as_of ?? "—"} · market{" "}
            {data.market.nifty_up ? "above" : "below"} its 200-day average, {Math.round(data.market.breadth * 100)}% of
            stocks above theirs.
          </p>
        </div>
      )}

      {data && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">
            Buy ideas today <span className="font-normal text-muted-foreground">({buys.length})</span>
          </h3>
          {buys.length === 0 && (
            <p className="text-sm text-muted-foreground">
              No stock in this list triggered the strategy at the last close. The ones setting up are below.
            </p>
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {buys.map((r) => {
              const shares = r.risk_per_share ? Math.floor(riskInr / r.risk_per_share) : 0;
              return (
                <div key={r.symbol} className="rounded-lg border border-emerald-600/60 p-3 space-y-1">
                  <div className="flex items-baseline justify-between gap-2">
                    <StockLink symbol={r.symbol} className="font-semibold" />
                    <span className="font-mono text-sm text-muted-foreground">{inr(r.close)}</span>
                  </div>
                  <p className="text-xs text-muted-foreground">{r.name}</p>
                  <p className="text-sm">{r.reason}</p>
                  <dl className="grid grid-cols-2 gap-x-3 text-xs font-mono">
                    <dt className="text-muted-foreground font-sans">
                      {r.entry_type === "limit" ? "Buy at (limit)" : "Buy at next open ≈"}
                    </dt>
                    <dd className="text-right">{inr(r.entry)}</dd>
                    <dt className="text-muted-foreground font-sans">Cut loss at</dt>
                    <dd className="text-right">{inr(r.stop)}</dd>
                    <dt className="text-muted-foreground font-sans">2R target</dt>
                    <dd className="text-right">{inr(r.target_2r)}</dd>
                    <dt className="text-muted-foreground font-sans">Shares for ₹{riskInr.toLocaleString("en-IN")} risk</dt>
                    <dd className="text-right">{shares}</dd>
                  </dl>
                </div>
              );
            })}
          </div>

          <h3 className="text-sm font-semibold pt-2">
            Setting up <span className="font-normal text-muted-foreground">({near.length})</span>
          </h3>
          {near.length === 0 && <p className="text-sm text-muted-foreground">Nothing close to a signal right now.</p>}
          <ol className="text-sm divide-y divide-border rounded-lg border border-border">
            {(showAll ? near : near.slice(0, 15)).map((r) => (
              <li key={r.symbol} className="flex items-center gap-3 px-3 py-2">
                <span className="font-mono text-xs w-8 text-right text-muted-foreground">{r.score}</span>
                <StockLink symbol={r.symbol} className="font-semibold w-28 shrink-0" />
                <span className="text-muted-foreground flex-1">{r.reason}</span>
                <span className="font-mono text-xs text-muted-foreground">{inr(r.close)}</span>
              </li>
            ))}
          </ol>
          {near.length > 15 && (
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              className="min-h-9 px-3 rounded-md border border-border text-xs hover:bg-muted"
            >
              {showAll ? "Show fewer" : `Show all ${near.length}`}
            </button>
          )}
          <p className="text-xs text-muted-foreground">
            Score 100 = the strategy's entry fired at the last close; lower scores = how close a stock is. Practice
            trading only. {data.method}
          </p>
        </div>
      )}
    </section>
  );
}
