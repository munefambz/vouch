"""Bid workspace: requirement mapping, BOQ pricing, task tracking and Bid Pack export."""
from __future__ import annotations

import io
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from ..ai.matching import _document_category_for
from ..extensions import db
from ..models import (
    Assessment, BidTask, BidWorkspace, BoqItem, BusinessDocument, TenderRequirement, utcnow,
)
from ..services.audit import audit
from ..services.pricing import build_workspace_boq, compute_boq_totals
from .helpers import business_required, current_business

workspace_bp = Blueprint("workspace", __name__)


def _best_matching_doc(docs: list[BusinessDocument], text: str) -> BusinessDocument | None:
    """Auto-match a verified (or uploaded) BusinessDocument to a requirement/task."""
    cat_key = _document_category_for(text)
    if cat_key:
        candidates = [d for d in docs if d.category and d.category.key == cat_key]
        if candidates:
            verified = [d for d in candidates if d.status_label == "Verified"]
            return verified[0] if verified else candidates[0]
    low = (text or "").lower()
    for d in docs:
        name_words = [w for w in d.name.lower().split() if len(w) > 3]
        if name_words and sum(1 for w in name_words if w in low) >= 2:
            return d
    return None


def _get_or_create(tender_id: int) -> BidWorkspace:
    business = current_business()
    workspace = db.session.query(BidWorkspace).filter_by(
        business_id=business.id, tender_id=tender_id
    ).first()
    if workspace:
        return workspace
    workspace = BidWorkspace(
        business_id=business.id, tender_id=tender_id, owner_user_id=current_user.id,
        status="preparing",
    )
    db.session.add(workspace)
    db.session.flush()

    docs = db.session.query(BusinessDocument).filter_by(business_id=business.id).all()
    assessment = db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=tender_id, is_current=True
    ).first()
    if assessment:
        for missing in (assessment.missing or [])[:12]:
            cat = missing.get("category", "document").replace("_", " ")
            title = f"Obtain / verify: {cat}"
            matched = _best_matching_doc(docs, title + " " + missing.get("detail", ""))
            db.session.add(BidTask(
                workspace_id=workspace.id,
                title=title,
                description=missing.get("detail", ""),
                kind="document",
                document_id=matched.id if matched else None,
            ))
        for action in (assessment.recommended_actions or [])[:10]:
            db.session.add(BidTask(workspace_id=workspace.id, title=action[:300], kind="task"))
    requirements = db.session.query(TenderRequirement).filter(
        TenderRequirement.tender_id == tender_id,
        TenderRequirement.category.in_(["mandatory", "eligibility", "document"]),
    ).order_by(TenderRequirement.id).limit(50).all()
    for req in requirements:
        if not db.session.query(BidTask).filter_by(workspace_id=workspace.id,
                                                   requirement_id=req.id).first():
            matched = _best_matching_doc(docs, req.description)
            code_prefix = f"[{req.requirement_code}] " if req.requirement_code else ""
            page_suffix = f" (Page {req.page_number})" if req.page_number else ""
            db.session.add(BidTask(
                workspace_id=workspace.id,
                title=f"Confirm: {code_prefix}{req.description[:260]}",
                description=(req.evidence + page_suffix).strip(),
                kind="document" if req.category == "document" else "task",
                requirement_id=req.id,
                document_id=matched.id if matched else None,
            ))
    db.session.commit()
    audit("workspace.create", "workspace", workspace.id,
          {"tender_id": tender_id}, business_id=business.id)
    return workspace


@workspace_bp.route("/workspace")
@login_required
@business_required
def index():
    business = current_business()
    workspaces = db.session.query(BidWorkspace).filter_by(business_id=business.id).order_by(
        BidWorkspace.updated_at.desc()
    ).all()
    return render_template("workspace/index.html", workspaces=workspaces, business=business)


@workspace_bp.route("/workspace/<int:tender_id>")
@login_required
@business_required
def view(tender_id: int):
    workspace = _get_or_create(tender_id)
    business = current_business()
    docs = db.session.query(BusinessDocument).filter_by(business_id=business.id).order_by(
        BusinessDocument.name
    ).all()
    assessment = db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=tender_id, is_current=True
    ).first()
    boq_totals = compute_boq_totals(workspace)
    return render_template(
        "workspace/view.html",
        workspace=workspace,
        business=business,
        docs=docs,
        assessment=assessment,
        boq_totals=boq_totals,
    )


