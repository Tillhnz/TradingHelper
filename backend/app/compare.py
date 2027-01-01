"""Aktien und ETFs vergleichen – als Entscheidungshilfe, z. B. fürs Altersvorsorgedepot (AVD).

Für jeden Wert:
  * Kursverlauf in Euro (gettex/Yahoo wie überall in TradeHelper)
  * Ausschüttungen (Dividenden) von Yahoo – als Rendite je Ausschüttung, damit Währung und Börsenplatz egal sind
  * Fondsdaten von onvista (TER, Fondsvolumen, Ausschüttungsart, Region, Branchen, größte Positionen)

Daraus drei Sichten, die die Oberfläche umschalten kann:
  * price  – nur Kurs (Ausschüttungen werden nicht wieder angelegt)
  * total  – Ausschüttungen am Ex-Tag wieder angelegt (Gesamtrendite)
  * gross  – Gesamtrendite vor laufenden Kosten (TER zurückgerechnet) → zeigt, was die TER gekostet hat

Wichtig: Die Kurse eines ETFs enthalten die TER schon (sie wird täglich aus dem Fondsvermögen entnommen).
Sie wird deshalb nie zusätzlich abgezogen, sondern nur für die Sicht „vor Kosten“ zurückgerechnet.
"""

from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import fundamentals, gettex, market, marketstore

log = logging.getLogger(__name__)

PERIODS = {"1y": 1, "2y": 2, "3y": 3, "5y": 5, "10y": 10}
MAX_SYMBOLS = 6
CALC_VERSION = 1

# Altersvorsorgedepot (Altersvorsorgereformgesetz, Start 1.1.2027): Grundzulage 50 % auf die ersten 360 € Eigenbeitrag,
# 25 % auf weitere bis 1.800 € im Jahr (max. 540 €). Kostendeckel 1 % Effektivkosten im Standarddepot.
AVD_STEP1, AVD_STEP2 = 360.0, 1800.0
AVD_COST_CAP = 1.0

# Laufende Kosten beliebter ETFs (Anbieterangaben, Stand 2026) – falls weder onvista noch Yahoo eine TER liefern
KNOWN_TER = {
    "IE00B4L5Y983": 0.20, "IE00BK5BQT80": 0.19, "IE00B3RBWM25": 0.19, "IE00B6R52259": 0.20, "IE00B5BMR087": 0.07,
    "IE00BKM4GZ66": 0.18, "LU0908500753": 0.07, "IE00BFY0GT14": 0.12, "LU1781541179": 0.12, "IE00B3XXRP09": 0.07,
    "IE00BFMXXD54": 0.07, "IE0031442068": 0.07, "IE00B0M62Q58": 0.50, "IE00B1XNHC34": 0.65, "IE00BYX2JD69": 0.20,
    "DE0005933931": 0.16, "IE00BKX55T58": 0.12, "IE00BK5BQV03": 0.12,
}

# Grobe Kenntnis gängiger Indizes, wenn onvista keine Länderaufteilung liefert (Stand 2026, gerundet, nur Hinweis)
INDEX_HINTS = [
    (r"s&p ?500|nasdaq|dow jones|russell|\busa\b|\bu\.?s\.? ", {"usa": 100, "broad": False, "label": "nur USA"}),
    (r"msci world(?!.*ex)", {"usa": 72, "broad": True, "label": "ca. 70 % USA"}),
    (r"acwi|all[- ]?world|all country", {"usa": 63, "broad": True, "label": "ca. 60 % USA"}),
    (r"ftse developed(?!.*ex)", {"usa": 70, "broad": True, "label": "ca. 70 % USA"}),
    (r"stoxx europe 600|msci europe|ftse developed europe", {"usa": 0, "broad": True, "label": "nur Europa"}),
    (r"emerging|schwellen", {"usa": 0, "broad": False, "label": "nur Schwellenländer"}),
    (r"\bdax\b|mdax|germany|deutschland", {"usa": 0, "broad": False, "label": "nur Deutschland"}),
]
LEVER = re.compile(r"\b(lev(erage[d]?)?|[23]x|x[23]|short|daily|ultra|faktor|turbo|hebel)\b", re.I)
THEMES = re.compile(r"clean|energy|robot|automation|semiconductor|halbleiter|technology|tech\b|cyber|security|"
                    r"gaming|esports|blockchain|bitcoin|crypto|gold|silver|silber|defen[cs]e|rüstung|water|wasser|"
                    r"hydrogen|wasserstoff|battery|batter|lithium|cannabis|biotech|health ?care|\bai\b|artificial|"
                    r"metaverse|uranium|space|infrastructure|real estate|immobilien|reit|banks?|financials|"
                    r"consumer|pharma|\boil\b", re.I)


