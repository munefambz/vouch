"""In-app notifications and user notification preferences."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Notification, NotificationPreference
from ..services.notifications import _prefs
from .helpers import business_required, current_business

notifications_bp = Blueprint("notifications", __name__)


@notifications_bp.route("/notifications")
@login_required
@business_required
def inbox():
    notes = db.session.query(Notification).filter_by(user_id=current_user.id).order_by(
        Notification.is_read, Notification.created_at.desc()
    ).limit(200).all()
    return render_template("notifications/inbox.html", notes=notes, business=current_business())


@notifications_bp.route("/notifications/<int:note_id>/read", methods=["POST"])
@login_required
def mark_read(note_id: int):
    note = db.session.get(Notification, note_id)
    if not note or note.user_id != current_user.id:
        return redirect(url_for("notifications.inbox"))
    note.is_read = True
    db.session.commit()
    return redirect(note.payload.get("url", url_for("notifications.inbox")) if note.payload and note.payload.get("url") else url_for("notifications.inbox"))


@notifications_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def read_all():
    for note in db.session.query(Notification).filter_by(user_id=current_user.id, is_read=False).all():
        note.is_read = True
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.inbox"))


@notifications_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    prefs = _prefs(current_user.id)
    if request.method == "POST":
        prefs.in_app_enabled = bool(request.form.get("in_app_enabled"))
        prefs.email_enabled = bool(request.form.get("email_enabled"))
        prefs.new_opportunity = bool(request.form.get("new_opportunity"))
        prefs.deadline_reminder = bool(request.form.get("deadline_reminder"))
        level = request.form.get("min_match_category", "potential")
        prefs.min_match_category = level if level in {"strong", "potential", "low", "not_eligible"} else "potential"
        db.session.commit()
        flash("Notification preferences saved.", "success")
    return render_template("settings/index.html", prefs=prefs, user=current_user,
                           business=current_business())
