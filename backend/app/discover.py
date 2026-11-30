"""Entdecken: Was ist gerade heiß – und lohnt es sich, es zu beobachten?

Quellen für „worüber reden alle“ (alle ohne Konto):
- ApeWisdom: Erwähnungen auf Reddit (wallstreetbets, stocks, investing …) und wie stark sie zum Vortag gestiegen sind
- StockTwits: Liste der gerade angesagten Symbole
- Yahoo Finance: meistgesuchte Werte (USA und Deutschland)
Dazu ein Kurs-Scan über ein festes Universum großer Werte (DAX, US-Schwergewichte, Europa): neue 52-Wochen-Hochs,
starke 20-Tage-Bewegung, Volumen weit über dem Üblichen.

Jeder Kandidat bekommt Gründe in Klartext, die Einschätzung von TradeHelper (Regeln + News + Modell) und
einen Hype-Hinweis, wenn fast nur Gerede dahintersteckt (kleiner Wert, extreme Schwankung, Kurs unter 5 $).
Ergebnis je Stunde im Speicher; ein Abruf wartet höchstens ein paar Sekunden."""

from __future__ import annotations

import html
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

import numpy as np
import pandas as pd
import requests

from . import analysis, market, marketstore, news

log = logging.getLogger(__name__)

HEADERS = {"User-Agent": "Mozilla/5.0 (TradeHelper; self-hosted)"}
TTL = 60 * 60
KEY = "discover:v2"
# breite Index-ETFs sind kein „Geheimtipp“ – Gerede darüber ist Marktstimmung, kein Kandidat
INDEX_ETFS = {"SPY", "QQQ", "IWM", "DIA", "VOO", "VTI", "IVV", "TQQQ", "SQQQ", "SPXL", "SPXS", "UVXY", "VXX", "EEM", "EWG",
              "IWDA.AS", "GLD", "SLV", "TLT", "HYG"}
MAX_CANDIDATES = 14

# Kurs-Scan: große, liquide Werte (zusätzlich zum Lern-Universum)
SCAN_EXTRA = [
    "ENR.DE", "QIA.DE", "SRT3.DE", "PAH3.DE", "PUM.DE", "LHA.DE", "TKA.DE", "HNR1.DE", "BNR.DE", "1COV.DE", "G1A.DE",
    "HFG.DE", "AIXA.DE", "NEM.DE", "EVT.DE", "SDF.DE", "KGX.DE", "HAG.DE", "R3NK.DE", "TLX.DE",
    "AMD", "INTC", "ORCL", "CRM", "ADBE", "PLTR", "UBER", "SHOP", "COIN", "MSTR", "SMCI", "ARM", "MU", "QCOM", "TSM",
    "LLY", "PFE", "MRK", "ABBV", "NKE", "DIS", "BA", "CAT", "GE", "RTX", "LMT", "PYPL", "SQ", "SNOW", "CRWD", "PANW",
    "RACE", "SU.PA", "AI.PA", "OR.PA", "TTE.PA", "SAN.PA", "ULVR.L", "SHEL.L", "AZN.L", "HSBA.L", "NOVN.SW", "ROG.SW",
]


def _get(url: str, timeout: float = 10) -> dict | list | None:
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        if r.status_code != 200:
            log.info("discover: %s → HTTP %s", url, r.status_code)
            return None
        return r.json()
    except Exception as exc:  # noqa: BLE001
        log.info("discover: %s → %s", url, exc)
        return None


def apewisdom() -> list[dict]:
    """Reddit-Erwähnungen der letzten 24 h, mit Vortag zum Vergleich."""
    data = _get("https://apewisdom.io/api/v1.0/filter/all-stocks/page/1")
    out = []
    for i, r in enumerate((data or {}).get("results", [])[:40]):
        t = str(r.get("ticker") or "").upper()
        if not t or not t.isascii():
            continue
        m, m0 = int(r.get("mentions") or 0), int(r.get("mentions_24h_ago") or 0)
        out.append({"ticker": t, "name": r.get("name"), "mentions": m, "mentions_before": m0, "rank": i + 1})
    return out