# ---------- Rechnen (ohne Netzwerk, getestet) ----------

def dividend_factors(idx: pd.DatetimeIndex, events: list[tuple[pd.Timestamp, float]]) -> pd.Series:
    """Kumulierter Wiederanlage-Faktor je Tag: Produkt (1 + Ausschüttungsrendite) aller Ex-Tage bis dahin."""
    f = pd.Series(1.0, index=idx)
    for day, y in events:
        if y is None or not math.isfinite(y) or y <= 0 or y > 0.25:  # > 25 % auf einmal: Datenfehler
            continue
        f[f.index >= day] *= 1 + y
    return f


def gross_factor(idx: pd.DatetimeIndex, ter_pct: float | None) -> pd.Series:
    """Rückrechnung der laufenden Kosten: Wert vor Kosten = Wert × (1 + TER)^(Jahre)."""
    if not ter_pct:
        return pd.Series(1.0, index=idx)
    years = (idx - idx[0]).days / 365.25
    return pd.Series((1 + ter_pct / 100) ** years, index=idx)


def metrics(s: pd.Series) -> dict:
    """Kennzahlen einer Wertreihe (beliebige Basis)."""
    s = s.dropna()
    if len(s) < 20:
        return {}
    r = s.pct_change().dropna()
    years = max((s.index[-1] - s.index[0]).days / 365.25, 1e-9)
    total = s.iloc[-1] / s.iloc[0] - 1
    cagr = (1 + total) ** (1 / years) - 1 if total > -1 else -1.0
    vol = float(r.std() * math.sqrt(252)) if len(r) > 5 else None
    peak = s.cummax()
    dd = s / peak - 1
    down = r[r < 0]
    downside = float(down.std() * math.sqrt(252)) if len(down) > 5 else None
    # Dauer bis zur Erholung des größten Verlusts (in Tagen), None = noch nicht erholt
    trough = dd.idxmin()
    before = s[:trough]
    rec = None
    if len(before):
        top = before.max()
        after = s[trough:]
        back = after[after >= top]
        rec = int((back.index[0] - trough).days) if len(back) else None
    months = s.resample("ME").last()
    mret = months.pct_change().dropna()
    return {
        "total_pct": _r(total * 100), "cagr_pct": _r(cagr * 100), "vol_pct": _r(vol * 100) if vol else None,
        "max_dd_pct": _r(dd.min() * 100), "current_dd_pct": _r(dd.iloc[-1] * 100),
        "recovery_days": rec, "recovered": rec is not None or dd.min() > -0.001,
        "ret_per_risk": _r(cagr / vol, 2) if vol else None,
        "sortino": _r(cagr / downside, 2) if downside else None,
        "pos_months_pct": _r((mret > 0).mean() * 100, 0) if len(mret) else None,
        "best_month_pct": _r(mret.max() * 100) if len(mret) else None,
        "worst_month_pct": _r(mret.min() * 100) if len(mret) else None,
        "years": _r(years, 2),
    }


def yearly(s: pd.Series) -> dict[str, float]:
    """Rendite je Kalenderjahr (erstes/letztes Jahr anteilig)."""
    s = s.dropna()
    out = {}
    prev = s.iloc[0]
    for y, grp in s.groupby(s.index.year):
        out[str(y)] = _r((grp.iloc[-1] / prev - 1) * 100)
        prev = grp.iloc[-1]
    return out


def avd_subsidy(yearly_own: float) -> float:
    """Grundzulage im Altersvorsorgedepot für einen Jahres-Eigenbeitrag (ohne Kinderzulage/Bonus)."""
    if yearly_own < 120:
        return 0.0
    a = min(yearly_own, AVD_STEP1) * 0.5
    b = max(0.0, min(yearly_own, AVD_STEP2) - AVD_STEP1) * 0.25
    return a + b


