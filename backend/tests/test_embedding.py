"""Einbetten in andere Seiten (z. B. Home Assistant) und gleitende Anmeldung."""

import time

import pytest

from app import settings_store
from app.config import settings
from app.security import create_token, read_token
from app.settings_store import SettingError
from test_api import _login, client  # noqa: F401  (Fixture)


def test_frame_policy_default_is_empty(client):  # noqa: F811
    r = client.get("/api/frame-policy")
    assert r.status_code == 204
    assert "x-th-frame-ancestors" not in r.headers


def test_frame_policy_lists_allowed_sites(client):  # noqa: F811
    settings.frame_ancestors = "https://ha.example.de"
    r = client.get("/api/frame-policy")
    assert r.headers["x-th-frame-ancestors"] == "'self' https://ha.example.de"


def test_frame_ancestors_validation():
    assert settings_store.coerce("frame_ancestors", "https://ha.example.de/, http://10.0.0.5:8123") == \
        "https://ha.example.de http://10.0.0.5:8123"
    assert settings_store.coerce("frame_ancestors", "") == ""
    with pytest.raises(SettingError):
        settings_store.coerce("frame_ancestors", "https://x; script-src *")


def test_fresh_token_gets_no_refresh(client):  # noqa: F811
    h = _login(client)
    r = client.get("/api/me", headers=h)
    assert r.status_code == 200
    assert "x-refresh-token" not in r.headers


def test_older_token_is_renewed(client):  # noqa: F811
    h = _login(client)
    uid = read_token(h["Authorization"][7:], settings.secret_key)["sub"]
    old = create_token(uid, 0, settings.secret_key, seconds=5 * 86400)
    r = client.get("/api/me", headers={"Authorization": f"Bearer {old}"})
    assert r.status_code == 200
    fresh = read_token(r.headers["x-refresh-token"], settings.secret_key)
    assert fresh["sub"] == uid and fresh["exp"] > time.time() + 29 * 86400
