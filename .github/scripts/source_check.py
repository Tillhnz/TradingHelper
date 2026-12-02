"""Lang & Schwarz: welche Endpunkte liefern Kurs, Intraday und Historie?"""

import time

import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Referer": "https://www.ls-tc.de/de/aktie/bayer-aktie"}


def probe(name, url, **params):
    t = time.time()
    try:
        r = requests.get(url, headers=UA, params=params, timeout=12)
        print(f"{name:34s} {r.status_code} {time.time() - t:4.1f}s {len(r.text):7d}B {r.text[:420]!r}")
    except Exception as exc:  # noqa: BLE001
        print(f"{name:34s} FEHLER {type(exc).__name__}: {exc}")


B = "https://www.ls-tc.de/_rpc/json"
for iid, nm in ((34373, "BAYER"), (None, "MS Faktor")):
    if iid is None:
        probe("search MS faktor", f"{B}/.lstc/instrument/search/main", q="DE000MA9TDK7", localeId=2)
        probe("search vulcan", f"{B}/.lstc/instrument/search/main", q="AU0000066086", localeId=2)
        continue
    probe(f"{nm} intraday mini", f"{B}/instrument/chart/dataForInstrument", container="chart1", instrumentId=iid, marketId=1,
          quotetype="mid", series="intraday", type="mini", localeId=2)
    probe(f"{nm} intraday", f"{B}/instrument/chart/dataForInstrument", instrumentId=iid, marketId=1, quotetype="mid",
          series="intraday", localeId=2)
    probe(f"{nm} history", f"{B}/instrument/chart/dataForInstrument", instrumentId=iid, marketId=1, quotetype="mid",
          series="history", localeId=2)
    probe(f"{nm} history 1y", f"{B}/instrument/chart/dataForInstrument", container="chart4", instrumentId=iid, marketId=1,
          quotetype="mid", series="history", type="large", localeId=2)
    probe(f"{nm} history ohlc", f"{B}/instrument/chart/dataForInstrument", instrumentId=iid, marketId=1, quotetype="mid",
          series="history", chartType="ohlc", localeId=2)
    probe(f"{nm} quote push", "https://www.ls-tc.de/_rpc/json/.lstc/instrument/list/quotes", instrumentIds=iid, localeId=2)
probe("tradegate history?", "https://www.tradegate.de/orderbuch.php", isin="DE000BAY0017")
probe("onvista chart (www)", "https://www.onvista.de/api/v1/instruments/STOCK/ISIN:DE000BAY0017/snapshot")
probe("finanzen.net? (skip)", "https://www.tradegate.de/refresh.php", isin="DE000BAY0017")
