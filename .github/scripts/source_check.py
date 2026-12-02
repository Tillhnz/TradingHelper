"""Ersatzquellen für gettex mit echten Daten: Tradegate (Kurs) und Lang & Schwarz (Suche, Verlauf, Historie).
onvista wird dabei als gesperrt behandelt – genau der Fall, den der Ersatz abfangen soll."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "backend")
from app import gettex, marketstore  # noqa: E402

marketstore.open_store(Path(tempfile.mkdtemp()) / "m.db")


def blocked(*a, **k):
    raise gettex.GettexError("onvista gesperrt (Test)", 403)


for name in ("_ov_quote", "_ov_info", "_ov_history", "_ov_intraday", "_ov_search"):
    setattr(gettex, name, blocked)

bad = 0
for isin in ["DE000BAY0017", "NL0000235190", "US67066G1040", "AU0000066086", "IE00B4L5Y983", "DE000MA9TDK7"]:
    sym = gettex.to_symbol(isin)
    try:
        q = gettex.quote(sym)
        i = gettex.info(sym)
        h = gettex.history(sym, "1y", "1d")
        d = gettex.history(sym, "1d", "5m")
        print(f"{isin} {i['name'][:30]:30s} Kurs {q['price']} (Vortag {q['previous_close']}) · "
              f"Historie {len(h)} Tage {h.index[0].date()}–{h.index[-1].date()} · heute {len(d)} Kerzen")
    except Exception as exc:  # noqa: BLE001
        print(f"{isin} FEHLER {exc}")
        bad += isin != "DE000MA9TDK7"  # Hebelzertifikate gibt es bei Tradegate/L&S nicht
print("Suche 'Airbus':", [(r["name"], r["symbol"]) for r in gettex.search("Airbus", 3)])
sys.exit(1 if bad else 0)
