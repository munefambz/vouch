"""Bid workspace: requirement mapping, task tracking and readiness report."""
from __future__ import annotations

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import (
    Assessment, BidTask, BidWorkspace, BusinessDocument, TenderRequirement, utcnow,
)
from ..services.audit import audit
from .helpers import business_required, current_business

workspace_bp = Blueprint("workspace", __name__)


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

    assessment = db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=tender_id, is_current=True
    ).first()
    if assessment:
        for missing in (assessment.missing or [])[:8]:
            db.session.add(BidTask(
                workspace_id=workspace.id,
                title=f"Obtain / verify: {missing.get('category', 'document').replace('_', ' ')}",
                description=missing.get("detail", ""),
                kind="document",
            ))
        for action in (assessment.recommended_actions or [])[:8]:
            db.session.add(BidTask(workspace_id=workspace.id, title=action[:300], kind="task"))
    requirements = db.session.query(TenderRequirement).filter_by(
        tender_id=tender_id, category="mandatory"
    ).order_by(TenderRequirement.id).limit(10).all()
    for req in requirements:
        if not db.session.query(BidTask).filter_by(workspace_id=workspace.id,
                                                   requirement_id=req.id).first():
            db.session.add(BidTask(
                workspace_id=workspace.id,
                title=f"Confirm: {req.description[:280]}",
                description=req.evidence,
                kind="task",
                requirement_id=req.id,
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
    return render_template("workspace/view.html", workspace=workspace, business=business,
                           docs=docs)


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
    ).order_by(TenderRequirement.category).all()
    return render_template("workspace/report.html", workspace=workspace,
                           assessment=assessment, requirements=requirements,
                           business=current_business())
