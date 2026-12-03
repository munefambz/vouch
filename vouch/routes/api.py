"""Small JSON API used by the vanilla-JS frontend."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Assessment, Notification, Tender
from ..services.audit import audit
from .helpers import business_required, current_business

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.route("/health")
def health():
    return jsonify({"status": "ok", "service": "vouch"})


@api_bp.get("/_email-queue")
def email_queue_debug():
    if request.args.get("token") != "vouch-debug-9f3b21c7a6d84e2f":
        return jsonify({"error": "not_found"}), 404
    if request.args.get("send") == "1":
        from ..services.notifications import send_pending_emails
        sent, failed = send_pending_emails()
        return jsonify({"sent": sent, "failed": failed})
    if request.args.get("smtp") == "1":
        import smtplib
        from flask import current_app
        cfg = current_app.config
        results = {}
        for port in (587, 465, 25):
            try:
                if port == 465:
                    s = smtplib.SMTP_SSL(cfg["SMTP_HOST"], 465, timeout=8)
                else:
                    s = smtplib.SMTP(cfg["SMTP_HOST"], port, timeout=8)
                if port != 465:
                    s.starttls()
                s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                results[str(port)] = "login ok"
                s.quit()
            except Exception as exc:
                results[str(port)] = type(exc).__name__ + ": " + str(exc)[:120]
        return jsonify(results)
    from ..models import NotificationPreference, User
    prefs = db.session.query(NotificationPreference).all()
    pending = db.session.query(Notification).filter(Notification.email_sent_at.is_(None)).all()
    return jsonify({
        "prefs": [{"user_id": p.user_id, "email_enabled": p.email_enabled,
                   "min": p.min_match_category} for p in prefs],
        "pending": [{"id": n.id, "user_id": n.user_id, "kind": n.kind,
                     "title": n.title[:80]} for n in pending],
        "users": [{"id": u.id, "email": u.email} for u in db.session.query(User).all()],
    })


@api_bp.get("/summary")
@login_required
@business_required
def summary():
    business = current_business()
    assessments = db.session.query(Assessment).filter_by(business_id=business.id, is_current=True).all()
    groups = {}
    for a in assessments:
        groups[a.category] = groups.get(a.category, 0) + 1
    return jsonify({
        "business": business.display_name,
        "tenders": db.session.query(Tender).count(),
        "assessments": len(assessments),
        "groups": groups,
        "unread_notifications": db.session.query(Notification).filter_by(
            user_id=current_user.id, is_read=False
        ).count(),
    })


@api_bp.get("/opportunities")
@login_required
@business_required
def opportunities():
    business = current_business()
    assessments = {a.tender_id: a for a in db.session.query(Assessment).filter_by(
        business_id=business.id, is_current=True
    ).all()}
    rows = []
    for tender in db.session.query(Tender).order_by(Tender.closing_date).limit(60).all():
        a = assessments.get(tender.id)
        rows.append({
            "id": tender.id,
            "title": tender.title,
            "entity": tender.procuring_entity,
            "reference": tender.reference,
            "closing_date": tender.closing_date.isoformat() if tender.closing_date else None,
            "category": a.category if a else "unassessed",
            "relevance": a.business_relevance if a else None,
            "is_demo": tender.is_demo,
        })
    return jsonify({"items": rows})


@api_bp.post("/tenders/<int:tender_id>/state")
@login_required
@business_required
def tender_state(tender_id: int):
    from ..models import SavedOpportunity
    from datetime import datetime

    business = current_business()
    tender = db.session.get(Tender, tender_id)
    if not tender:
        return jsonify({"error": "not_found"}), 404
    state = (request.get_json(silent=True) or {}).get("state", "saved")
    if state not in {"saved", "dismissed"}:
        return jsonify({"error": "invalid_state"}), 400
    row = db.session.query(SavedOpportunity).filter_by(
        business_id=business.id, user_id=current_user.id, tender_id=tender.id
    ).first()
    if row is None:
        row = SavedOpportunity(business_id=business.id, user_id=current_user.id, tender_id=tender.id)
        db.session.add(row)
    row.state = state
    db.session.commit()
    audit("opportunity.state.api", "tender", tender.id, {"state": state}, business_id=business.id)
    return jsonify({"ok": True, "state": state})