def stocktwits_trending() -> list[dict]:
    data = _get("https://api.stocktwits.com/api/2/trending/symbols.json")
    out = []
    for i, s in enumerate((data or {}).get("symbols", [])[:30]):
        t = str(s.get("symbol") or "").upper()
        if t and "." not in t and not t.endswith(".X"):
            out.append({"ticker": t, "name": s.get("title"), "rank": i + 1})
    return out


def yahoo_trending(region: str) -> list[dict]:
    data = _get(f"https://query1.finance.yahoo.com/v1/finance/trending/{region}?count=25")
    quotes = ((((data or {}).get("finance") or {}).get("result") or [{}])[0] or {}).get("quotes", [])
    return [{"ticker": str(q.get("symbol")).upper(), "rank": i + 1} for i, q in enumerate(quotes) if q.get("symbol")]


def _scan_universe() -> list[str]:
    from . import brain

    return list(dict.fromkeys([*brain.BASE_UNIVERSE, *SCAN_EXTRA]))


def price_signals(symbol: str) -> dict | None:
    """Kurs-Auffälligkeiten aus Tageskursen: 52-Wochen-Hoch, 20-Tage-Bewegung, Volumen, Schwankung."""
    try:
        df = market.get_history(symbol, "1y", "1d")
    except Exception:  # noqa: BLE001
        return None
    if df is None or len(df) < 60:
        return None
    c = df["close"].astype(float)
    v = df["volume"].astype(float) if "volume" in df else pd.Series(np.nan, index=df.index)
    last = float(c.iloc[-1])
    hi = float(c.iloc[-252:].max())
    ret20 = float(c.iloc[-1] / c.iloc[-21] - 1) if len(c) > 21 else None
    ret5 = float(c.iloc[-1] / c.iloc[-6] - 1) if len(c) > 6 else None
    vol_ratio = None
    if v.notna().sum() > 40 and float(v.iloc[-60:-5].median() or 0) > 0:
        vol_ratio = float(v.iloc[-5:].mean() / v.iloc[-60:-5].median())
    prior = float(c.iloc[-252:-5].max()) if len(c) > 10 else hi
    new_high = bool(c.iloc[-5:].max() > prior * 1.005)  # in den letzten 5 Tagen über das bisherige Jahreshoch
    vola = float(np.log(c).diff().iloc[-60:].std() * math.sqrt(252))
    return {"price": last, "ret20": ret20, "ret5": ret5, "vol_ratio": vol_ratio, "new_high": new_high,
            "from_high": last / hi - 1 if hi else None, "vola": vola}


def _pct(x: float | None, d: int = 0) -> str:
    return "–" if x is None else f"{x * 100:+.{d}f}".replace(".", ",") + " %"


def _reasons(c: dict) -> list[str]:
    out = []
    a = c.get("reddit")
    if a:
        grow = (a["mentions"] / a["mentions_before"] - 1) if a["mentions_before"] else None
        txt = f"Reddit: {a['mentions']} Erwähnungen in 24 h"
        if grow is not None and grow > 0.3 and a["mentions_before"] >= 5:
            txt += f" ({_pct(grow)} zum Vortag)"
        out.append(txt)
    if c.get("stocktwits"):
        out.append(f"StockTwits: Platz {c['stocktwits']} der angesagten Werte")
    if c.get("yahoo"):
        out.append("Yahoo Finance: gerade viel gesucht")
    p = c.get("px") or {}
    if p.get("new_high"):
        out.append("neues 52-Wochen-Hoch")
    if p.get("ret20") is not None and abs(p["ret20"]) >= 0.12:
        out.append(f"{_pct(p['ret20'])} in 20 Handelstagen")
    if p.get("vol_ratio") is not None and p["vol_ratio"] >= 1.8:
        out.append(f"Handelsvolumen {p['vol_ratio']:.1f}× so hoch wie üblich".replace(".", ","))
    return out


