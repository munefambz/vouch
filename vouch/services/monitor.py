"""Background scheduler for tender monitoring and notification delivery.

Runs in the Flask process independently of any browser session.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from ..extensions import db
from .notifications import notify_new_matches, send_expiry_reminders, send_pending_emails
from .tenders import sync_praz

_stop = threading.Event()
_thread: threading.Thread | None = None


def _digest_time(app):
    """Current time in the configured digest timezone (falls back to CAT)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(app.config.get("MATCH_DIGEST_TZ", "Africa/Harare")))
    except Exception:
        return datetime.now(timezone(timedelta(hours=2)))


def _digest_due(app, last_day) -> bool:
    if not app.config.get("MATCH_DIGEST_ENABLED", True):
        return True
    now = _digest_time(app)
    return now.hour == int(app.config.get("MATCH_DIGEST_HOUR", 8)) and last_day != now.date()


def _loop(app, interval_seconds: int) -> None:
    tick = 0
    last_digest_day = None
    # On a fresh database (e.g. first deploy), sync PRAZ immediately instead of waiting 15 minutes.
    with app.app_context():
        try:
            from flask import current_app
            from ..models import Tender

            if current_app.config.get("PRAZ_ENABLED") and db.session.query(Tender).count() == 0:
                sync_praz()
        except Exception as exc:
            app.logger.error("Initial PRAZ sync failed: %s", exc)
            db.session.rollback()

    while not _stop.wait(interval_seconds):
        tick += 1
        with app.app_context():
            try:
                from flask import current_app

                if current_app.config.get("PRAZ_ENABLED"):
                    sync_praz()
            except Exception as exc:
                app.logger.error("Background PRAZ sync failed: %s", exc)
                db.session.rollback()
            # PRAZ syncs often, but matching and emails are a daily digest so we do
            # not spend AI credits or fill inboxes on every sync tick.
            if _digest_due(app, last_digest_day):
                last_digest_day = _digest_time(app).date()
                try:
                    notify_new_matches()
                except Exception as exc:
                    app.logger.error("Background match notification failed: %s", exc)
                    db.session.rollback()
                try:
                    send_pending_emails()
                    send_expiry_reminders()
                except Exception as exc:
                    app.logger.error("Background notification delivery failed: %s", exc)
                    db.session.rollback()


def start_monitor(app) -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    interval = max(5, int(app.config.get("PRAZ_POLL_MINUTES", 15))) * 60
    _thread = threading.Thread(target=_loop, args=(app, interval), daemon=True,
                               name="vouch-monitor")
    _thread.start()
    app.logger.info("Vouch background monitor started (interval=%s minutes)", interval // 60)


def stop_monitor() -> None:
    _stop.set()


def monitor_status() -> dict:
    return {
        "running": bool(_thread and _thread.is_alive()),
        "interval_minutes": None,
    }
