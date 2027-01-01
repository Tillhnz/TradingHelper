"""Einmal-Sonde: Welche Felder liefern onvista (Fonds) und Yahoo (Dividenden, Fondsdaten) wirklich?"""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, "backend")
from app import gettex, marketstore, market  # noqa: E402
marketstore.open_store(Path(tempfile.mkdtemp()) / "m.db")
import yfinance as yf

for isin in ["IE00B4L5Y983", "IE00B3RBWM25", "IE00BK5BQT80", "IE00B5BMR087", "DE000A0F5UF5", "IE00BM67HT60"]:
    try:
        snap = gettex._get(f"/instruments/FUND/ISIN:{isin}/snapshot")
    except Exception as e:
        print("onvista", e); snap = {}
        gettex._STATE["cool_until"] = 0
    print("=====", isin, (snap.get("instrument") or {}).get("name"))
    print("keys:", sorted(snap.keys()))
    for k, v in snap.items():
        if k.endswith("List") and isinstance(v, dict):
            lst = v.get("list") or []
            print(" ", k, len(lst), json.dumps(lst[:2], ensure_ascii=False)[:400])
    for k in ("fundsBaseData", "fundsDetails"):
        print(" ", k, json.dumps(snap.get(k), ensure_ascii=False)[:900])
    hits = market._search_yahoo(isin, 10)
    print(" yahoo:", [(h["symbol"], h["exchange"], h["currency"]) for h in hits])
    if hits:
        t = yf.Ticker(hits[0]["symbol"])
        d = t.dividends
        print(" dividends", hits[0]["symbol"], len(d), d.tail(3).to_dict())
        try:
            fd = t.funds_data
            print(" funds_data top", fd.top_holdings.head(3).to_dict() if fd.top_holdings is not None else None)
            print(" sectors", fd.sector_weightings)
            print(" ops", fd.fund_operations.to_dict() if fd.fund_operations is not None else None)
        except Exception as e:
            print(" funds_data error", e)
        inf = t.info or {}
        print(" info", {k: inf.get(k) for k in ("quoteType", "netExpenseRatio", "totalAssets", "yield", "fundInceptionDate", "category", "longName")})
    try:
        print(" yf by isin", yf.Ticker(isin).ticker)
    except Exception as e:
        print(" yf isin err", e)
for s in ["SAP.DE", "AAPL"]:
    t = yf.Ticker(s)
    print(s, "div", len(t.dividends), t.dividends.tail(2).to_dict())
    h = t.history(period="2y", auto_adjust=False, actions=True)
    print(s, h.columns.tolist(), h["Dividends"][h["Dividends"] > 0].tail(2).to_dict())