def savings_plan(s: pd.Series, monthly: float, ter_pct: float | None = None, subsidy: bool = False) -> dict:
    """Sparplan: am ersten Handelstag jedes Monats `monthly` € (plus Zulage, anteilig je Monat) kaufen.
    s ist die gewählte Sicht (mit/ohne wiederangelegte Ausschüttungen). Liefert Endwert, Einzahlungen, IZF,
    Kosten durch die TER in Euro (grob: täglich Wert × TER/252) und die Wertkurve je Monat."""
    s = s.dropna()
    if len(s) < 20 or monthly <= 0:
        return {}
    firsts = s.groupby([s.index.year, s.index.month]).head(1)
    zul_rate = avd_subsidy(monthly * 12) / (monthly * 12) if subsidy else 0.0
    units, own, zul, cost = 0.0, 0.0, 0.0, 0.0
    flows: list[tuple[pd.Timestamp, float]] = []
    buy_days = set(firsts.index)
    curve = []
    daily_ter = (ter_pct or 0) / 100 / 252
    for day, price in s.items():
        if day in buy_days:
            add = monthly * (1 + zul_rate)
            units += add / price
            own += monthly
            zul += monthly * zul_rate
            flows.append((day, -monthly))
        cost += units * price * daily_ter
        if day in buy_days:
            curve.append({"date": day.strftime("%Y-%m-%d"), "value": round(units * price, 2), "own": round(own, 2)})
    end = units * s.iloc[-1]
    irr = xirr(flows + [(s.index[-1], end)])
    # Rendite des Fonds selbst: Zulage zählt als eigene Einzahlung (sonst treibt die Zulage den IZF hoch)
    market = xirr([(d, v * (1 + zul_rate)) for d, v in flows] + [(s.index[-1], end)]) if zul_rate else irr
    return {"end": round(float(end), 2), "own": round(own, 2), "subsidy": round(zul, 2), "gain": round(float(end - own), 2),
            "irr_pct": _r(irr * 100) if irr is not None else None,
            "irr_market_pct": _r(market * 100) if market is not None else None, "ter_cost": round(float(cost), 2), "curve": curve,
            "months": len(buy_days)}


def xirr(flows: list[tuple[pd.Timestamp, float]]) -> float | None:
    if len(flows) < 2:
        return None
    t0 = flows[0][0]
    ts = [((d - t0).days / 365.25, v) for d, v in flows]

    def npv(r):
        return sum(v / (1 + r) ** t for t, v in ts)

    lo, hi = -0.99, 10.0
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def correlations(series: dict[str, pd.Series]) -> dict[str, dict[str, float]]:
    df = pd.DataFrame({k: v for k, v in series.items()}).pct_change()
    c = df.corr(min_periods=30)
    return {a: {b: _r(c.loc[a, b], 2) for b in c.columns if not pd.isna(c.loc[a, b])} for a in c.index}


# ---------- Einschätzung: Warnungen und Eignung fürs Altersvorsorgedepot ----------

def classify(name: str, fund: dict | None, kind: str | None) -> dict:
    """Was ist das für ein Wert? Einzelaktie, breiter ETF, Themen-/Länder-ETF, Hebelprodukt, Krypto."""
    n = (name or "").lower()
    fig = (fund or {}).get("figures") or {}
    text = " ".join(str(x) for x in (name, fig.get("focus"), fig.get("region"), fig.get("benchmark")) if x).lower()
    if kind == "crypto" or re.search(r"bitcoin|ethereum|crypto|krypto", n) and kind != "fund":
        return {"kind": "crypto"}
    if LEVER.search(text):
        return {"kind": "lever"}
    if kind == "stock":
        return {"kind": "stock"}
    if kind != "fund" and not fund:
        return {"kind": "unknown"}
    hint = next((h for pat, h in INDEX_HINTS if re.search(pat, text)), None)
    theme = THEMES.search(text)
    if theme:
        return {"kind": "theme", "theme": theme.group(0), "hint": hint}
    br = (fund or {}).get("branches") or []
    if br and (br[0].get("pct") or 0) >= 60:
        return {"kind": "theme", "theme": br[0]["name"], "hint": hint}
    return {"kind": "etf", "hint": hint}


