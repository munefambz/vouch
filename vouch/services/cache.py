"""Fast context & document-text cache (Redis when REDIS_URL is set, else thread-safe in-memory TTL)."""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

_lock = threading.Lock()
_mem: dict[str, tuple[float, Any]] = {}
_redis_client = None
_redis_checked = False


def _get_redis():
    global _redis_client, _redis_checked
    if _redis_checked:
        return _redis_client
    _redis_checked = True
    url = os.getenv("REDIS_URL", "").strip()
    if not url:
        return None
    try:
        import redis

        client = redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        client.ping()
        _redis_client = client
    except Exception:
        _redis_client = None
    return _redis_client


def cache_get(key: str) -> Any | None:
    r = _get_redis()
    if r is not None:
        try:
            raw = r.get(f"vouch:{key}")
            return json.loads(raw) if raw is not None else None
        except Exception:
            pass
    now = time.monotonic()
    with _lock:
        entry = _mem.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if expires_at < now:
            _mem.pop(key, None)
            return None
        return value


def cache_set(key: str, value: Any, ttl_seconds: int = 120) -> None:
    r = _get_redis()
    if r is not None:
        try:
            r.setex(f"vouch:{key}", ttl_seconds, json.dumps(value))
            return
        except Exception:
            pass
    with _lock:
        if len(_mem) > 500:
            now = time.monotonic()
            for k in [k for k, (exp, _) in _mem.items() if exp < now]:
                _mem.pop(k, None)
        _mem[key] = (time.monotonic() + ttl_seconds, value)


def cache_delete_prefix(prefix: str) -> None:
    r = _get_redis()
    if r is not None:
        try:
            keys = list(r.scan_iter(match=f"vouch:{prefix}*"))
            if keys:
                r.delete(*keys)
        except Exception:
            pass
    with _lock:
        for k in [k for k in _mem if k.startswith(prefix)]:
            _mem.pop(k, None)
