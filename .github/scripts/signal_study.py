"""Wo liegen die Kaufsignale der Regeln – und was haben sie danach gebracht?

Lädt echte Kursgeschichten (yfinance), rechnet die Regel-Einschätzung für jeden Handelstag der letzten Jahre
(ohne Nachrichten, wie im Rückblick) und vergleicht die Folgerendite über den Anlagehorizont:
  - alle Tage (Basis)
  - Tage mit „Kaufen prüfen“
  - Rücksetzer im Aufwärtstrend (Kurs über SMA200, 5–15 % unter dem 20-Tage-Hoch)
  - überdehnte Tage (RSI > 70 oder > 12 % über SMA50)
Außerdem: Wie oft lag ein Kaufsignal nahe am Hoch / bei hohem RSI?
"""
import os
import sys
import json

import numpy as np
import pandas as pd
import yfinance as yf

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
from app import analysis, indicators as ind  # noqa: E402

SYMBOLS = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "JPM", "V", "UNH", "XOM", "JNJ", "PG", "KO",
           "COST", "AMD", "NFLX", "INTC", "BA", "DIS", "PFE", "NKE", "CAT", "WMT",
           "SAP.DE", "SIE.DE", "ALV.DE", "BAS.DE", "BAYN.DE", "DTE.DE", "MBG.DE", "BMW.DE", "IFX.DE", "RHM.DE",
           "ADS.DE", "DBK.DE", "AIR.PA", "ASML.AS", "MC.PA", "NOVO-B.CO", "EUNL.DE", "EXS1.DE"]
HORIZONS = {"short": 5, "medium": 20, "long": 60}
START = pd.Timestamp("2019-01-01")


def load():
    out = {}
    for s in SYMBOLS:
        try:
            df = yf.Ticker(s).history(period="10y", interval="1d", auto_adjust=True)
        except Exception as exc:  # noqa: BLE001
            print("skip", s, exc)
            continue
        if df is None or len(df) < 800:
            continue
        df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna()
        df.index = pd.DatetimeIndex(df.index.tz_localize(None) if df.index.tz else df.index)
        out[s] = df
    return out


def rows_for(sym, df, step=1):
    d = ind.add_all(df)
    close = d["close"].to_numpy()
    hi20 = d["high"].rolling(20).max().to_numpy()
    out = []
    for i in range(300, len(d) - 60, step):
        if d.index[i] < START:
            continue
        rec_by_h = {}
        for h in HORIZONS:
            a = analysis.analyze(sym, d.iloc[i - 299: i + 1], analysis.Profile(h, "balanced"), with_breakout=False)
            rec_by_h[h] = analysis.recommend(a, None, analysis.Profile(h, "balanced")).action
        m = a.metrics
        c = close[i]
        out.append({
            "sym": sym, "i": i,
            **{f"act_{h}": rec_by_h[h] for h in HORIZONS},
            **{f"fwd_{h}": close[i + n] / c - 1 for h, n in HORIZONS.items()},
            "rsi": m["rsi"], "from_hi20": c / hi20[i] - 1, "from_hi52": (m["from_high_pct"] or 0) / 100,
            "over50": c / m["sma50"] - 1 if m["sma50"] else np.nan,
            "uptrend": bool(m["sma200"] and c > m["sma200"] and (m["sma50"] or 0) > m["sma200"]),
        })
    return out


def stats(x: pd.DataFrame, h: str) -> dict:
    f = x[f"fwd_{h}"]
    if not len(f):
        return {"n": 0}
    return {"n": int(len(f)), "mean_%": round(f.mean() * 100, 2), "median_%": round(f.median() * 100, 2),
            "hit_%": round((f > 0).mean() * 100, 1)}


def main():
    data = load()
    print("Werte:", len(data))
    if os.environ.get("STUDY_DUMP"):
        pd.concat(data, names=["sym", "date"]).to_csv(os.environ["STUDY_DUMP"])
    rows = []
    for s, df in data.items():
        rows += rows_for(s, df)
    t = pd.DataFrame(rows)
    report = {}
    for h in HORIZONS:
        buy = t[t[f"act_{h}"] == analysis.BUY]
        sell = t[t[f"act_{h}"] == analysis.SELL]
        dip = t[t["uptrend"] & (t["from_hi20"] <= -0.05) & (t["from_hi20"] >= -0.15)]
        ext = t[(t["rsi"] > 70) | (t["over50"] > 0.12)]
        report[h] = {
            "alle Tage": stats(t, h), "Kaufen prüfen": stats(buy, h), "Reduzieren prüfen": stats(sell, h),
            "Rücksetzer im Aufwärtstrend": stats(dip, h), "Überdehnt": stats(ext, h),
            "Kaufsignale – Lage": {
                "Anteil Kaufsignale an allen Tagen_%": round(len(buy) / len(t) * 100, 1),
                "RSI median": round(buy["rsi"].median(), 1) if len(buy) else None,
                "RSI > 65_%": round((buy["rsi"] > 65).mean() * 100, 1) if len(buy) else None,
                "max. 2 % unter 20T-Hoch_%": round((buy["from_hi20"] >= -0.02).mean() * 100, 1) if len(buy) else None,
                "max. 3 % unter 52W-Hoch_%": round((buy["from_hi52"] >= -0.03).mean() * 100, 1) if len(buy) else None,
                "im Rücksetzer (5–15 % unter 20T-Hoch)_%": round(((buy["from_hi20"] <= -0.05) & (buy["from_hi20"] >= -0.15)).mean() * 100, 1) if len(buy) else None,
                "über SMA50 median_%": round(buy["over50"].median() * 100, 1) if len(buy) else None,
            },
        }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a") as fh:
            fh.write("## Signalstudie\n```json\n" + json.dumps(report, indent=2, ensure_ascii=False) + "\n```\n")


if __name__ == "__main__":
    main()