def assess(item: dict, m: dict) -> tuple[list[dict], dict]:
    """Warnungen (level: bad/warn/info/good) und eine AVD-Eignung 0–100 mit Begründung."""
    w: list[dict] = []
    score = 100
    c = item.get("class") or {}
    kind = c.get("kind")
    f = item.get("fund") or {}
    fig = f.get("figures") or {}
    ter = item.get("ter")

    def add(level, title, text, minus=0):
        nonlocal score
        w.append({"level": level, "title": title, "text": text})
        score -= minus

    if kind == "lever":
        add("bad", "Hebel- oder Short-Produkt", "Verluste vervielfachen sich, über Jahre verliert so ein Produkt oft Wert "
            "selbst bei steigendem Markt. Für die Altersvorsorge ungeeignet und im Altersvorsorgedepot nicht zu erwarten.", 80)
    elif kind == "crypto":
        add("bad", "Kryptowährung", "Sehr starke Schwankungen, kein laufender Ertrag. Fürs Altersvorsorgedepot nicht zugelassen "
            "zu erwarten – höchstens als kleine Beimischung außerhalb.", 70)
    elif kind == "stock":
        add("warn", "Einzelaktie – hohes Einzelrisiko", "Ein einzelnes Unternehmen kann dauerhaft einbrechen. Für die Altersvorsorge "
            "ist ein breit gestreuter ETF die Basis; Einzelaktien höchstens als Beimischung.", 45)
    elif kind == "theme":
        add("warn", f"Themen-/Branchen-ETF ({c.get('theme')})", "Setzt auf ein einzelnes Thema oder eine Branche. Solche Fonds "
            "laufen oft nach einem Hype jahrelang schlechter als der breite Markt – nur als Beimischung.", 30)

    hint = c.get("hint")
    if hint and not hint["broad"] and kind in ("etf", "theme"):
        add("warn", f"Starker Länder-/Regionenfokus ({hint['label']})", "Die Entwicklung hängt an einem Land oder einer Region. "
            "Fürs Altersvorsorgedepot als Basis besser weltweit streuen.", 15)
    elif hint and hint.get("usa", 0) >= 65 and kind == "etf":
        add("info", f"Hoher USA-Anteil ({hint['label']})", "Weltweit, aber von US-Konzernen dominiert. Wer breiter streuen will, "
            "ergänzt z. B. Schwellenländer oder nimmt einen All-World-/ACWI-ETF.", 3)

    countries = f.get("countries") or []
    top_c = countries[0] if countries else None
    if top_c and top_c.get("pct") and top_c["pct"] >= 60 and not (hint and hint["usa"] >= 60):
        add("warn", f"{top_c['name']}: {top_c['pct']:.0f} % des Fonds", "Sehr starker Länderfokus.", 10)

    holdings = f.get("holdings") or []
    if holdings and kind in ("etf", "theme"):
        top = holdings[0]
        top8 = sum(h.get("pct") or 0 for h in holdings)
        if top.get("pct") and top["pct"] >= 10:
            add("warn", f"Klumpenrisiko: {top['name']} {top['pct']:.0f} %", "Eine einzelne Position macht einen großen Teil des "
                "Fonds aus. Läuft sie schlecht, zieht sie den ganzen ETF mit.", 10)
        elif top8 >= 40:
            add("warn", f"Die größten {len(holdings)} Positionen: {top8:.0f} %", "Der Fonds hängt stark an wenigen Unternehmen.", 8)
        elif top8 >= 25:
            add("info", f"Die größten {len(holdings)} Positionen: {top8:.0f} %", "Spürbare Konzentration auf die größten Konzerne – "
                "bei Welt-Indizes derzeit normal.", 0)
    branches = f.get("branches") or []
    if branches and kind in ("etf", "theme") and branches[0].get("pct") and branches[0]["pct"] >= 35:
        b = branches[0]
        add("warn", f"Branchenfokus: {b['name']} {b['pct']:.0f} %", "Über ein Drittel in einer Branche – eine Schwächephase dieser "
            "Branche trifft den Fonds stark.", 8)

    if ter is None and kind in ("etf", "theme"):
        add("info", "Laufende Kosten unbekannt", "Keine Datenquelle liefert die TER dieses Fonds. Trag sie unter „Kennzahlen“ ein "
            "(steht im Factsheet des Anbieters), dann fließt sie in Vergleich und Einschätzung ein.", 5)
    if ter is not None and kind in ("etf", "theme", "unknown"):
        if ter > AVD_COST_CAP:
            add("bad", f"Laufende Kosten {ter:.2f} % – über dem AVD-Kostendeckel", "Im Altersvorsorgedepot sind die Effektivkosten "
                "im Standarddepot auf 1 % im Jahr gedeckelt; dazu kommen noch Depotkosten. Über 40 Jahre frisst 1 % etwa ein "
                "Drittel der Erträge.", 30)
        elif ter > 0.5:
            add("warn", f"Teuer: TER {ter:.2f} %", "Breite Welt-ETFs kosten 0,05–0,25 % im Jahr. Jedes Zehntel Prozent weniger "
                "bleibt über Jahrzehnte spürbar im Depot.", 12)
        elif ter <= 0.2:
            add("good", f"Günstig: TER {ter:.2f} %", "Niedrige laufende Kosten.", 0)
    vol = fig.get("volume")
    if vol is not None and kind in ("etf", "theme"):
        if vol < 100e6:
            add("warn", f"Kleiner Fonds ({vol / 1e6:.0f} Mio. €)", "Unter 100 Mio. € werden ETFs häufiger geschlossen oder "
                "zusammengelegt – das erzwingt einen Verkauf zum ungünstigen Zeitpunkt.", 10)
        elif vol >= 1e9:
            add("good", f"Großer Fonds ({vol / 1e9:.1f} Mrd. €)", "Groß und etabliert – Schließung unwahrscheinlich.", 0)
    inc = fig.get("inception")
    if inc and item.get("first_price") and inc > item["first_price"]:
        inc = None  # Yahoo meldet teils das Datum einer neuen Anteilsklasse – Kurse gibt es länger
    if inc:
        age = (pd.Timestamp.now() - pd.Timestamp(inc)).days / 365.25
        if age < 3:
            add("info", "Junger Fonds", f"Erst seit {age:.1f} Jahren am Markt – wenig Erfahrung mit schlechten Börsenphasen.", 5)
    if (fig.get("replication") or "").lower().startswith(("synth", "swap")):
        add("info", "Synthetische Nachbildung", "Bildet den Index per Tauschgeschäft (Swap) nach statt die Aktien zu kaufen. "
            "Reguliert und abgesichert, aber mit kleinem Gegenparteirisiko.", 2)
    if m.get("max_dd_pct") is not None and m["max_dd_pct"] < -50:
        add("warn", f"Größter Verlust {m['max_dd_pct']:.0f} %", "Mehr als halbiert im Vergleichszeitraum – das muss man über Jahre "
            "aushalten können.", 10)
    if item.get("short_history"):
        add("info", "Kurze Kurshistorie", item["short_history"], 0)

    score = max(0, min(100, score))
    verdict = ("gut geeignet als Basis" if score >= 85 else "geeignet, mit Abstrichen" if score >= 65
               else "nur als Beimischung" if score >= 40 else "ungeeignet")
    return w, {"score": score, "verdict": verdict}


