"""Minimal Yahoo Finance chart-API client (query1 host only; no cookies or crumbs needed)."""
import time

import pandas as pd
import requests

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{t}"
HDR = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}


def chart(ticker: str, interval: str, rng: str, tries: int = 3) -> pd.DataFrame:
    for k in range(tries):
        try:
            r = requests.get(URL.format(t=ticker), params={"interval": interval, "range": rng, "includeAdjustedClose": "true"},
                             headers=HDR, timeout=20)
            if r.status_code == 429:
                time.sleep(2 + 3 * k); continue
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            df = pd.DataFrame({"open": q["open"], "high": q["high"], "low": q["low"], "close": q["close"], "volume": q["volume"]},
                              index=pd.to_datetime(res["timestamp"], unit="s", utc=True).tz_convert("Asia/Kolkata").tz_localize(None))
            adj = res["indicators"].get("adjclose")
            if adj and interval == "1d":
                ratio = pd.Series(adj[0]["adjclose"], index=df.index) / df.close
                for c in ("open", "high", "low", "close"):
                    df[c] = df[c] * ratio
            return df.dropna(subset=["open", "close"])
        except Exception:
            time.sleep(1 + k)
    return pd.DataFrame()


def yticker(sym: str) -> str:
    return "^NSEI" if sym == "NIFTY" else f"{sym}.NS"