def _risks(c: dict) -> list[str]:
    out = []
    p = c.get("px") or {}
    if p.get("price") is not None and p["price"] < 5:
        out.append("Kurs unter 5 – sehr spekulativ")
    if p.get("vola") is not None and p["vola"] > 0.8:
        out.append(f"extreme Schwankung (~{p['vola'] * 100:.0f} % im Jahr)")
    if p.get("ret20") is not None and p["ret20"] > 0.5:
        out.append("schon stark gelaufen – Rücksetzer möglich")
    buzz_only = (c.get("reddit") or c.get("stocktwits")) and not p.get("new_high") and abs(p.get("ret20") or 0) < 0.05
    if buzz_only:
        out.append("viel Gerede, aber (noch) keine Bewegung im Kurs")
    return out


def _score(c: dict) -> float:
    s = 0.0
    a = c.get("reddit")
    if a:
        s += min(3.0, math.log1p(a["mentions"]) / 2)
        if a["mentions_before"] >= 5:
            s += max(0.0, min(2.0, a["mentions"] / a["mentions_before"] - 1))
    if c.get("stocktwits"):
        s += 2.0 - c["stocktwits"] / 20
    if c.get("yahoo"):
        s += 1.0
    p = c.get("px") or {}
    if p.get("new_high"):
        s += 1.5
    if p.get("ret20") is not None:
        s += max(-1.0, min(2.0, p["ret20"] * 6))
    if p.get("vol_ratio") is not None:
        s += max(0.0, min(1.5, p["vol_ratio"] - 1))
    return round(s, 2)


def _verdict(symbol: str, profile: analysis.Profile) -> dict | None:
    try:
        from . import snapshot, verdict

        _, a, _ = snapshot.technical(symbol, profile, None)
        rec = verdict.final(a, profile, use_cached_news=True)
        return {"action": rec.action, "score": round(rec.combined, 2), "reasons": rec.reasons[:3]}
    except Exception as exc:  # noqa: BLE001
        log.debug("discover: keine Einschätzung %s: %s", symbol, exc)
        return None


def _headline(name: str | None, symbol: str) -> dict | None:
    term = news.search_name(name, symbol)
    if not term:
        return None
    try:
        items = news._relevant(news.fetch_feed(news.google_url(f'"{term}" Aktie when:3d', "de"), "Google News", True), term)
        items += news._relevant(news.fetch_feed(news.google_url(f'"{term}" stock when:3d', "en"), "Google News", True), term)
    except Exception:  # noqa: BLE001
        return None
    items.sort(key=lambda i: i.published or "", reverse=True)
    if not items:
        return None
    it = items[0]
    return {"headline": it.headline, "source": it.source, "url": it.url, "published": it.published, "sentiment": round(it.sentiment, 2)}