def pair_warnings(items: list[dict], corr: dict) -> list[dict]:
    """Paare, die kaum zusätzliche Streuung bringen: fast gleicher Verlauf oder dieselben größten Positionen."""
    out = []
    hold = {i["symbol"]: {h["name"] for h in ((i.get("fund") or {}).get("holdings") or [])} for i in items}
    for a_i, a in enumerate(items):
        for b in items[a_i + 1:]:
            c = (corr.get(a["symbol"]) or {}).get(b["symbol"])
            both = hold[a["symbol"]] & hold[b["symbol"]]
            n = min(len(hold[a["symbol"]]), len(hold[b["symbol"]]))
            why = []
            if c is not None and c >= 0.95:
                why.append(f"Korrelation {c:.2f}")
            if n >= 5 and len(both) >= 0.7 * n:
                why.append(f"{len(both)} von {n} größten Positionen gleich")
            if why:
                out.append({"level": "info", "title": f"{a['name']} und {b['name']} ähneln sich stark ({', '.join(why)})",
                            "text": "Beide zusammen bringen kaum zusätzliche Streuung. Für das Altersvorsorgedepot reicht einer – "
                                    "entscheidend sind dann Kosten, Fondsgröße und Ausschüttungsart."})
    return out[:6]


# ---------- Daten holen ----------

def _yahoo_symbol(symbol: str) -> str | None:
    """Yahoo-Symbol für Dividenden. gettex-Werte über die ISIN (Börsenplatz in Euro bevorzugt)."""
    if not gettex.is_gettex(symbol):
        return symbol
    isin = gettex.isin_of(symbol)
    store = marketstore.get_store()
    key = f"yahoo-for:{isin}"
    if store is not None:
        hit = store.get(key, max_age=30 * 86400)
        if hit is not None:
            return hit.get("symbol")
    found = None
    try:
        hits = market._search_yahoo(isin, 10)
        pref = [".DE", ".F", ".AS", ".MI", ".PA", ".L", ""]
        hits.sort(key=lambda h: next((i for i, s in enumerate(pref) if s and h["symbol"].endswith(s)), len(pref)))
        found = hits[0]["symbol"] if hits else None
    except Exception as exc:  # noqa: BLE001
        log.info("Yahoo-Symbol für %s: %s", isin, exc)
    if store is not None:
        store.put(key, {"symbol": found})
    return found


