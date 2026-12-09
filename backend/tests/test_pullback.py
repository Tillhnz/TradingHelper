"""Kaufsignale sollen im Aufwärtstrend eher nach Rücksetzern kommen als am Hoch (Signalstudie mit echten Kursen)."""
import numpy as np
import pandas as pd

from app import analysis


def _frame(closes):
    idx = pd.bdate_range("2022-01-03", periods=len(closes))
    c = np.asarray(closes, float)
    return pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c, "volume": 1e6}, index=idx)


def _trend(n=300):
    rng = np.random.default_rng(3)
    return list(100 * np.exp(np.cumsum(0.0015 + rng.normal(0, 0.008, n))))


def _sig(a, name):
    return next((s for s in a.signals if s.name == name), None)


def test_pullback_in_uptrend_is_a_chance():
    c = _trend()
    c += list(c[-1] * np.linspace(1, 0.9, 8))  # 10 % Rücksetzer
    a = analysis.analyze("X", _frame(c), analysis.Profile("medium", "balanced"), with_breakout=False)
    s = _sig(a, "Rücksetzer")
    assert s and s.score > 0 and "Einstiegschance" in s.text
    # kurzfristige Schwäche im Aufwärtstrend zählt nicht als Verkaufsgrund
    assert all(x.score >= 0 for x in a.signals if x.name in ("EMA 9/21", "MACD"))


def test_at_the_high_prefers_waiting():
    c = _trend()
    a = analysis.analyze("X", _frame(c), analysis.Profile("medium", "balanced"), with_breakout=False)
    s = _sig(a, "Rücksetzer")
    assert s and s.score < 0 and "nahe am Hoch" in s.text
    pull = _trend() + list(_trend()[-1] * np.linspace(1, 0.9, 8))
    b = analysis.analyze("X", _frame(pull), analysis.Profile("medium", "balanced"), with_breakout=False)
    assert analysis.recommend(b, None).combined > analysis.recommend(a, None).combined


def test_overextended():
    c = _trend(260) + list(_trend(260)[-1] * np.exp(np.cumsum(np.full(40, 0.012))))
    a = analysis.analyze("X", _frame(c), analysis.Profile("medium", "balanced"), with_breakout=False)
    assert _sig(a, "Überdehnt") is not None


def test_downtrend_weakness_still_counts():
    c = list(100 * np.exp(np.cumsum(-0.0015 + np.random.default_rng(5).normal(0, 0.008, 320))))
    a = analysis.analyze("X", _frame(c), analysis.Profile("medium", "balanced"), with_breakout=False)
    assert not any(s.name == "Rücksetzer" and s.score > 0 for s in a.signals)