@workspace_bp.route("/workspace/<int:workspace_id>/task", methods=["POST"])
@login_required
@business_required
def add_task(workspace_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    if not workspace or workspace.business_id != current_business().id:
        abort(404)
    title = (request.form.get("title") or "").strip()
    if title:
        db.session.add(BidTask(
            workspace_id=workspace.id, title=title[:300],
            description=(request.form.get("description") or "").strip(),
            kind=request.form.get("kind", "task"),
        ))
        db.session.commit()
        audit("workspace.task.add", "workspace", workspace.id, business_id=workspace.business_id)
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/task/<int:task_id>/toggle", methods=["POST"])
@login_required
@business_required
def toggle_task(workspace_id: int, task_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    task = db.session.get(BidTask, task_id)
    if not workspace or not task or workspace.business_id != current_business().id or task.workspace_id != workspace.id:
        abort(404)
    task.status = "done" if task.status != "done" else "todo"
    task.completed_at = utcnow() if task.status == "done" else None
    db.session.commit()
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/task/<int:task_id>/map", methods=["POST"])
@login_required
@business_required
def map_document(workspace_id: int, task_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    task = db.session.get(BidTask, task_id)
    business = current_business()
    if not workspace or not task or workspace.business_id != business.id or task.workspace_id != workspace.id:
        abort(404)
    doc = db.session.get(BusinessDocument, int(request.form.get("document_id") or 0))
    if not doc or doc.business_id != business.id:
        abort(404)
    task.document_id = doc.id
    db.session.commit()
    flash(f"Mapped {doc.name} to this task.", "success")
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/notes", methods=["POST"])
@login_required
@business_required
def save_notes(workspace_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    if not workspace or workspace.business_id != current_business().id:
        abort(404)
    workspace.notes = (request.form.get("notes") or "")[:10000]
    workspace.important_dates = (request.form.get("important_dates") or "")[:4000]
    db.session.commit()
    flash("Workspace notes saved.", "success")
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/boq/upload", methods=["POST"])
@login_required
@business_required
def upload_boq(workspace_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    if not workspace or workspace.business_id != current_business().id:
        abort(404)

    cost_file = request.files.get("cost_sheet")
    boq_file = request.files.get("boq_blank")
    cost_csv = cost_file.read().decode("utf-8", errors="ignore") if cost_file and cost_file.filename else None
    boq_csv = boq_file.read().decode("utf-8", errors="ignore") if boq_file and boq_file.filename else None

    try:
        zig_rate = float(request.form.get("zig_usd_rate") or workspace.zig_usd_rate or 26.5)
    except ValueError:
        zig_rate = workspace.zig_usd_rate or 26.5
    try:
        workspace.contingency_pct = float(request.form.get("contingency_pct") or workspace.contingency_pct or 10.0)
    except ValueError:
        pass
    try:
        workspace.vat_pct = float(request.form.get("vat_pct") or workspace.vat_pct or 15.0)
    except ValueError:
        pass

    if not cost_csv and not boq_csv and not workspace.boq_items:
        flash("Upload a cost sheet CSV and/or blank BOQ CSV.", "error")
        return redirect(url_for("workspace.view", tender_id=workspace.tender_id))

    result = build_workspace_boq(
        workspace,
        cost_csv=cost_csv,
        boq_csv=boq_csv,
        zig_usd_rate=zig_rate,
    )
    audit("workspace.boq.build", "workspace", workspace.id, result, business_id=workspace.business_id)
    msg = f"BOQ priced: {result['items']} line items."
    if result["skipped_expired"]:
        msg += f" Skipped {len(result['skipped_expired'])} expired quote(s)."
    flash(msg, "success")
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/boq/<int:item_id>/edit", methods=["POST"])
@login_required
@business_required
def edit_boq_item(workspace_id: int, item_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    item = db.session.get(BoqItem, item_id)
    if not workspace or not item or workspace.business_id != current_business().id or item.workspace_id != workspace.id:
        abort(404)
    raw_rate = (request.form.get("unit_rate_usd") or "").strip()
    if not raw_rate:
        item.unit_rate_usd = None
        item.amount_usd = None
        item.is_missing_price = True
    else:
        try:
            rate = Decimal(raw_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            qty = Decimal(str(item.quantity or 0))
            amt = (qty * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            item.unit_rate_usd = float(rate)
            item.amount_usd = float(amt)
            item.is_missing_price = False
        except (InvalidOperation, ValueError):
            flash("Enter a valid numeric unit rate.", "error")
            return redirect(url_for("workspace.view", tender_id=workspace.tender_id))
    db.session.commit()
    flash(f"Updated rate for {item.item_no or item.description[:30]}.", "success")
    return redirect(url_for("workspace.view", tender_id=workspace.tender_id))


@workspace_bp.route("/workspace/<int:workspace_id>/report")
@login_required
@business_required
def report(workspace_id: int):
    workspace = db.session.get(BidWorkspace, workspace_id)
    if not workspace or workspace.business_id != current_business().id:
        abort(404)
    assessment = db.session.query(Assessment).filter_by(
        business_id=workspace.business_id, tender_id=workspace.tender_id, is_current=True
    ).first()
    requirements = db.session.query(TenderRequirement).filter_by(
        tender_id=workspace.tender_id
    ).order_by(TenderRequirement.category, TenderRequirement.id).all()
    boq_totals = compute_boq_totals(workspace)
    return render_template(
        "workspace/report.html",
        workspace=workspace,
        assessment=assessment,
        requirements=requirements,
        boq_totals=boq_totals,
        business=current_business(),
    )


@workspace_bp.route("/workspace/<int:workspace_id>/bid-pack.pdf")
@login_required
@business_required
def bid_pack_pdf(workspace_id: int):
    """Generate and download a complete Bid Pack PDF (Risks, Compliance + Proof, Priced BOQ)."""
    from fpdf import FPDF, XPos, YPos

    workspace = db.session.get(BidWorkspace, workspace_id)
    business = current_business()
    if not workspace or workspace.business_id != business.id:
        abort(404)
    assessment = db.session.query(Assessment).filter_by(
        business_id=workspace.business_id, tender_id=workspace.tender_id, is_current=True
    ).first()
    requirements = db.session.query(TenderRequirement).filter_by(
        tender_id=workspace.tender_id
    ).order_by(TenderRequirement.category, TenderRequirement.id).all()
    boq_totals = compute_boq_totals(workspace)

    def _safe(text: str) -> str:
        return (text or "").encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    def line(txt: str, h: float = 5.5):
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, h, _safe(txt), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def heading(txt: str):
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(pdf.epw, 8, _safe(txt), new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_font("Helvetica", "B", 17)
    line(f"VOUCH BID PACK — {business.display_name}", h=9)
    pdf.set_font("Helvetica", "", 10.5)
    line(f"Tender: {workspace.tender.title}", h=6)
    line(f"Reference: {workspace.tender.reference or workspace.tender.external_id}  |  Entity: {workspace.tender.procuring_entity}", h=6)
    closing = workspace.tender.closing_date.strftime("%d %b %Y %H:%M") if workspace.tender.closing_date else "Not stated"
    line(f"Closing: {closing}  |  Checklist Progress: {workspace.progress}%", h=6)
    pdf.ln(3)

    heading("1. Disqualification Risks & Missing Items")
    pdf.set_font("Helvetica", "", 10)
    if assessment:
        line(f"Fit Category: {assessment.category.upper()} | Relevance: {int(assessment.business_relevance)}% | Doc Readiness: {int(assessment.document_readiness)}%")
        for d in (assessment.disqualifiers or []):
            line(f"[RISK] {d.get('requirement', '')} — {d.get('reason', '')}")
        for m in (assessment.missing or []):
            line(f"[MISSING DOC] {m.get('category', '')}: {m.get('detail', '')}")
        if not assessment.disqualifiers and not assessment.missing:
            line("No critical disqualifiers detected.")
    else:
        line("No AI assessment run yet.")
    if boq_totals["unpriced_count"] > 0:
        line(f"[BOQ RISK] {boq_totals['unpriced_count']} BOQ line(s) are unpriced and must be filled before submission.")
    pdf.ln(3)

    heading("2. Compliance Checklist & Supporting Proof")
    pdf.set_font("Helvetica", "", 9.5)
    for t in workspace.tasks:
        proof = f"{t.document.name} ({t.document.status_label})" if t.document else "No document mapped"
        line(f"[{t.status.upper()}] {t.title}  |  Proof: {proof}", h=5)
    if not workspace.tasks:
        line("No checklist tasks recorded.", h=5)
    pdf.ln(3)

    if requirements:
        heading("3. Extracted Tender Requirements & Source Quotes")
        pdf.set_font("Helvetica", "", 9)
        for r in requirements[:45]:
            code = f"[{r.requirement_code}] " if r.requirement_code else ""
            pg = f" (p.{r.page_number})" if r.page_number else ""
            line(f"- ({r.category}) {code}{r.description[:260]}{pg}", h=4.5)
        pdf.ln(3)

    heading("4. Priced Bill of Quantities (USD, Excl. VAT)")
    pdf.set_font("Helvetica", "", 9)
    if workspace.boq_items:
        for it in workspace.boq_items:
            rate_s = f"${it.unit_rate_usd:,.2f}" if it.unit_rate_usd is not None else "UNPRICED"
            amt_s = f"${it.amount_usd:,.2f}" if it.amount_usd is not None else "UNPRICED"
            prov_s = " [Provisional]" if it.is_provisional else ""
            line(f"{it.item_no} | {it.description[:75]} | {it.quantity:g} {it.unit} x {rate_s} = {amt_s}{prov_s}", h=4.8)
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 10)
        line(f"Subtotal Measured: ${boq_totals['subtotal_measured']:,.2f}", h=6)
        line(f"Contingency ({boq_totals['contingency_pct']:g}%): ${boq_totals['contingency']:,.2f}", h=6)
        line(f"Provisional Sums: ${boq_totals['provisional_sums']:,.2f}", h=6)
        line(f"Total Excl. VAT: ${boq_totals['total_excl_vat']:,.2f}", h=6)
        line(f"VAT ({boq_totals['vat_pct']:g}%): ${boq_totals['vat']:,.2f}", h=6)
        line(f"TOTAL INCL. VAT (USD): ${boq_totals['total_incl_vat']:,.2f}", h=7)
    else:
        line("No BOQ uploaded yet.")

    buf = io.BytesIO(bytes(pdf.output()))
    buf.seek(0)
    filename = f"vouch_bid_pack_{workspace.tender_id}.pdf"
    return send_file(buf, mimetype="application/pdf", as_attachment=True, download_name=filename)