def _dividends(symbol: str, start: pd.Timestamp) -> tuple[list[tuple[pd.Timestamp, float]], str | None]:
    """Ausschüttungen als Rendite (Dividende / Schlusskurs am Vortag) – unabhängig von Währung und Börsenplatz."""
    ysym = _yahoo_symbol(symbol)
    if not ysym:
        return [], None
    store = marketstore.get_store()
    key = f"divs:{ysym}"
    if store is not None:
        hit = store.get(key, max_age=86400)
        if hit is not None:
            return [(pd.Timestamp(d), y) for d, y in hit["events"] if pd.Timestamp(d) >= start], ysym
    try:
        h = market._yf().Ticker(ysym).history(period="max", auto_adjust=False, actions=True)
    except Exception as exc:  # noqa: BLE001
        log.info("Dividenden %s: %s", ysym, exc)
        return [], ysym
    events = []
    if h is not None and not h.empty and "Dividends" in h:
        h.index = pd.DatetimeIndex(h.index.tz_localize(None) if h.index.tz else h.index).normalize()
        close = h["Close"].shift(1)
        for day, div in h["Dividends"][h["Dividends"] > 0].items():
            prev = close.get(day)
            if prev and prev > 0:
                events.append((day.strftime("%Y-%m-%d"), float(div / prev)))
    if store is not None:
        store.put(key, {"events": events})
    return [(pd.Timestamp(d), y) for d, y in events if pd.Timestamp(d) >= start], ysym


SECTORS_DE = {"technology": "Technologie", "financial_services": "Finanzen", "healthcare": "Gesundheit",
              "consumer_cyclical": "Zyklischer Konsum", "consumer_defensive": "Basiskonsum", "industrials": "Industrie",
              "communication_services": "Kommunikation", "energy": "Energie", "basic_materials": "Rohstoffe",
              "utilities": "Versorger", "realestate": "Immobilien"}


def _distribution_from_name(name: str) -> str | None:
    n = f" {name or ''} ".lower()
    if re.search(r"\b(acc|accumulating|accumulation|thesaur\w*|capitalisation|[0-9]c)\b", n):
        return "thesaurierend"
    if re.search(r"\b(dist|distributing|distribution|ausschütt\w*|[0-9]d|inc|income)\b", n):
        return "ausschüttend"
    return None


def _yahoo_fund(ysym: str | None) -> dict:
    """Fondsdaten von Yahoo (TER, größte Positionen, Branchen, Fondsvolumen) – Ersatz, wenn onvista bremst."""
    if not ysym:
        return {}
    store = marketstore.get_store()
    key = f"yfund:{ysym}"
    if store is not None:
        hit = store.get(key, max_age=7 * 86400)
        if hit is not None:
            return hit
    out: dict = {}
    try:
        t = market._yf().Ticker(ysym)
        inf = t.info or {}
        qt = inf.get("quoteType")
        out = {"kind": "fund" if qt in ("ETF", "MUTUALFUND") else "crypto" if qt == "CRYPTOCURRENCY" else "stock" if qt == "EQUITY" else None,
               "name": inf.get("longName") or inf.get("shortName"), "figures": {}}
        if out["kind"] == "fund":
            fig = out["figures"]
            ter = inf.get("netExpenseRatio")
            holdings, branches = [], []
            try:
                fd = t.funds_data
                ops = fd.fund_operations
                if ter is None and ops is not None and ysym in ops:
                    er = ops[ysym].get("Annual Report Expense Ratio")
                    ter = er * 100 if er is not None and not pd.isna(er) else None
                th = fd.top_holdings
                if th is not None and not th.empty:
                    holdings = [{"name": str(r.get("Name") or i), "pct": _r(float(r.get("Holding Percent") or 0) * 100)}
                                for i, r in th.head(10).iterrows()]
                sw = fd.sector_weightings or {}
                branches = sorted(({"name": SECTORS_DE.get(k, k), "pct": _r(v * 100, 1)} for k, v in sw.items() if v),
                                  key=lambda b: -b["pct"])[:6]
            except Exception as exc:  # noqa: BLE001 – Fondsdetails sind optional
                log.info("Yahoo-Fondsdaten %s: %s", ysym, exc)
            if ter is not None:
                fig["ter"] = _r(ter, 2)
            if inf.get("totalAssets"):
                eur = market.convert_price(float(inf["totalAssets"]), inf.get("currency") if inf.get("currency") not in ("GBp",) else "GBP", "EUR")
                fig["volume"] = _r(eur or inf["totalAssets"], 0)
            if inf.get("fundInceptionDate"):
                fig["inception"] = pd.Timestamp(int(inf["fundInceptionDate"]), unit="s").strftime("%Y-%m-%d")
            dist = _distribution_from_name(out["name"] or "")
            if dist:
                fig["distribution"] = dist
            out["holdings"], out["branches"] = [h for h in holdings if h["pct"]], [b for b in branches if b["pct"]]
    except Exception as exc:  # noqa: BLE001
        log.info("Yahoo-Info %s: %s", ysym, exc)
        return {}
    if store is not None and out.get("kind"):
        store.put(key, out)
    return out


