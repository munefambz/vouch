"""Administration and operations monitoring."""
from __future__ import annotations

import time

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user
from werkzeug.security import check_password_hash

from ..ai.client import get_client
from ..extensions import db
from ..models import (
    AIUsageLog, Assessment, AuditLog, Business, SyncLog, Tender, TenderSource, User, utcnow,
)
from ..services.audit import audit
from ..services.tenders import import_manual_tender, sync_praz
from .auth import _clear_failures, _is_locked, _rate_key, _record_failure
from .helpers import admin_required, parse_date

admin_bp = Blueprint("admin", __name__, url_prefix="/muridzi")


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        if current_user.role == "admin":
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("main.overview"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        rkey = _rate_key("muridzi_login", email or "empty")
        if _is_locked(rkey):
            flash("Too many failed login attempts. Please wait 15 minutes.", "error")
            return render_template("admin/login.html"), 429

        user = db.session.query(User).filter_by(email=email).first()
        if user and user.is_active and user.role == "admin" and check_password_hash(user.password_hash, password):
            _clear_failures(rkey)
            if user.totp_enabled and user.totp_secret:
                session["pending_2fa_user_id"] = user.id
                session["pending_2fa_exp"] = time.time() + 300
                session["pending_2fa_next"] = url_for("admin.dashboard")
                return redirect(url_for("auth.two_factor"))
            login_user(user)
            user.last_login_at = utcnow()
            db.session.commit()
            audit("admin.login", "user", user.id, user_id=user.id)
            return redirect(url_for("admin.dashboard"))

        _record_failure(rkey)
        flash("Incorrect admin credentials.", "error")
    return render_template("admin/login.html")


@admin_bp.route("")
@admin_required
def dashboard():
    stats = {
        "businesses": db.session.query(Business).count(),
        "users": db.session.query(User).count(),
        "tenders": db.session.query(Tender).count(),
        "assessments": db.session.query(Assessment).count(),
        "ai_calls": db.session.query(AIUsageLog).count(),
        "failed_ai_calls": db.session.query(AIUsageLog).filter_by(status="error").count(),
    }
    source = db.session.query(TenderSource).filter_by(name="PRAZ e-GP public bulletin board").first()
    syncs = db.session.query(SyncLog).order_by(SyncLog.id.desc()).limit(8).all()
    recent = db.session.query(Tender).order_by(Tender.created_at.desc()).limit(8).all()
    status = get_client().status()
    return render_template("admin/dashboard.html", stats=stats, source=source,
                           syncs=syncs, recent=recent, caimex_status=status)


@admin_bp.route("/sync", methods=["POST"])
@admin_required
def sync_now():
    log = sync_praz(manual=True)
    if log.status == "success":
        flash(f"Synchronisation complete: {log.tenders_found} found, {log.tenders_new} new, "
              f"{log.tenders_updated} updated.", "success")
    else:
        flash(f"Synchronisation failed: {log.error[:250]}", "error")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/import", methods=["GET", "POST"])
@admin_required
def import_tender():
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        if not title:
            flash("A tender title is required.", "error")
        else:
            tender = import_manual_tender(
                title=title,
                reference=(request.form.get("reference") or "").strip(),
                procuring_entity=(request.form.get("procuring_entity") or "").strip(),
                closing_date=parse_date(request.form.get("closing_date")),
                publish_date=parse_date(request.form.get("publish_date")),
                description=(request.form.get("description") or "").strip(),
                source_url=(request.form.get("source_url") or "").strip(),
                file=request.files.get("file"),
                user_id=current_user.id,
            )
            flash(f"Tender imported (id {tender.id}). Run a AI analysis from the tender page.", "success")
            return redirect(url_for("tenders.detail", tender_id=tender.id))
    return render_template("admin/import.html")


@admin_bp.route("/logs")
@admin_required
def logs():
    ai = db.session.query(AIUsageLog).order_by(AIUsageLog.id.desc()).limit(60).all()
    syncs = db.session.query(SyncLog).order_by(SyncLog.id.desc()).limit(30).all()
    audits = db.session.query(AuditLog).order_by(AuditLog.id.desc()).limit(60).all()
    return render_template("admin/logs.html", ai=ai, syncs=syncs, audits=audits)


@admin_bp.route("/status")
@admin_required
def status():
    return render_template("admin/status.html", caimex_status=get_client().status(),
                           sources=db.session.query(TenderSource).all())
