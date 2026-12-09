import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ticks = vi.fn();
const ticket = vi.fn();
vi.mock("@/lib/deskApi", () => ({ desk: { ticks: (...a: unknown[]) => ticks(...a), tickTicket: () => ticket() } }));
vi.mock("@/lib/apiAuth", () => ({ getApiAuthKey: () => "" }));

import { useLiveTicks } from "../useLiveTicks";

type Handler = (e: MessageEvent) => void;
class FakeES {
  static all: FakeES[] = [];
  url: string;
  onerror: (() => void) | null = null;
  closed = false;
  private h = new Map<string, Handler[]>();
  constructor(url: string) {
    this.url = url;
    FakeES.all.push(this);
  }
  addEventListener(t: string, f: Handler) {
    this.h.set(t, [...(this.h.get(t) ?? []), f]);
  }
  close() {
    this.closed = true;
  }
  emit(t: string, data: unknown) {
    (this.h.get(t) ?? []).forEach((f) => f(new MessageEvent(t, { data: JSON.stringify(data) })));
  }
}

beforeEach(() => {
  FakeES.all = [];
  ticks.mockReset().mockResolvedValue({ ok: true, data: { ticks: {}, reason: null } });
  vi.stubGlobal("EventSource", FakeES);
});
afterEach(() => vi.unstubAllGlobals());

describe("useLiveTicks", () => {
  it("does nothing without symbols", () => {
    const { result } = renderHook(() => useLiveTicks([]));
    expect(result.current.status).toBe("off");
    expect(FakeES.all).toHaveLength(0);
  });

  it("goes live on hello and keeps the newest tick per symbol", async () => {
    const { result } = renderHook(() => useLiveTicks(["tcs.ns", "INFY"]));
    await waitFor(() => expect(FakeES.all).toHaveLength(1));
    expect(FakeES.all[0].url).toContain("symbols=INFY%2CTCS");
    act(() => FakeES.all[0].emit("hello", {}));
    expect(result.current.status).toBe("live");
    act(() => FakeES.all[0].emit("tick", { symbol: "TCS", ltp: 10, prev_close: 9, change_pct: 1, ts: 1 }));
    act(() => FakeES.all[0].emit("tick", { symbol: "TCS", ltp: 11, prev_close: 9, change_pct: 2, ts: 2 }));
    expect(result.current.ticks.TCS.ltp).toBe(11);
  });

  it("is off for an account that may not see live prices", async () => {
    ticks.mockResolvedValue({ ok: true, data: { ticks: {}, reason: "Live prices are for the owner's account." } });
    const { result } = renderHook(() => useLiveTicks(["TCS"]));
    // the plain request says no, so the stream is dropped and the status stays off
    await waitFor(() => expect(FakeES.all.every((e) => e.closed)).toBe(true));
    expect(result.current.status).toBe("off");
  });

  it("closes the stream on unmount", async () => {
    const { unmount } = renderHook(() => useLiveTicks(["TCS"]));
    await waitFor(() => expect(FakeES.all).toHaveLength(1));
    unmount();
    expect(FakeES.all[0].closed).toBe(true);
  });
});