def _fund_info(symbol: str, name: str | None, ysym: str | None) -> dict:
    """onvista (genauer, deutsch) und Yahoo (Ersatz) zusammenführen – fehlende Felder aus Yahoo ergänzen."""
    try:
        ov = fundamentals.get(symbol, name) or {}
    except Exception as exc:  # noqa: BLE001
        log.info("Kennzahlen %s: %s", symbol, exc)
        ov = {}
    if not ov.get("kind") or (ov.get("kind") == "fund" and not (ov.get("figures") or {}).get("ter")) or \
            (ov.get("kind") == "fund" and not ov.get("holdings")):
        y = _yahoo_fund(ysym if gettex.is_gettex(symbol) else symbol)
        if not ov.get("kind"):
            return y or ov
        if ov["kind"] == "fund" and y.get("kind") == "fund":
            ov = {**ov, "figures": {**(y.get("figures") or {}), **(ov.get("figures") or {})}}
            for k in ("holdings", "branches"):
                if not ov.get(k):
                    ov[k] = y.get(k) or []
    if ov.get("kind") == "fund":
        fig = ov.setdefault("figures", {})
        if not fig.get("distribution"):
            d = _distribution_from_name(ov.get("name") or name or "")
            if d:
                fig["distribution"] = d
    return ov


def _load(symbol: str, period: str) -> dict:
    info = {}
    try:
        info = market.symbol_info(symbol)
    except Exception as exc:  # noqa: BLE001
        log.info("Stammdaten %s: %s", symbol, exc)
    name = info.get("name") or symbol
    years = PERIODS[period]
    fetch = "10y" if years > 5 else "5y" if years > 3 else f"{years + 1}y" if years < 3 else "5y"
    df = market.get_history(symbol, fetch, "1d", currency="EUR")
    close = df["close"].astype(float)
    close.index = pd.DatetimeIndex(close.index).normalize()
    close = close[~close.index.duplicated(keep="last")]
    divs, ysym = _dividends(symbol, close.index[0])
    fund = _fund_info(symbol, name, ysym)
    fig = fund.get("figures") if fund.get("kind") == "fund" else None
    if fig is not None and not fig.get("distribution"):
        recent = [d for d, _ in divs if d > close.index[-1] - pd.Timedelta(days=730)]
        fig["distribution"] = "ausschüttend" if recent else "thesaurierend"
    return {"symbol": symbol, "name": name, "close": close, "fund": fund, "divs": divs, "yahoo": ysym,
            "currency": info.get("currency")}


