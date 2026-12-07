"""Tests for multilingual UI (en/sn/nd) and chat context caching."""
from __future__ import annotations

from vouch.services.cache import cache_delete_prefix, cache_get, cache_set


def test_language_switching_en_sn_nd(demo_client):
    # Switch to ChiShona
    r_sn = demo_client.get("/lang/sn", follow_redirects=True)
    assert r_sn.status_code == 200
    assert "Pfupiso yeMatenda".encode() in r_sn.data
    assert "Matenda".encode() in r_sn.data

    # Switch to IsiNdebele
    r_nd = demo_client.get("/lang/nd", follow_redirects=True)
    assert r_nd.status_code == 200
    assert "Isifinyezo saMathenda".encode() in r_nd.data
    assert "Amathenda".encode() in r_nd.data

    # Switch back to English
    r_en = demo_client.get("/lang/en", follow_redirects=True)
    assert r_en.status_code == 200
    assert b"Procurement Overview" in r_en.data


def test_ttl_cache_set_get_and_invalidate():
    cache_set("ctx:99:1", {"context": "hello", "sources": ["s1"]}, ttl_seconds=60)
    assert cache_get("ctx:99:1") == {"context": "hello", "sources": ["s1"]}
    cache_delete_prefix("ctx:99:")
    assert cache_get("ctx:99:1") is None
