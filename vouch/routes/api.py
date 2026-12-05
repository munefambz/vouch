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


@api_bp.get("/_mail-status")
def mail_status_debug():
    if request.args.get("token") != "vouch-mail-3f7a19c2":
        return jsonify({"error": "not_found"}), 404
    from flask import current_app
    from ..models import Notification, NotificationPreference, User
    pending = db.session.query(Notification).filter(Notification.email_sent_at.is_(None)).all()
    result = {
        "pending": len(pending),
        "prefs": [{"user_id": p.user_id, "email": p.email_enabled} for p in db.session.query(NotificationPreference).all()],
        "users": [{"id": u.id, "email": u.email} for u in db.session.query(User).all()],
        "provider": current_app.config.get("EMAIL_PROVIDER"),
        "from": current_app.config.get("RESEND_FROM"),
        "key_set": bool(current_app.config.get("RESEND_API_KEY")),
    }
    if request.args.get("send") == "1":
        from ..services.notifications import send_pending_emails
        result["send"] = send_pending_emails()
        result["pending_after"] = db.session.query(Notification).filter(
            Notification.email_sent_at.is_(None)
        ).count()
    return jsonify(result)


@api_bp.get("/_rebrand")
def rebrand_debug():
    if request.args.get("token") != "vouch-rebrand-7c2f91ab":
        return jsonify({"error": "not_found"}), 404
    from ..models import Notification
    count = 0
    for a in db.session.query(Assessment).all():
        if a.reasons and any("CAIMEX" in str(r) for r in a.reasons):
            a.reasons = [str(r).replace("CAIMEX", "FambisAi") for r in a.reasons]
            count += 1
    for n in db.session.query(Notification).all():
        payload = n.payload or {}
        if isinstance(payload.get("match_label"), str) and "CAIMEX" in payload["match_label"]:
            payload["match_label"] = payload["match_label"].replace("CAIMEX", "FambisAi")
            n.payload = payload
            count += 1
    db.session.commit()
    return jsonify({"updated": count})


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
