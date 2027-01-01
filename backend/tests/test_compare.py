import numpy as np
import pandas as pd
import pytest

from app import compare


def _series(n=800, drift=0.0003, seed=1, start=100):
    idx = pd.bdate_range("2023-01-02", periods=n)
    r = np.random.default_rng(seed).normal(drift, 0.01, n)
    return pd.Series(start * np.exp(np.cumsum(r)), index=idx)


def test_avd_subsidy_steps():
    assert compare.avd_subsidy(100) == 0
    assert compare.avd_subsidy(360) == 180
    assert compare.avd_subsidy(1000) == 180 + 640 * 0.25
    assert compare.avd_subsidy(1800) == 540
    assert compare.avd_subsidy(5000) == 540


def test_dividend_reinvest_and_gross():
    p = pd.Series(100.0, index=pd.bdate_range("2024-01-01", periods=300))
    f = compare.dividend_factors(p.index, [(p.index[100], 0.02), (p.index[200], 0.02), (p.index[250], 0.9)])
    assert f.iloc[99] == 1 and f.iloc[150] == pytest.approx(1.02) and f.iloc[-1] == pytest.approx(1.0404)  # 90 % ignoriert
    g = compare.gross_factor(p.index, 0.2)
    years = (p.index[-1] - p.index[0]).days / 365.25
    assert g.iloc[-1] == pytest.approx(1.002 ** years)


def test_metrics_basic():
    s = pd.Series([100, 110, 90, 120], index=pd.date_range("2024-01-01", periods=4, freq="90D"))
    s = s.reindex(pd.date_range("2024-01-01", s.index[-1], freq="D")).interpolate()
    m = compare.metrics(s)
    assert m["total_pct"] == 20.0
    assert m["max_dd_pct"] == pytest.approx(-18.18, abs=0.01)
    assert m["recovered"] is True


def test_savings_plan_flat_price_and_subsidy():
    s = pd.Series(50.0, index=pd.bdate_range("2024-01-01", "2024-12-31"))
    plan = compare.savings_plan(s, 150, ter_pct=0.2, subsidy=True)
    assert plan["months"] == 12 and plan["own"] == 1800
    assert plan["subsidy"] == pytest.approx(540)
    assert plan["end"] == pytest.approx(2340)
    assert 0 < plan["ter_cost"] < 5
    assert compare.savings_plan(s, 150, subsidy=False)["end"] == pytest.approx(1800)


def test_classify_and_warnings():
    assert compare.classify("Apple", None, "stock")["kind"] == "stock"
    assert compare.classify("Leverage Shares 3x Nvidia", {"figures": {}}, "fund")["kind"] == "lever"
    c = compare.classify("iShares Core MSCI World UCITS ETF", {"figures": {}}, "fund")
    assert c["kind"] == "etf" and c["hint"]["broad"]
    t = compare.classify("Xtrackers MSCI World Information Technology", {"figures": {}}, "fund")
    assert t["kind"] == "theme"
    sp = compare.classify("iShares Core S&P 500 UCITS ETF", {"figures": {}}, "fund")
    item = {"class": sp, "ter": 0.07, "fund": {"figures": {"volume": 9e10}, "holdings": [{"name": "Apple", "pct": 7}],
                                               "branches": [{"name": "Technologie", "pct": 36}]}}
    w, avd = compare.assess(item, {"max_dd_pct": -25})
    titles = " ".join(x["title"] for x in w)
    assert "Länder" in titles and "Branchenfokus" in titles and "Günstig" in titles
    world = {"class": c, "ter": 0.2, "fund": {"figures": {"volume": 9e10}}}
    w2, avd2 = compare.assess(world, {"max_dd_pct": -20})
    assert avd2["score"] > avd["score"] and avd2["verdict"] == "gut geeignet als Basis"
    pricey = {"class": c, "ter": 1.4, "fund": {"figures": {}}}
    assert any(x["level"] == "bad" for x in compare.assess(pricey, {})[0])


def test_compare_end_to_end(monkeypatch):
    world, sp, stock = _series(seed=1), _series(seed=2), _series(seed=3, drift=0.0006)
    young = pd.Series(_series(n=300, seed=4).values, index=world.index[-300:])
    data = {
        "A": {"close": world, "fund": {"kind": "fund", "name": "MSCI World Acc", "figures": {"ter": 0.2, "volume": 5e10}}, "divs": []},
        "B": {"close": sp, "fund": {"kind": "fund", "name": "FTSE All-World Dist", "figures": {"ter": 0.22}},
              "divs": [(d, 0.004) for d in sp.index[60::63]]},
        "C": {"close": stock, "fund": {"kind": "stock", "name": "Apple"}, "divs": []},
        "D": {"close": young, "fund": {"kind": "fund", "name": "Young ETF", "figures": {"ter": 0.3}}, "divs": []},
    }
    monkeypatch.setattr(compare, "_load", lambda s, p: {"symbol": s, "name": data[s]["fund"]["name"], "yahoo": None,
                                                          "currency": "EUR", **data[s]})
    out = compare.compare(["A", "B", "C"], "2y", 150, True)
    assert [i["symbol"] for i in out["items"]] == ["A", "B", "C"]
    assert len(out["dates"]) == len(out["curves"]["total"]["A"]) and out["curves"]["total"]["A"][0] == 100
    b = next(i for i in out["items"] if i["symbol"] == "B")
    assert b["dividends"]["count"] >= 6 and b["dividends"]["total_effect_pct"] > 0
    assert b["metrics"]["gross"]["total_pct"] > b["metrics"]["total"]["total_pct"] > b["metrics"]["price"]["total_pct"]
    assert b["ter_effect_pct"] > 0
    assert out["ranking"][-1]["symbol"] == "C"  # Einzelaktie ganz hinten
    assert out["avd_subsidy_year"] == 540
    assert out["correlation"]["A"]["A"] == 1.0
    # junger Wert begrenzt den gemeinsamen Zeitraum
    out2 = compare.compare(["A", "D"], "5y")
    assert out2["note"] and "Young" in out2["note"]
    assert any("Kurze Kurshistorie" == w["title"] for w in next(i for i in out2["items"] if i["symbol"] == "D")["warnings"])


def test_distribution_from_name():
    assert compare._distribution_from_name("iShares Core MSCI World UCITS ETF USD (Acc)") == "thesaurierend"
    assert compare._distribution_from_name("Xtrackers MSCI World 1C") == "thesaurierend"
    assert compare._distribution_from_name("Vanguard FTSE All-World UCITS ETF (USD) Distributing") == "ausschüttend"
