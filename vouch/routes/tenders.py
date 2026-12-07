"""Opportunity feed, tender analysis and assessment actions."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy import or_
from werkzeug.utils import secure_filename

from ..ai.client import CaimexError
from ..ai.extraction import analyse_tender
from ..ai.matching import assess_tender, assess_tenders, rerank_tenders
from ..extensions import db
from ..models import (
    Assessment, SavedOpportunity, Tender, TenderAnalysis, TenderRequirement, utcnow,
)
from ..services.audit import audit
from ..services.notifications import create_notification
from .helpers import business_required, current_business

tenders_bp = Blueprint("tenders", __name__)

MATCH_ORDER = ["strong", "potential", "low", "not_eligible", "unassessed"]


def _assessment_map(business_id: int) -> dict[int, Assessment]:
    rows = db.session.query(Assessment).filter_by(business_id=business_id, is_current=True).all()
    return {a.tender_id: a for a in rows}


def _saved_map(business_id: int, user_id: int) -> dict[int, str]:
    rows = db.session.query(SavedOpportunity).filter_by(business_id=business_id, user_id=user_id).all()
    return {r.tender_id: r.state for r in rows}


@tenders_bp.route("/opportunities")
@login_required
@business_required
def opportunities():
    business = current_business()
    assessments = _assessment_map(business.id)
    saved = _saved_map(business.id, current_user.id)

    query = db.session.query(Tender)
    status = request.args.get("status", "")
    match = request.args.get("match", "")
    entity = request.args.get("entity", "")
    closing = request.args.get("closing", "")
    search = request.args.get("q", "").strip()
    state = request.args.get("state", "")
    now = utcnow()

    if state == "open":
        query = query.filter(or_(Tender.closing_date.is_(None), Tender.closing_date >= now))
    elif state == "closed":
        query = query.filter(Tender.closing_date.isnot(None), Tender.closing_date < now)
    if status:
        query = query.filter(Tender.status.ilike(f"%{status}%"))
    if entity:
        query = query.filter(Tender.procuring_entity.ilike(f"%{entity}%"))
    if search:
        query = query.filter(Tender.title.ilike(f"%{search}%"))
    if closing in {"7", "14", "30"}:
        cutoff = utcnow() + timedelta(days=int(closing))
        query = query.filter(Tender.closing_date.isnot(None), Tender.closing_date <= cutoff)
    from sqlalchemy import case
    now = utcnow()
    tenders = query.order_by(
        case((Tender.closing_date < now, 1), else_=0),
        Tender.closing_date.asc().nullslast(),
    ).limit(120).all()

    ranked = {}
    if request.args.get("rank") == "1":
        ranked = rerank_tenders(business, tenders, user_id=current_user.id)
        tenders.sort(key=lambda t: ranked.get(t.id, 0), reverse=True)

    def match_key(t: Tender) -> str:
        a = assessments.get(t.id)
        return a.category if a else "unassessed"

    if match:
        tenders = [t for t in tenders if match_key(t) == match]
    if request.args.get("saved") == "1":
        tenders = [t for t in tenders if saved.get(t.id) == "saved"]
    if request.args.get("dismissed") == "1":
        tenders = [t for t in tenders if saved.get(t.id) == "dismissed"]
    else:
        tenders = [t for t in tenders if saved.get(t.id) != "dismissed"]

    tenders.sort(key=lambda t: (MATCH_ORDER.index(match_key(t)),
                                -(ranked.get(t.id, 0)),
                                t.closing_date or utcnow().replace(year=2099)))
    entities = sorted({t.procuring_entity for t in tenders if t.procuring_entity})[:50]
    grouped = []
    for category in MATCH_ORDER:
        items = [t for t in tenders if match_key(t) == category]
        if items:
            grouped.append((category, category.replace("_", " ").title(), items))
    return render_template(
        "tenders/opportunities.html",
        tenders=tenders, grouped=grouped, assessments=assessments, saved=saved, business=business,
        status_filter=status, match_filter=match, entity_filter=entity, closing_filter=closing,
        state_filter=state, now=now, search=search, entities=entities, ranked=ranked,
    )


@tenders_bp.route("/opportunities/refresh", methods=["POST"])
@login_required
@business_required
def refresh_matches():
    business = current_business()
    try:
        results = assess_tenders(
            business, db.session.query(Tender).order_by(Tender.id).all(),
            user_id=current_user.id,
            limit=int(current_app.config.get("AUTO_MATCH_LIMIT", 5)),
        )
        notified = 0
        for assessment in results:
            note = create_notification(
                user_id=current_user.id, business_id=business.id,
                tender=assessment.tender, assessment=assessment,
            )
            notified += bool(note)
        flash(f"Assessed {len(results)} new opportunities. {notified} notification(s) created.", "success")
    except CaimexError as exc:
        flash(f"AI assessment is unavailable: {exc}", "error")
    return redirect(url_for("tenders.opportunities"))


@tenders_bp.route("/tenders/<int:tender_id>")
@login_required
@business_required
def detail(tender_id: int):
    tender = db.session.get(Tender, tender_id)
    if tender is None:
        abort(404)
    business = current_business()
    analysis = db.session.query(TenderAnalysis).filter_by(tender_id=tender.id).order_by(
        TenderAnalysis.id.desc()
    ).first()
    assessment = db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=tender.id, is_current=True
    ).first()
    requirements = db.session.query(TenderRequirement).filter_by(tender_id=tender.id).order_by(
        TenderRequirement.category, TenderRequirement.id
    ).all()
    groups = {}
    for req in requirements:
        groups.setdefault(req.category, []).append(req)
    saved = db.session.query(SavedOpportunity).filter_by(
        business_id=business.id, user_id=current_user.id, tender_id=tender.id
    ).first()
    extraction = analysis.extracted if analysis and analysis.status == "complete" else None
    return render_template(
        "tenders/detail.html", tender=tender, analysis=analysis, extraction=extraction,
        assessment=assessment, groups=groups, business=business, saved=saved,
    )


@tenders_bp.route("/tenders/<int:tender_id>/analyse", methods=["POST"])
@login_required
@business_required
def analyse(tender_id: int):
    tender = db.session.get(Tender, tender_id)
    if tender is None:
        abort(404)
    try:
        analyse_tender(tender, user_id=current_user.id)
        flash("AI analysis complete. Extracted requirements are stored with evidence.", "success")
    except CaimexError as exc:
        flash(f"AI analysis failed: {exc}", "error")
    return redirect(url_for("tenders.detail", tender_id=tender.id))


@tenders_bp.route("/tenders/<int:tender_id>/assess", methods=["POST"])
@login_required
@business_required
def assess(tender_id: int):
    tender = db.session.get(Tender, tender_id)
    if tender is None:
        abort(404)
    business = current_business()
    try:
        result = assess_tender(business, tender, user_id=current_user.id, force=True)
        note = create_notification(user_id=current_user.id, business_id=business.id,
                                   tender=tender, assessment=result)
        flash("Assessment updated using your current business profile.", "success")
        if note:
            flash("A notification was added for this opportunity.", "info")
    except CaimexError as exc:
        flash(f"AI assessment failed: {exc}", "error")
    return redirect(url_for("tenders.detail", tender_id=tender.id))


@tenders_bp.route("/tenders/<int:tender_id>/state", methods=["POST"])
@login_required
@business_required
def opportunity_state(tender_id: int):
    tender = db.session.get(Tender, tender_id)
    if tender is None:
        abort(404)
    business = current_business()
    state = request.form.get("state", "saved")
    if state not in {"saved", "dismissed"}:
        state = "saved"
    row = db.session.query(SavedOpportunity).filter_by(
        business_id=business.id, user_id=current_user.id, tender_id=tender.id
    ).first()
    if row is None:
        row = SavedOpportunity(business_id=business.id, user_id=current_user.id, tender_id=tender.id)
        db.session.add(row)
    row.state = state
    db.session.commit()
    audit("opportunity.state", "tender", tender.id, {"state": state}, business_id=business.id)
    flash("Opportunity saved." if state == "saved" else "Opportunity dismissed.", "info")
    return redirect(request.form.get("next") or url_for("tenders.opportunities"))


@tenders_bp.route("/tenders/<int:tender_id>/document")
@login_required
@business_required
def tender_document(tender_id: int):
    tender = db.session.get(Tender, tender_id)
    if tender is None or not tender.document_path:
        abort(404)
    path = Path(tender.document_path)
    if not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True, download_name=secure_filename(tender.document_filename))


@tenders_bp.route("/opportunities/sync-praz", methods=["POST"])
@login_required
@business_required
def sync_live_praz():
    from ..services.tenders import sync_praz

    log = sync_praz()
    if log.status == "failed":
        flash(f"PRAZ sync failed: {log.error or 'portal unreachable'}", "error")
    else:
        flash(
            f"PRAZ sync complete: {log.tenders_found} found, {log.tenders_new} new, {log.tenders_updated} updated.",
            "success",
        )
    return redirect(url_for("tenders.opportunities"))


@tenders_bp.route("/opportunities/upload", methods=["GET", "POST"])
@login_required
@business_required
def upload_tender():
    """Allow any SME user to upload a tender PDF/DOCX/TXT and start building a bid."""
    from ..services.tenders import import_manual_tender
    from .helpers import parse_date

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        file = request.files.get("file")
        if not title and file and file.filename:
            title = Path(file.filename).stem.replace("_", " ").replace("-", " ").strip()[:200]
        if not title:
            flash("Enter a tender title or select a tender file.", "error")
            return render_template("tenders/upload.html")
        try:
            tender = import_manual_tender(
                title=title,
                reference=(request.form.get("reference") or "").strip(),
                procuring_entity=(request.form.get("procuring_entity") or "").strip(),
                closing_date=parse_date(request.form.get("closing_date")),
                publish_date=parse_date(request.form.get("publish_date")),
                description=(request.form.get("description") or "").strip(),
                source_url=(request.form.get("source_url") or "").strip(),
                file=file,
                user_id=current_user.id,
            )
            flash("Tender uploaded. Run AI analysis or open the Bid Workspace to build your bid.", "success")
            return redirect(url_for("tenders.detail", tender_id=tender.id))
        except Exception as exc:
            flash(f"Could not upload tender: {exc}", "error")
    return render_template("tenders/upload.html")
