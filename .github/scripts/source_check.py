"""Welche Kursquellen antworten gerade? onvista (gettex), Tradegate, Yahoo (auch Suche nach ISIN), Lang & Schwarz."""

import json
import sys
import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
ISINS = ["DE000BAY0017", "NL0000235190", "US67066G1040", "AU0000066086", "DE000MA9TDK7"]


def probe(name, url, **kw):
    t = time.time()
    try:
        r = requests.get(url, headers=kw.pop("headers", UA), timeout=12, **kw)
        body = r.text[:300].replace("\n", " ")
        print(f"{name:28s} {r.status_code} {time.time() - t:4.1f}s {body}")
        return r
    except Exception as exc:  # noqa: BLE001
        print(f"{name:28s} FEHLER {type(exc).__name__}: {exc}")


for isin in ISINS[:2]:
    probe(f"onvista snapshot {isin}", f"https://api.onvista.de/api/v1/instruments/STOCK/ISIN:{isin}/snapshot")
for isin in ISINS:
    probe(f"tradegate {isin}", f"https://www.tradegate.de/refresh.php?isin={isin}")
for isin in ISINS:
    probe(f"yahoo search {isin}", "https://query2.finance.yahoo.com/v1/finance/search", params={"q": isin, "quotesCount": 5, "newsCount": 0})
probe("yahoo chart BAYN.DE", "https://query2.finance.yahoo.com/v8/finance/chart/BAYN.DE", params={"range": "5d", "interval": "1d"})
probe("ls-tc search", "https://www.ls-tc.de/_rpc/json/.lstc/instrument/search/main", params={"q": "DE000BAY0017", "localeId": 2})
probe("boerse-frankfurt", "https://api.boerse-frankfurt.de/v1/data/price_information/single", params={"isin": "DE000BAY0017", "mic": "XETR"})
sys.exit(0)