def compute() -> dict:
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_ape, f_st = pool.submit(apewisdom), pool.submit(stocktwits_trending)
        f_yus, f_yde = pool.submit(yahoo_trending, "US"), pool.submit(yahoo_trending, "DE")
        ape, st, yus, yde = f_ape.result(), f_st.result(), f_yus.result(), f_yde.result()
    sources = {"Reddit (ApeWisdom)": bool(ape), "StockTwits": bool(st), "Yahoo Finance": bool(yus or yde)}

    cands: dict[str, dict] = {}

    def cand(t: str) -> dict:
        return cands.setdefault(t, {"symbol": t})

    for a in ape:
        cand(a["ticker"]).update(reddit=a, name=a.get("name"))
    for s in st:
        cand(s["ticker"]).update(stocktwits=s["rank"], name=cands[s["ticker"]].get("name") or s.get("name"))
    for y in yus + yde:
        if not y["ticker"].endswith(("=X", "=F", "-USD")) and not y["ticker"].startswith("^"):
            cand(y["ticker"])["yahoo"] = True

    # Kurs-Scan des Universums: nur auffällige Werte kommen dazu
    with ThreadPoolExecutor(max_workers=6) as pool:
        uni = _scan_universe()
        for sym, px in zip(uni, pool.map(price_signals, uni), strict=False):
            if not px:
                continue
            hot = px["new_high"] or abs(px["ret20"] or 0) >= 0.12 or (px["vol_ratio"] or 0) >= 2.0
            if hot or sym in cands:
                cand(sym)["px"] = px
        # Kurse für die Gesprächs-Kandidaten (Reddit/StockTwits/Yahoo), die nicht im Universum sind
        rest = [s for s, c in cands.items() if "px" not in c]
        for sym, px in zip(rest, pool.map(price_signals, rest[:60]), strict=False):
            if px:
                cands[sym]["px"] = px
    # ohne Kurse (unbekanntes Kürzel) fällt ein Kandidat raus
    pool_list = [c for c in cands.values() if c.get("px") and c["symbol"] not in INDEX_ETFS]
    for c in pool_list:
        c["score"] = _score(c)
    ranked = sorted(pool_list, key=lambda c: -c["score"])

    profile = analysis.Profile("medium")
    with ThreadPoolExecutor(max_workers=4) as pool:
        head = ranked[: MAX_CANDIDATES * 2]
        infos = list(pool.map(lambda c: market.cached_info(c["symbol"]) or {}, head))
        for c, info in zip(head, infos, strict=False):
            c["name"] = html.unescape(str(info.get("name") or c.get("name") or c["symbol"]))
            c["currency"] = info.get("currency")
        # gleiche Firma, mehrere Aktiengattungen (GOOG/GOOGL): nur die stärkere zeigen
        seen, top = set(), []
        for c in head:
            key = c["name"].lower()
            if key in seen:
                continue
            seen.add(key)
            top.append(c)
        top = top[:MAX_CANDIDATES]
        verdicts = list(pool.map(lambda c: _verdict(c["symbol"], profile), top))
        heads = list(pool.map(lambda c: _headline(c.get("name"), c["symbol"]), top[:10]))
    items = []
    for i, c in enumerate(top):
        p = c["px"]
        items.append({
            "symbol": c["symbol"], "name": c["name"], "currency": c.get("currency"), "score": c["score"],
            "price": round(p["price"], 2), "ret20": _r(p.get("ret20")), "ret5": _r(p.get("ret5")),
            "vol_ratio": _r(p.get("vol_ratio"), 2), "new_high": p.get("new_high"), "vola": _r(p.get("vola")),
            "buzz": bool(c.get("reddit") or c.get("stocktwits") or c.get("yahoo")),
            "reasons": _reasons(c), "risks": _risks(c), "verdict": verdicts[i],
            "news": heads[i] if i < len(heads) else None,
        })
    return {"generated_at": int(time.time()), "items": items, "sources": sources, "seconds": round(time.time() - t0, 1)}


def _r(x, d=4):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), d)


_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="discover")
_RUNNING: list = []
_LOCK = threading.Lock()


def _run() -> dict:
    try:
        with market.fresh_reads():
            out = compute()
        store = marketstore.get_store()
        if store is not None and out["items"]:
            store.put(KEY, out)
        return out
    finally:
        with _LOCK:
            _RUNNING.clear()


def refresh() -> int:
    """Für den Hintergrund-Takt: neu sammeln, wenn älter als eine Stunde."""
    store = marketstore.get_store()
    hit = store.get_with_age(KEY) if store is not None else None
    if hit and hit[1] < TTL:
        return 0
    return len(_run()["items"])


def get(budget: float = 3.0, force: bool = False) -> dict:
    store = marketstore.get_store()
    hit = store.get_with_age(KEY) if store is not None and not force else None
    if hit and hit[1] < TTL:
        return hit[0]
    with _LOCK:
        if not _RUNNING:
            _RUNNING.append(_POOL.submit(_run))
        fut = _RUNNING[0]
    try:
        return fut.result(timeout=max(0.2, budget))
    except FutureTimeout:
        pass
    except Exception as exc:  # noqa: BLE001
        log.warning("discover: %s", exc)
        return {"error": str(exc), "items": []}
    if hit:
        return {**hit[0], "refreshing": True}
    return {"pending": True, "items": []}