def compare(symbols: list[str], period: str = "3y", monthly: float = 150.0, subsidy: bool = True,
            ter_override: dict[str, float] | None = None) -> dict:
    period = period if period in PERIODS else "3y"
    symbols = [s.upper() for s in dict.fromkeys(symbols) if s][:MAX_SYMBOLS]
    if not symbols:
        return {"items": [], "period": period}
    with ThreadPoolExecutor(max_workers=min(6, len(symbols))) as pool:
        futs = {s: pool.submit(_load, s, period) for s in symbols}
    loaded, errors = [], []
    for s, fu in futs.items():
        try:
            loaded.append(fu.result())
        except Exception as exc:  # noqa: BLE001
            errors.append({"symbol": s, "error": str(exc)})
    if not loaded:
        return {"items": [], "errors": errors, "period": period}

    end = min(x["close"].index[-1] for x in loaded)
    want = end - pd.DateOffset(years=PERIODS[period])
    first = max(x["close"].index[0] for x in loaded)
    start = max(want, first)
    limiter = max(loaded, key=lambda x: x["close"].index[0])
    cal = pd.DatetimeIndex(sorted(set().union(*[set(x["close"][start:end].index) for x in loaded])))

    items, views = [], {"price": {}, "total": {}, "gross": {}}
    for x in loaded:
        p = x["close"].reindex(cal).ffill()[start:end].dropna()
        if p.empty:
            errors.append({"symbol": x["symbol"], "error": "keine Kurse im Zeitraum"})
            continue
        fig = (x["fund"].get("figures") or {})
        kind = x["fund"].get("kind")
        ter = fig.get("ter") if kind == "fund" else (0.0 if kind == "stock" else None)
        ter_source = "Fondsdaten" if ter is not None and kind == "fund" else None
        isin = gettex.isin_of(x["symbol"]) if gettex.is_gettex(x["symbol"]) else None
        if ter is None and kind == "fund" and isin in KNOWN_TER:
            ter, ter_source = KNOWN_TER[isin], "Anbieterangabe"
        if (ter_override or {}).get(x["symbol"]) is not None:
            ter, ter_source = float(ter_override[x["symbol"]]), "eigene Angabe"
        divs = [(d, y) for d, y in x["divs"] if p.index[0] < d <= p.index[-1]]
        total = p * dividend_factors(p.index, divs)
        gross = total * gross_factor(p.index, ter)
        for k, v in (("price", p), ("total", total), ("gross", gross)):
            views[k][x["symbol"]] = v
        m = {k: metrics(v) for k, v in (("price", p), ("total", total), ("gross", gross))}
        last12 = [y for d, y in divs if d > p.index[-1] - pd.Timedelta(days=365)]
        dist = fig.get("distribution")
        item = {
            "symbol": x["symbol"], "name": x["fund"].get("name") or x["name"], "yahoo": x["yahoo"], "ter": ter,
            "ter_source": ter_source, "first_price": x["close"].index[0].strftime("%Y-%m-%d"),
            "kind": kind, "fund": {k: x["fund"].get(k) for k in ("figures", "holdings", "branches", "countries", "issuer", "type")},
            "metrics": m, "yearly": {k: yearly(v) for k, v in (("price", p), ("total", total))},
            "dividends": {"count": len(divs), "yield_12m_pct": _r(sum(last12) * 100), "distribution": dist,
                          "total_effect_pct": _r((m["total"].get("total_pct") or 0) - (m["price"].get("total_pct") or 0))},
            "ter_effect_pct": _r((m["gross"].get("total_pct") or 0) - (m["total"].get("total_pct") or 0)),
        }
        first_own = x["close"].index[0]
        if first_own > want + pd.Timedelta(days=10):
            item["short_history"] = f"Kurse erst ab {first_own:%m/%Y} – der Vergleich beginnt deshalb erst dort."
        item["class"] = classify(item["name"], x["fund"] if kind == "fund" else None, kind)
        item["warnings"], item["avd"] = assess(item, m["total"])
        item["plan"] = {"total": savings_plan(total, monthly, ter, subsidy), "price": savings_plan(p, monthly, ter, subsidy)}
        items.append(item)

    dates = [d.strftime("%Y-%m-%d") for d in cal[(cal >= start) & (cal <= end)]]
    curves = {k: {s: [(_r(v.get(d) / v.iloc[0] * 100, 3) if d in v.index else None) for d in pd.DatetimeIndex(dates)]
                  for s, v in vs.items()} for k, vs in views.items()}
    corr = correlations(views["total"])
    note = None
    if start > want + pd.Timedelta(days=10):
        note = f"Gemeinsame Kurse erst ab {start:%d.%m.%Y} ({limiter['name']}) – alle Werte werden ab dort verglichen."
    ranking = sorted(items, key=lambda i: -i["avd"]["score"])
    return {
        "period": period, "start": start.strftime("%Y-%m-%d"), "end": end.strftime("%Y-%m-%d"), "note": note,
        "dates": dates, "curves": curves, "items": items, "errors": errors, "correlation": corr,
        "pair_warnings": pair_warnings(items, corr), "monthly": monthly, "subsidy": subsidy,
        "avd_subsidy_year": round(avd_subsidy(monthly * 12), 2),
        "ranking": [{"symbol": i["symbol"], "name": i["name"], **i["avd"]} for i in ranking],
    }


def _r(v, digits: int = 2):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return round(f, digits) if math.isfinite(f) else None
