"""One upstream, many viewers: the desk's live-price hub.

Every open Stocks page used to fetch its own prices. The hub keeps one list of watched symbols (a count per
symbol, so two pages on the same stock cost one), asks the price source once per cycle for all of them, and
hands each change to every connected viewer. The source is :mod:`live_quotes` (Kite, owner only: exchange rules
do not allow showing Kite data to other people), but any ``fetch(symbols) -> {symbol: tick}`` can be plugged in.

Viewers get a small bounded queue. A slow viewer loses its oldest ticks, never blocks the others.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

FAST_S = 2.0  # market hours
SLOW_S = 20.0  # market closed: prices only change at the open
MAX_SYMBOLS = 60  # per viewer
QUEUE_SIZE = 200
STALE_S = 30.0

Fetch = Callable[[list[str]], dict[str, dict[str, Any]]]


def clean_symbol(raw: str) -> str:
    return raw.strip().upper().replace(".NS", "")


def parse_symbols(raw: str | Iterable[str]) -> list[str]:
    parts = raw.split(",") if isinstance(raw, str) else list(raw)
    seen: dict[str, None] = {}
    for p in parts:
        s = clean_symbol(str(p))
        if s and len(s) <= 24 and s.replace("&", "").replace("-", "").isalnum():
            seen.setdefault(s)
    return list(seen)[:MAX_SYMBOLS]


def kite_fetch(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Latest tick per symbol from the shared quote cache (one Kite call for all of them)."""
    from src.live.profit_guard.feeds import live_quotes as LQ

    if not LQ.active():
        return {}
    LQ.prime(symbols)
    out: dict[str, dict[str, Any]] = {}
    for s in symbols:
        q = LQ.quote(s)
        if not q or q.get("last_price") is None:
            continue
        prev = (q.get("ohlc") or {}).get("close")
        ltp = float(q["last_price"])
        out[s] = {"ltp": ltp, "prev_close": float(prev) if prev else None,
                  "change_pct": round((ltp - float(prev)) / float(prev) * 100, 2) if prev else None}
    return out


class Viewer:
    def __init__(self, hub: "TickHub", symbols: list[str], loop: asyncio.AbstractEventLoop) -> None:
        self.hub, self.symbols, self.loop = hub, symbols, loop
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.dropped = 0

    def _put(self, item: dict[str, Any]) -> None:  # runs on the viewer's loop
        if self.queue.full():
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(item)

    def push(self, item: dict[str, Any]) -> None:  # called from the hub thread
        try:
            self.loop.call_soon_threadsafe(self._put, item)
        except RuntimeError:  # the loop is closed: the viewer is gone
            self.hub.remove(self)

    def close(self) -> None:
        self.hub.remove(self)


class TickHub:
    def __init__(self, fetch: Fetch | None = None, *, market_open: Callable[[], bool] | None = None) -> None:
        self._fetch = fetch or kite_fetch
        self._market_open = market_open or _market_open
        self._lock = threading.Lock()
        self._viewers: list[Viewer] = []
        self._last: dict[str, dict[str, Any]] = {}
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self.cycles = 0
        self.last_cycle_ts: float | None = None
        self.last_error: str | None = None

    # -- viewers -------------------------------------------------------------------
    def add(self, symbols: list[str], loop: asyncio.AbstractEventLoop) -> Viewer:
        v = Viewer(self, symbols, loop)
        with self._lock:
            self._viewers.append(v)
            snap = [self._last[s] for s in symbols if s in self._last]
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="tick-hub", daemon=True)
                self._thread.start()
        for t in snap:
            v._put(t)  # noqa: SLF001 - caller is on the viewer's loop
        self._wake.set()  # fetch the new symbols now, not after the sleep
        return v

    def remove(self, viewer: Viewer) -> None:
        with self._lock:
            if viewer in self._viewers:
                self._viewers.remove(viewer)

    def watched(self) -> list[str]:
        with self._lock:
            return sorted({s for v in self._viewers for s in v.symbols})

    # -- reads ---------------------------------------------------------------------
    def snapshot(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        """Latest known ticks, fetching any symbol nobody is watching yet (used by the plain GET)."""
        with self._lock:
            have = {s: self._last[s] for s in symbols if s in self._last and not self._stale(self._last[s])}
        missing = [s for s in symbols if s not in have]
        if missing:
            try:
                for s, t in self._fetch(missing).items():
                    have[s] = self._stamp(s, t)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
        return have

    def health(self) -> dict[str, Any]:
        with self._lock:
            n = len(self._viewers)
        age = None if self.last_cycle_ts is None else round(time.time() - self.last_cycle_ts, 1)
        return {"viewers": n, "symbols": len(self.watched()), "cycles": self.cycles, "last_cycle_age_s": age,
                "running": bool(self._thread and self._thread.is_alive()), "error": self.last_error}

    # -- internals -----------------------------------------------------------------
    @staticmethod
    def _stale(t: dict[str, Any]) -> bool:
        return time.time() - t["ts"] > STALE_S

    @staticmethod
    def _stamp(symbol: str, t: dict[str, Any]) -> dict[str, Any]:
        return {"symbol": symbol, **t, "ts": time.time()}

    def _run(self) -> None:
        idle_cycles = 0
        while True:
            symbols = self.watched()
            if not symbols:
                idle_cycles += 1
                if idle_cycles > 3:  # nobody has watched for a while: let the thread end
                    with self._lock:
                        if not self._viewers:
                            self._thread = None
                            return
                self._wake.wait(timeout=FAST_S)
                self._wake.clear()
                continue
            idle_cycles = 0
            self.step(symbols)
            self._wake.wait(timeout=FAST_S if self._market_open() else SLOW_S)
            self._wake.clear()

    def step(self, symbols: list[str]) -> int:
        """One cycle: fetch everything watched, send what changed. Returns how many ticks went out."""
        try:
            fresh = self._fetch(symbols) or {}
            self.last_error = None
        except Exception as exc:  # noqa: BLE001 - a failed fetch must not kill the hub
            self.last_error = str(exc)
            logger.warning("tick hub fetch failed: %s", exc)
            fresh = {}
        self.cycles += 1
        self.last_cycle_ts = time.time()
        sent = 0
        with self._lock:
            viewers = list(self._viewers)
            for s, t in fresh.items():
                old = self._last.get(s)
                new = self._stamp(s, t)
                self._last[s] = new
                if old is not None and old.get("ltp") == new.get("ltp"):
                    continue
                for v in viewers:
                    if s in v.symbols:
                        v.push(new)
                        sent += 1
        return sent


def _market_open() -> bool:
    from src.live.profit_guard.feeds import live_quotes as LQ

    try:
        from datetime import datetime, time as dtime

        now = datetime.now(LQ.IST)
        return LQ.session_has_started(now) and now.time() <= dtime(15, 35)
    except Exception:  # noqa: BLE001
        return True


_HUB = TickHub()


def hub() -> TickHub:
    return _HUB
