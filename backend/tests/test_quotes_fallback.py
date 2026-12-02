import pandas as pd
import pytest

from app import gettex, marketstore
from app import quotes_fallback as fb


class Resp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.ok = data, status, status < 400

    def json(self):
        return self._d


@pytest.fixture
def net(monkeypatch, tmp_path):
    marketstore.open_store(tmp_path / "m.db")
    fb._CACHE.clear()
    calls = []

    def get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        if "tradegate" in url:
            return Resp({"bid": "54,40", "ask": 54.6, "delta": "+0,85", "stueck": 112755, "last": "54,40",
                         "high": 54.58, "low": "53,84", "close": 53.94})
        if "search/main" in url:
            return Resp([{"id": 34373, "instrumentId": 34373, "displayname": "BAYER AG O.N.", "isin": "DE000BAY0017"}])
        if "dataForInstrument" in url and params["series"] == "history":
            t0 = int(pd.Timestamp("2026-11-02", tz="Europe/Berlin").timestamp() * 1000)
            return Resp({"series": {"history": {"data": [[t0 + i * 86400000, 50 + i] for i in range(20)]}}})
        if "dataForInstrument" in url:
            t0 = int(pd.Timestamp.now(tz="Europe/Berlin").normalize().timestamp() * 1000) + 9 * 3600000
            return Resp({"series": {"intraday": {"data": [[t0 + i * 60000, 54 + i / 100] for i in range(30)]}}})
        return Resp({}, 404)

    monkeypatch.setattr(fb.requests, "get", get)
    yield calls
    marketstore.close_store()


def test_german_numbers():
    assert fb.de_number("54,40") == 54.4 and fb.de_number("+5,80") == 5.8 and fb.de_number("1.234,5") == 1234.5
    assert fb.de_number("./.") is None and fb.de_number(202.15) == 202.15


def test_onvista_blocked_uses_tradegate_and_ls(net, monkeypatch):
    def blocked(*a, **k):
        raise gettex.GettexError("onvista bremst gerade", 429)

    for name in ("_ov_quote", "_ov_info", "_ov_history", "_ov_intraday", "_ov_search"):
        monkeypatch.setattr(gettex, name, blocked)
    sym = "DE000BAY0017.GTX"
    q = gettex.quote(sym)
    assert q["price"] == 54.4 and q["previous_close"] == 53.94 and q["source"] == "Tradegate"
    assert gettex.info(sym)["name"] == "Bayer Ag O.N."
    h = gettex.history(sym, "1y", "1d")
    assert len(h) >= 20 and h["close"].iloc[-1] == 54.4  # heutiger Tradegate-Kurs angehängt
    i = gettex.history(sym, "1d", "5m")
    assert len(i) >= 5
    assert gettex.search("Bayer")[0]["symbol"] == sym
    assert gettex.FALLBACK_STATE["active"]


def test_not_found_is_not_replaced(net, monkeypatch):
    monkeypatch.setattr(gettex, "_ov_quote", lambda s: (_ for _ in ()).throw(gettex.GettexError("nicht gefunden", 404)))
    with pytest.raises(gettex.GettexError):
        gettex.quote("XX0000000000.GTX")
    assert not any("tradegate" in c for c in net)
