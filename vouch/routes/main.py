"""Public landing page and authenticated overview."""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta

from flask import Blueprint, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..i18n import SUPPORTED_LANGS
from ..models import (
    Assessment, BidWorkspace, BusinessDocument, Notification, Tender, utcnow,
)
from .helpers import business_required, current_business

main_bp = Blueprint("main", __name__)


@main_bp.route("/lang/<code>")
def set_language(code: str):
    if code in SUPPORTED_LANGS:
        session["lang"] = code
    ref = request.referrer or ""
    if ref.startswith(request.host_url):
        return redirect(ref)
    return redirect(url_for("main.overview" if current_user.is_authenticated else "main.index"))


@main_bp.route("/")
def index():
    if current_user.is_authenticated and current_business():
        return redirect(url_for("main.overview"))
    return render_template("main/index.html")


def _calendar_data(year: int, month: int, closing: dict[int, list[Tender]]) -> dict:
    today = date.today()
    weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)
    cells = []
    for week in weeks:
        row = []
        for day in week:
            row.append({
                "day": day,
                "current": day != 0,
                "today": day == today.day and year == today.year and month == today.month,
                "closings": closing.get(day, []),
            })
        cells.append(row)
    prev_month = date(year, month, 1) - timedelta(days=1)
    next_month = date(year, month, 28) + timedelta(days=4)
    return {
        "month_name": date(year, month, 1).strftime("%B %Y"),
        "cells": cells,
        "prev": f"{prev_month.year}-{prev_month.month:02d}",
        "next": f"{next_month.year}-{next_month.month:02d}",
    }


@main_bp.route("/overview")
@login_required
@business_required
def overview():
    business = current_business()
    assessments = db.session.query(Assessment).filter_by(
        business_id=business.id, is_current=True
    ).order_by(Assessment.created_at.desc()).all()
    amap = {a.tender_id: a for a in assessments}
    recent = db.session.query(Tender).order_by(Tender.created_at.desc()).limit(6).all()

    today = date.today()
    month_param = request.args.get("month", "")
    try:
        year, month = (int(p) for p in month_param.split("-"))
    except (ValueError, TypeError):
        year, month = today.year, today.month

    start = datetime(year, month, 1)
    end = (datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)) - timedelta(days=1)
    closing = defaultdict(list)
    for tender in db.session.query(Tender).filter(
        Tender.closing_date >= start, Tender.closing_date <= end
    ).all():
        closing[tender.closing_date.day].append(tender)

    docs = db.session.query(BusinessDocument).filter_by(business_id=business.id).all()
    verified_docs = sum(1 for d in docs if d.status_label == "Verified")
    unverified_docs = sum(1 for d in docs if d.status_label not in {"Verified", "Expired"})
    expiring_docs = [d for d in docs if d.status_label in {"Expiring soon", "Expired"}]
    workspaces = db.session.query(BidWorkspace).filter_by(business_id=business.id).all()
    week_ago = utcnow() - timedelta(days=7)
    new_tenders = db.session.query(Tender).filter(Tender.created_at >= week_ago).count()

    soon = utcnow() + timedelta(days=30)
    closing_soon = db.session.query(Tender).filter(
        Tender.closing_date.isnot(None),
        Tender.closing_date >= utcnow(),
        Tender.closing_date <= soon,
    ).order_by(Tender.closing_date).limit(4).all()

    quick = [
        {
            "icon": "briefcase",
            "title": t.title,
            "subtitle": f"Closing {t.closing_date.strftime('%d %b %Y')} · {t.procuring_entity}",
            "url": url_for("tenders.detail", tender_id=t.id),
        }
        for t in closing_soon
    ]
    quick += [
        {
            "icon": "shield",
            "title": d.name,
            "subtitle": f"{d.status_label} · {d.expiry_date.strftime('%d %b %Y') if d.expiry_date else 'no expiry'}",
            "url": url_for("documents.compliance"),
        }
        for d in expiring_docs[:3]
    ]
    if not quick:
        quick = [{
            "icon": "spark",
            "title": "Run your first assessment",
            "subtitle": "Open an opportunity and compare it with your business profile.",
            "url": url_for("tenders.opportunities"),
        }]

    prev_action = next(
        (a for a in assessments if a.category in {"strong", "potential"}),
        assessments[0] if assessments else None,
    )

    order = {"strong": 0, "potential": 1, "low": 2, "not_eligible": 3}
    ranked = sorted(assessments, key=lambda a: order.get(a.category, 4))[:3]
    if ranked:
        top_opportunities = [{"tender": a.tender, "assessment": a} for a in ranked]
    else:
        top_opportunities = [{"tender": t, "assessment": amap.get(t.id)} for t in recent[:3]]

    attention = []
    if unverified_docs:
        attention.append({
            "icon": "shield",
            "title": f"{unverified_docs} document{'s' if unverified_docs != 1 else ''} still unverified",
            "url": url_for("documents.list_documents", status="unverified"),
            "kind": "Documents",
        })
    for d in expiring_docs[:2]:
        attention.append({
            "icon": "clock",
            "title": f"{d.name} — {d.status_label.lower()}",
            "url": url_for("documents.compliance"),
            "kind": "Expiry",
        })
    if not attention:
        attention.append({
            "icon": "check",
            "title": "Your documents are in good order",
            "url": url_for("documents.compliance"),
            "kind": "All clear",
        })

    next_step = (
        (prev_action.recommended_actions or [None])[0]
        if prev_action and prev_action.recommended_actions
        else None
    )
    if not next_step:
        next_step = "Open an opportunity and run a AI assessment to see if it fits your business."

    return render_template(
        "main/overview.html",
        tender_count=db.session.query(Tender).count(),
        assessment_count=len(assessments),
        strong_count=sum(1 for a in assessments if a.category in {"strong", "potential"}),
        unread=db.session.query(Notification).filter_by(
            user_id=current_user.id, is_read=False
        ).count(),
        recent=recent,
        assessments=amap,
        verified_docs=verified_docs,
        unverified_docs=unverified_docs,
        total_docs=len(docs),
        new_tenders=new_tenders,
        active_bids=len(workspaces),
        closing_soon=closing_soon,
        quick=quick[:6],
        activity=assessments[:3],
        prev_action=prev_action,
        top_opportunities=top_opportunities,
        attention=attention,
        next_step=next_step,
        calendar_data=_calendar_data(year, month, closing),
    )
