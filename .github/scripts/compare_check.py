"""Vergleich mit echten Daten: Welt-ETF (thes.), All-World (aussch.), S&P 500, IT-Branchen-ETF, SAP."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "backend")
from app import compare, marketstore  # noqa: E402

marketstore.open_store(Path(tempfile.mkdtemp()) / "m.db")
syms = ["IE00B4L5Y983.GTX", "IE00B3RBWM25.GTX", "IE00B5BMR087.GTX", "IE00BM67HT60.GTX", "SAP.DE"]
out = compare.compare(syms, "5y", 150, True)
print("Zeitraum", out["start"], "–", out["end"], "| Hinweis:", out["note"], "| Fehler:", out["errors"])
bad = []
for i in out["items"]:
    m, f = i["metrics"], i["fund"].get("figures") or {}
    print(f"\n{i['symbol']} {i['name']} [{i['kind']}/{i['class']['kind']}] Yahoo={i['yahoo']} TER={i['ter']} "
          f"Vol={f.get('volume')} Art={f.get('distribution')} seit={f.get('inception')}")
    for k in ("price", "total", "gross"):
        print(f"  {k:5s} gesamt {m[k].get('total_pct')} %  p.a. {m[k].get('cagr_pct')} %  Vola {m[k].get('vol_pct')}  MaxDD {m[k].get('max_dd_pct')}")
    print("  Ausschüttungen", i["dividends"], "TER-Effekt", i["ter_effect_pct"])
    print("  Sparplan", {k: v for k, v in i["plan"]["total"].items() if k != "curve"})
    print("  Positionen", [(h["name"], h["pct"]) for h in (i["fund"].get("holdings") or [])[:4]])
    print("  Branchen", [(b["name"], b["pct"]) for b in (i["fund"].get("branches") or [])[:3]])
    print("  AVD", i["avd"], "| Warnungen:", [(w["level"], w["title"]) for w in i["warnings"]])
print("\nRangfolge", [(r["name"][:30], r["score"], r["verdict"]) for r in out["ranking"]])
print("Paare", [w["title"] for w in out["pair_warnings"]])
print("Korrelation", json.dumps(out["correlation"])[:400])
by = {i["symbol"]: i for i in out["items"]}
if len(by) < 5:
    bad.append("nicht alle Werte geladen")
v = by.get("IE00B3RBWM25.GTX")
if v and not (v["dividends"]["count"] > 0 and v["metrics"]["total"]["total_pct"] > v["metrics"]["price"]["total_pct"]):
    bad.append("Ausschüttungen des All-World (aussch.) fehlen")
for s in ("IE00B4L5Y983.GTX", "IE00B5BMR087.GTX", "IE00BM67HT60.GTX"):
    if s in by and by[s]["ter"] is None:
        bad.append(f"TER fehlt für {s}")
if "IE00BM67HT60.GTX" in by and by["IE00BM67HT60.GTX"]["class"]["kind"] != "theme":
    bad.append("IT-ETF nicht als Branchen-ETF erkannt")
if "SAP.DE" in by and by["SAP.DE"]["class"]["kind"] != "stock":
    bad.append("SAP nicht als Aktie erkannt")
print("\nPROBLEME:", bad or "keine")
sys.exit(1 if bad else 0)
