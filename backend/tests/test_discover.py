import numpy as np
import pandas as pd
import pytest

from app import discover, market, marketstore


@pytest.fixture
def fake(monkeypatch, tmp_path):
    marketstore.open_store(tmp_path / "m.db")
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=260)

    def df(close, vol=None):
        return pd.DataFrame({"open": close, "high": close, "low": close, "close": close,
                             "volume": vol if vol is not None else np.full(len(close), 1000.0)}, index=idx)

    rocket = np.r_[np.full(230, 10.0), np.linspace(10, 24, 30)]           # +68 % in 20 Tagen, neues Hoch
    vol = np.r_[np.full(255, 1000.0), np.full(5, 4000.0)]                  # Volumen 4×
    flat = np.full(260, 50.0)
    penny = np.r_[np.full(250, 2.2), np.linspace(2.2, 2.15, 10)]
    data = {"RKT": df(rocket, vol), "FLAT": df(flat), "MEME": df(penny)}
    monkeypatch.setattr(market, "get_history", lambda s, *a, **k: data[s] if s in data else (_ for _ in ()).throw(market.MarketDataError("x")))
    monkeypatch.setattr(market, "cached_info", lambda s: {"name": {"RKT": "Rocket Inc", "MEME": "Meme Corp"}.get(s, s), "currency": "USD"})
    monkeypatch.setattr(discover, "_scan_universe", lambda: ["RKT", "FLAT"])
    monkeypatch.setattr(discover, "apewisdom", lambda: [{"ticker": "MEME", "name": "Meme Corp", "mentions": 900, "mentions_before": 150, "rank": 1}])
    monkeypatch.setattr(discover, "stocktwits_trending", lambda: [{"ticker": "MEME", "name": "Meme Corp", "rank": 2}])
    monkeypatch.setattr(discover, "yahoo_trending", lambda region: [])
    monkeypatch.setattr(discover, "_verdict", lambda s, p: {"action": "Halten / beobachten", "score": 0.1, "reasons": []})
    monkeypatch.setattr(discover, "_headline", lambda n, s: None)
    yield
    marketstore.close_store()


def test_finds_buzz_and_price_movers_with_reasons_and_risks(fake):
    r = discover.compute()
    syms = [i["symbol"] for i in r["items"]]
    assert "RKT" in syms and "MEME" in syms and "FLAT" not in syms
    rkt = next(i for i in r["items"] if i["symbol"] == "RKT")
    assert rkt["new_high"] and any("52-Wochen-Hoch" in x for x in rkt["reasons"])
    assert any("Handelsvolumen" in x for x in rkt["reasons"])
    assert any("stark gelaufen" in x for x in rkt["risks"])
    meme = next(i for i in r["items"] if i["symbol"] == "MEME")
    assert any("Reddit: 900" in x and "+500 %" in x for x in meme["reasons"])
    assert any("unter 5" in x for x in meme["risks"])
    assert any("viel Gerede" in x for x in meme["risks"])
    assert r["sources"]["Reddit (ApeWisdom)"] is True


def test_get_caches(fake):
    first = discover.get(budget=5)
    assert first["items"]
    assert discover.get(budget=0.2)["generated_at"] == first["generated_at"]
