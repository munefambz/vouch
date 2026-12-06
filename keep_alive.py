"""Keep Vouch's free Render service awake by pinging its health endpoint.

Render puts free web services to sleep after inactivity. Run this on any always-on
machine (or the scheduled job) and it will make a lightweight request every 10
minutes, which is enough to keep the app warm.

Usage:
    python keep_alive.py            # run forever
    python keep_alive.py --once     # single check, useful for tests/cron

Environment overrides:
    VOUCH_HEALTH_URL, VOUCH_FALLBACK_URL, VOUCH_KEEP_ALIVE_MINUTES
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

PRIMARY = os.getenv("VOUCH_HEALTH_URL", "https://vouch.2030.co.zw/api/health")
FALLBACK = os.getenv("VOUCH_FALLBACK_URL", "https://vouch-2gqv.onrender.com/api/health")
INTERVAL_MINUTES = int(os.getenv("VOUCH_KEEP_ALIVE_MINUTES", "10"))
TIMEOUT = 45  # free Render services can take ~30s to wake from sleep
USER_AGENT = "VouchKeepAlive/1.0"


def ping(url: str) -> tuple[int | None, str]:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.status, response.read(200).decode("utf-8", errors="ignore")
    except Exception as exc:  # network/DNS/timeout — never crash the loop
        return None, f"{type(exc).__name__}: {exc}"


def check_once() -> tuple[bool, str]:
    status, detail = ping(PRIMARY)
    if status == 200:
        return True, f"{PRIMARY} -> {status}"
    # The custom domain can occasionally be slower to wake than the Render URL.
    fallback_status, fallback_detail = ping(FALLBACK)
    if fallback_status == 200:
        return True, f"{FALLBACK} -> {fallback_status}"
    return False, f"{PRIMARY}: {detail} | {FALLBACK}: {fallback_detail}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="send one ping and exit")
    args = parser.parse_args()

    if args.once:
        ok, message = check_once()
        print(f"{'OK' if ok else 'FAILED'} {message}")
        return 0 if ok else 1

    print(f"Vouch keep-alive started: {PRIMARY} every {INTERVAL_MINUTES} min")
    try:
        while True:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            ok, message = check_once()
            print(f"[{stamp}] {'OK' if ok else 'FAILED'} {message}", flush=True)
            if not ok:
                # One quick retry before waiting for the next interval.
                time.sleep(30)
                ok, message = check_once()
                print(f"[{stamp}] retry {'OK' if ok else 'FAILED'} {message}", flush=True)
            time.sleep(INTERVAL_MINUTES * 60)
    except KeyboardInterrupt:
        print("\nKeep-alive stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
