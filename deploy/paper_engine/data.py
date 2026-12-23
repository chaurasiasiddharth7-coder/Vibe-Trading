"""Daily bars. Source order: Zerodha Kite (if KITE_API_KEY and an access token exist) -> Yahoo Finance.
Kite is used for DATA ONLY: this module never imports order functions."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
CACHE = Path(os.environ.get("VT_DATA", HERE / "data")); CACHE.mkdir(parents=True, exist_ok=True)
UNIVERSE = [s.strip() for s in (HERE / "universe.txt").read_text().split() if s.strip()]
ETFS = ["NIFTYBEES", "JUNIORBEES", "GOLDBEES", "LIQUIDBEES"]


def _yahoo(symbols, period="5y"):
    from concurrent.futures import ThreadPoolExecutor
    import yahoo
    def one(s):
        df = yahoo.chart(yahoo.yticker(s), "1d", period)
        if df.empty:
            return s, None
        df.index = df.index.normalize()
        df = df[~df.index.duplicated(keep="last")]
        # Yahoo's daily series can lag a day or two behind; rebuild missing recent days from 5-minute bars
        intr = yahoo.chart(yahoo.yticker(s), "5m", "5d")
        if not intr.empty:
            intr = intr[(intr.index.hour * 60 + intr.index.minute >= 555) & (intr.index.hour * 60 + intr.index.minute < 930)]
            g = intr.groupby(intr.index.normalize()).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                                        close=("close", "last"), volume=("volume", "sum"))
            extra = g[~g.index.isin(df.index)]  # also fills days missing in the middle of Yahoo's daily series
            if len(extra):
                df = pd.concat([df, extra[df.columns]]).sort_index()
        # Before 15:45 IST today's bar is still forming: drop it so a run during market hours can't lock in a half day
        now = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
        if now.hour * 60 + now.minute < 945:
            df = df[df.index < now.normalize()]
        return s, df
    with ThreadPoolExecutor(6) as ex:
        out = {s: df for s, df in ex.map(one, symbols) if df is not None}
    return out


def _kite(symbols, days=1100):
    from kiteconnect import KiteConnect
    key = os.environ["KITE_API_KEY"]
    token = os.environ.get("KITE_ACCESS_TOKEN") or (CACHE / "kite_token.txt").read_text().strip()
    kite = KiteConnect(api_key=key); kite.set_access_token(token)
    inst = {i["tradingsymbol"]: i["instrument_token"] for i in kite.instruments("NSE")}
    inst["NIFTY"] = inst.get("NIFTY 50")
    end = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
    out = {}
    for s in symbols:
        tok = inst.get(s)
        if not tok:
            continue
        rows = []
        start = end - pd.Timedelta(days=days)
        while start < end:  # Kite allows ~2000 daily candles per call
            stop = min(start + pd.Timedelta(days=1900), end)
            rows += kite.historical_data(tok, start.to_pydatetime(), stop.to_pydatetime(), "day")
            start = stop + pd.Timedelta(days=1)
        d = pd.DataFrame(rows)
        if d.empty:
            continue
        d["date"] = pd.to_datetime(d["date"]).dt.tz_localize(None).dt.normalize()
        out[s] = d.set_index("date")[["open", "high", "low", "close", "volume"]]
    return out


def load_bars(symbols=None, source=None) -> dict[str, pd.DataFrame]:
    symbols = symbols or (UNIVERSE + ["NIFTY"] + ETFS)
    source = source or ("kite" if os.environ.get("KITE_API_KEY") and (os.environ.get("KITE_ACCESS_TOKEN") or (CACHE / "kite_token.txt").exists()) else "yahoo")
    note = None
    if source == "kite":
        try:
            bars = _kite(symbols)
            if len(bars) < len(symbols) // 2:
                raise RuntimeError(f"Kite returned only {len(bars)} of {len(symbols)} symbols")
        except Exception as exc:  # expired daily token, network, etc. -> fall back so the day still runs
            note = f"Kite failed ({type(exc).__name__}: {str(exc)[:120]}); used Yahoo. Run the Kite login before 9:00."
            print(note)
            source, bars = "yahoo", _yahoo(symbols)
    else:
        bars = _yahoo(symbols)
    meta = {"source": source, "note": note, "symbols": len(bars), "last_bar": str(max(d.index.max() for d in bars.values()).date()) if bars else None}
    (CACHE / "bars_meta.json").write_text(json.dumps(meta))
    pd.to_pickle(bars, CACHE / "bars.pkl")
    return bars
