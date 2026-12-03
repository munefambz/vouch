"""Notification delivery: in-app first, email when configured.

SMS/WhatsApp are deliberately not claimed — no such integration exists here.
"""
from __future__ import annotations

import smtplib
from datetime import timedelta
from email.message import EmailMessage

from flask import current_app, url_for

from ..extensions import db
from ..models import (
    Assessment, BusinessDocument, Notification, NotificationPreference, Tender,
    User, utcnow,
)


def _prefs(user_id: int) -> NotificationPreference:
    prefs = db.session.query(NotificationPreference).filter_by(user_id=user_id).first()
    if prefs is None:
        prefs = NotificationPreference(user_id=user_id)
        db.session.add(prefs)
        db.session.commit()
    return prefs


def create_notification(*, user_id: int, business_id: int, tender: Tender,
                        assessment: Assessment, kind: str = "new_opportunity") -> Notification | None:
    prefs = _prefs(user_id)
    if not prefs.in_app_enabled and not prefs.email_enabled:
        return None
    if not prefs.new_opportunity:
        return None
    order = ["strong", "potential", "low", "not_eligible"]
    if order.index(assessment.category) > order.index(prefs.min_match_category):
        return None
    closing = tender.closing_date.strftime("%d %b %Y") if tender.closing_date else "not stated"
    dedupe = f"{user_id}:{tender.id}:{assessment.category}:{closing}"
    existing = db.session.query(Notification).filter_by(dedupe_key=dedupe).first()
    if existing:
        return existing

    payload = {
        "tender_id": tender.id,
        "assessment_id": assessment.id,
        "closing_date": closing,
        "match_category": assessment.category,
        "match_label": assessment.business_relevance,
        "why": (assessment.reasons or [])[:3],
        "satisfied": [s.get("detail") for s in (assessment.satisfied or [])][:3],
        "missing": [m.get("detail") for m in (assessment.missing or [])][:3],
        "next_action": (assessment.recommended_actions or ["Open the opportunity"])[0],
        "entity": tender.procuring_entity,
    }
    note = Notification(
        user_id=user_id,
        business_id=business_id,
        tender_id=tender.id,
        assessment_id=assessment.id,
        kind=kind,
        title=f"{assessment.category.replace('_', ' ').title()} match: {tender.title[:120]}",
        payload=payload,
        dedupe_key=dedupe,
    )
    db.session.add(note)
    db.session.commit()
    return note


def _send_email(to: str, subject: str, body: str) -> bool:
    cfg = current_app.config
    if not cfg.get("SMTP_HOST") or not to:
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["SMTP_FROM"]
    msg["To"] = to
    msg.set_content(body)
    try:
        with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as server:
            if cfg.get("SMTP_USER"):
                server.starttls()
                server.login(cfg["SMTP_USER"], cfg.get("SMTP_PASSWORD", ""))
            server.send_message(msg)
        return True
    except Exception:
        return False


def send_pending_emails(limit: int = 20) -> tuple[int, int]:
    sent = failed = 0
    notes = db.session.query(Notification).filter(
        Notification.email_sent_at.is_(None)
    ).order_by(Notification.id).limit(limit).all()
    for note in notes:
        user = db.session.get(User, note.user_id)
        prefs = _prefs(note.user_id)
        if not user or not prefs.email_enabled:
            note.email_sent_at = utcnow()
            continue
        tender = db.session.get(Tender, note.tender_id) if note.tender_id else None
        payload = note.payload or {}
        link = ""
        if tender:
            with current_app.test_request_context():
                link = url_for("tenders.detail", tender_id=tender.id, _external=True)
        body = (
            f"{note.title}\n\n"
            f"Procuring entity: {payload.get('entity', 'not stated')}\n"
            f"Closing date: {payload.get('closing_date', 'not stated')}\n"
            f"Match: {payload.get('match_category')} (relevance {payload.get('match_label')}%)\n\n"
            "Why it matches:\n" + "\n".join(f"- {r}" for r in payload.get("why", [])) + "\n\n"
            "Requirements already satisfied:\n" + "\n".join(f"- {r}" for r in payload.get("satisfied", [])) + "\n\n"
            "Missing or unverified documents:\n" + "\n".join(f"- {r}" for r in payload.get("missing", [])) + "\n\n"
            f"Recommended next action: {payload.get('next_action', '')}\n\n"
            f"Open the opportunity: {link}\n\n"
            "This is an AI-assisted assessment, not an official procurement decision.\n"
            "You are receiving this because of your Vouch notification preferences."
        )
        if _send_email(user.email, note.title, body):
            note.email_sent_at = utcnow()
            sent += 1
        else:
            failed += 1
    db.session.commit()
    return sent, failed


def send_expiry_reminders() -> int:
    soon = utcnow() + timedelta(days=30)
    docs = db.session.query(BusinessDocument).filter(
        BusinessDocument.expiry_date.isnot(None),
        BusinessDocument.expiry_date <= soon,
        BusinessDocument.expiry_date >= utcnow(),
    ).all()
    count = 0
    for doc in docs:
        for member in doc.business.members:
            dedupe = f"expiry:{doc.id}:{member.user_id}:{doc.expiry_date.date()}"
            if db.session.query(Notification).filter_by(dedupe_key=dedupe).first():
                continue
            db.session.add(Notification(
                user_id=member.user_id,
                business_id=doc.business_id,
                kind="expiry_reminder",
                title=f"Document expiring: {doc.name}",
                payload={"document_id": doc.id, "expiry": doc.expiry_date.strftime("%d %b %Y")},
                dedupe_key=dedupe,
            ))
            count += 1
    db.session.commit()
    return count
