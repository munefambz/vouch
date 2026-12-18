"""Administration and operations monitoring."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..ai.client import get_client
from ..extensions import db
from ..models import (
    AIUsageLog, Assessment, AuditLog, Business, SyncLog, Tender, TenderSource, User,
)
from ..services.audit import audit
from ..services.tenders import import_manual_tender, sync_praz
from .helpers import admin_required, parse_date

admin_bp = Blueprint("admin", __name__, url_prefix="/muridzi")


@admin_bp.route("")
@login_required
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
@login_required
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
@login_required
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
@login_required
@admin_required
def logs():
    ai = db.session.query(AIUsageLog).order_by(AIUsageLog.id.desc()).limit(60).all()
    syncs = db.session.query(SyncLog).order_by(SyncLog.id.desc()).limit(30).all()
    audits = db.session.query(AuditLog).order_by(AuditLog.id.desc()).limit(60).all()
    return render_template("admin/logs.html", ai=ai, syncs=syncs, audits=audits)


@admin_bp.route("/status")
@login_required
@admin_required
def status():
    return render_template("admin/status.html", caimex_status=get_client().status(),
                           sources=db.session.query(TenderSource).all())
