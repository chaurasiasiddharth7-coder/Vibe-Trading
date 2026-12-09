import { useEffect, useMemo, useState } from "react";
import { getApiAuthKey } from "@/lib/apiAuth";
import { desk, type LiveTick } from "@/lib/deskApi";

/** off: not available to this account; connecting; live: streaming; polling: the stream is blocked, asking every 10 s. */
export type TickStatus = "off" | "connecting" | "live" | "polling";

const POLL_MS = 10_000;
const MAX_STREAM_FAILS = 3;
const MAX_SYMBOLS = 60;

/** The server's name for a symbol: upper case, no ".NS". */
export const cleanSymbol = (s: string) => s.trim().toUpperCase().replace(/\.NS$/, "");

/**
 * Live prices for a few symbols. One server-sent-events stream (the server shares one price fetch between all
 * viewers); if the stream cannot stay up (a proxy that buffers it) it falls back to asking every 10 seconds.
 * Closes while the tab is hidden. Owner only: other accounts get status "off" and no prices.
 */
export function useLiveTicks(symbols: string[]): { ticks: Record<string, LiveTick>; status: TickStatus } {
  const key = useMemo(() => [...new Set(symbols.map(cleanSymbol).filter(Boolean))].sort().slice(0, MAX_SYMBOLS).join(","), [symbols]);
  const [ticks, setTicks] = useState<Record<string, LiveTick>>({});
  const [status, setStatus] = useState<TickStatus>("off");

  useEffect(() => {
    if (!key) {
      setStatus("off");
      return;
    }
    let closed = false;
    let source: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let poll: ReturnType<typeof setInterval> | undefined;
    let fails = 0;
    const list = key.split(",");

    const merge = (batch: Record<string, LiveTick>) => setTicks((prev) => ({ ...prev, ...batch }));

    const pollOnce = async () => {
      try {
        const r = await desk.ticks(list);
        if (closed) return;
        merge(r.data.ticks);
        if (r.data.reason && Object.keys(r.data.ticks).length === 0 && /owner/i.test(r.data.reason)) {
          stop();
          setStatus("off");
        }
      } catch {
        // keep the last prices; the next poll tries again
      }
    };

    const startPolling = () => {
      if (poll || closed) return;
      setStatus("polling");
      void pollOnce();
      poll = setInterval(() => void pollOnce(), POLL_MS);
    };

    const stop = () => {
      closed = true;
      source?.close();
      source = null;
      clearTimeout(retry);
      if (poll) clearInterval(poll);
      poll = undefined;
    };

    const connect = async () => {
      if (closed || document.hidden) return;
      setStatus("connecting");
      try {
        const ticket = getApiAuthKey() ? (await desk.tickTicket()).ticket : "";
        if (closed) return;
        const url = `/api/desk/ticks/stream?symbols=${encodeURIComponent(key)}${ticket ? `&ticket=${encodeURIComponent(ticket)}` : ""}`;
        const es = new EventSource(url);
        source = es;
        es.addEventListener("hello", () => {
          fails = 0;
          setStatus("live");
        });
        es.addEventListener("tick", (e) => {
          const t = JSON.parse((e as MessageEvent).data) as LiveTick;
          merge({ [t.symbol]: t });
        });
        es.onerror = () => {
          es.close();
          source = null;
          fails += 1;
          if (fails >= MAX_STREAM_FAILS) startPolling();
          else retry = setTimeout(() => void connect(), 1000 * 2 ** fails);
        };
      } catch {
        fails += 1;
        if (fails >= MAX_STREAM_FAILS) startPolling();
        else retry = setTimeout(() => void connect(), 1000 * 2 ** fails);
      }
    };

    // Prices on screen at once from one plain request, while the stream connects.
    void pollOnce();
    void connect();

    const onVisibility = () => {
      if (closed) return;
      if (document.hidden) {
        source?.close();
        source = null;
        clearTimeout(retry);
        if (poll) clearInterval(poll);
        poll = undefined;
      } else if (!source && !poll) {
        fails = 0;
        void connect();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);

    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      stop();
    };
  }, [key]);

  return { ticks, status };
}
