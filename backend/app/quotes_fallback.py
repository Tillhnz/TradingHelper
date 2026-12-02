"""Ersatzquellen, wenn onvista (gettex) nicht liefert – z. B. weil onvista die eigene IP drosselt oder sperrt.

- Tradegate (www.tradegate.de/refresh.php?isin=…): aktueller Kurs, Geld/Brief, Tageshoch/-tief, Vortag, Umsatz –
  Echtzeit von der Börse Tradegate. Gleiche Handelszeiten wie gettex (8–22 Uhr), Kurse liegen meist sehr nah beieinander.
- Lang & Schwarz (www.ls-tc.de): Suche nach ISIN, Tagesverlauf (Minutenpunkte) und Tagesschlusskurse über viele Jahre.

Beide brauchen kein Konto. Gemerkt wird je ISIN die L&S-Nummer (dauerhaft) und Kurse kurz (30 s bzw. 30 min)."""

from __future__ import annotations

import logging
import threading
import time

import pandas as pd
import requests

from . import marketstore

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
LS = "https://www.ls-tc.de/_rpc/json"
_CACHE: dict[tuple, tuple[float, object]] = {}
_LOCK = threading.Lock()


class FallbackError(RuntimeError):
    pass


def _cached(key: tuple, ttl: float, fn):
    with _LOCK:
        hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _LOCK:
        if len(_CACHE) > 4000:
            _CACHE.clear()
        _CACHE[key] = (time.time(), val)
    return val


def de_number(v) -> float | None:
    """Tradegate liefert Zahlen mal als Zahl, mal als deutschen Text („54,40“, „+5,80“, „./.“)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("\xa0", "")
    if not s or s in ("./.", "-", "--"):
        return None
    s = s.replace(".", "").replace(",", ".") if "," in s else s
    try:
        return float(s)
    except ValueError:
        return None


# ---------------------------------------------------------------- Tradegate: aktueller Kurs

def tradegate_quote(isin: str) -> dict:
    def fetch():
        r = requests.get("https://www.tradegate.de/refresh.php", params={"isin": isin}, headers=UA, timeout=(4, 8))
        if not r.ok:
            raise FallbackError(f"Tradegate meldet Fehler {r.status_code}")
        try:
            d = r.json()
        except ValueError as exc:
            raise FallbackError("Unerwartete Antwort von Tradegate") from exc
        last = de_number(d.get("last"))
        if last is None or last <= 0:
            raise FallbackError("Tradegate hat keinen Kurs für diesen Wert")
        return {
            "price": last, "previous_close": de_number(d.get("close")), "high": de_number(d.get("high")),
            "low": de_number(d.get("low")), "bid": de_number(d.get("bid")), "ask": de_number(d.get("ask")),
            "volume": de_number(d.get("stueck")), "change_pct": de_number(d.get("delta")),
            "time": int(time.time()), "realtime": True, "source": "Tradegate",
        }

    return _cached(("tg", isin.upper()), 20, fetch)


# ---------------------------------------------------------------- Lang & Schwarz: Suche, Verlauf, Historie

def _ls_get(path: str, params: dict) -> object:
    r = requests.get(f"{LS}{path}", params={**params, "localeId": 2}, headers=UA, timeout=(4, 10))
    if not r.ok:
        raise FallbackError(f"Lang & Schwarz meldet Fehler {r.status_code}")
    try:
        return r.json()
    except ValueError as exc:
        raise FallbackError("Unerwartete Antwort von Lang & Schwarz") from exc


def ls_search(query: str) -> list[dict]:
    data = _cached(("lss", query.lower()), 3600, lambda: _ls_get("/.lstc/instrument/search/main", {"q": query}))
    return [x for x in (data or []) if isinstance(x, dict) and x.get("isin")]


def ls_id(isin: str) -> tuple[int, str]:
    """L&S-Instrumentnummer und Name zu einer ISIN (dauerhaft gemerkt)."""
    isin = isin.upper()
    store = marketstore.get_store()
    hit = store.get(f"ls:id:{isin}") if store is not None else None
    if hit:
        return int(hit["id"]), hit.get("name") or isin
    found = next((x for x in ls_search(isin) if str(x.get("isin")).upper() == isin), None)
    if not found:
        raise FallbackError("Wert bei Lang & Schwarz nicht gefunden")
    iid = int(found.get("instrumentId") or found["id"])
    name = " ".join(str(found.get("displayname") or isin).split()).title()
    if store is not None:
        store.put(f"ls:id:{isin}", {"id": iid, "name": name})
    return iid, name


def _series(isin: str, series: str) -> list:
    iid, _ = ls_id(isin)
    data = _ls_get("/instrument/chart/dataForInstrument",
                   {"instrumentId": iid, "marketId": 1, "quotetype": "mid", "series": series})
    pts = ((data or {}).get("series") or {}).get(series, {}).get("data") or []
    if not pts:
        raise FallbackError("Lang & Schwarz hat keine Kurse für diesen Wert")
    return pts


def ls_history(isin: str) -> pd.DataFrame:
    """Tagesschlusskurse (Mittelkurs) über viele Jahre. Nur Schluss – Eröffnung/Hoch/Tief = Schluss, kein Volumen."""
    def fetch():
        pts = _series(isin, "history")
        idx = pd.to_datetime([p[0] for p in pts], unit="ms", utc=True).tz_convert("Europe/Berlin").normalize()
        close = pd.Series([float(p[1]) for p in pts], index=idx)
        close = close[~close.index.duplicated(keep="last")].sort_index()
        return pd.DataFrame({"open": close, "high": close, "low": close, "close": close, "volume": 0.0})

    return _cached(("lsh", isin.upper()), 1800, fetch).copy()


def ls_intraday(isin: str) -> pd.DataFrame:
    """Kurse des laufenden Handelstags im Minutentakt (Mittelkurs)."""
    def fetch():
        pts = _series(isin, "intraday")
        idx = pd.to_datetime([p[0] for p in pts], unit="ms", utc=True).tz_convert("Europe/Berlin")
        return pd.DataFrame({"price": [float(p[1]) for p in pts], "volume": 0.0}, index=idx)

    return _cached(("lsi", isin.upper()), 60, fetch).copy()
