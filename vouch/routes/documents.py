"""Document centre with compliance statuses and expiry tracking."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint, abort, flash, redirect, render_template, request, send_file, url_for,
)
from flask_login import current_user, login_required
from werkzeug.utils import secure_filename

from ..ai.client import CaimexError
from ..ai.documents import extract_document_metadata, parse_expiry
from ..extensions import db
from ..models import BusinessDocument, BusinessMember, DocumentCategory, utcnow
from ..services.audit import audit
from ..services.files import UploadError, save_upload
from .helpers import business_required, current_business, parse_date

documents_bp = Blueprint("documents", __name__)


@documents_bp.route("/documents")
@login_required
@business_required
def list_documents():
    business = current_business()
    status = request.args.get("status", "")
    query = db.session.query(BusinessDocument).filter_by(business_id=business.id)
    if status == "expiring":
        soon = utcnow().replace(tzinfo=None)  # naive UTC
        from datetime import timedelta

        query = query.filter(BusinessDocument.expiry_date.isnot(None),
                             BusinessDocument.expiry_date <= soon + timedelta(days=30))
    elif status == "expired":
        query = query.filter(BusinessDocument.expiry_date < utcnow())
    elif status in {"verified", "unverified"}:
        query = query.filter_by(verification_status=status)
    docs = query.order_by(BusinessDocument.upload_date.desc()).all()
    categories = db.session.query(DocumentCategory).order_by(DocumentCategory.name).all()
    return render_template("documents/list.html", docs=docs, categories=categories,
                           filter_status=status, business=business)


@documents_bp.route("/compliance")
@login_required
@business_required
def compliance():
    """Compliance overview: document coverage, verification and expiry state."""
    from datetime import timedelta

    business = current_business()
    docs = db.session.query(BusinessDocument).filter_by(business_id=business.id).all()
    counts = {"verified": 0, "unverified": 0, "expiring": 0, "expired": 0}
    for doc in docs:
        if doc.status_label == "Verified":
            counts["verified"] += 1
        else:
            counts["unverified"] += 1
        if doc.status_label in {"Expiring soon", "Expired"}:
            counts["expiring" if doc.status_label == "Expiring soon" else "expired"] += 1
    categories = db.session.query(DocumentCategory).order_by(DocumentCategory.name).all()
    return render_template("documents/compliance.html", docs=docs, counts=counts,
                           categories=categories, business=business)


@documents_bp.route("/documents/upload", methods=["GET", "POST"])
@login_required
@business_required
def upload():
    business = current_business()
    categories = db.session.query(DocumentCategory).order_by(DocumentCategory.name).all()
    if request.method == "POST":
        try:
            saved = save_upload(request.files.get("file"), prefix="doc")
            category = db.session.get(DocumentCategory, int(request.form.get("category_id") or 0))
            doc = BusinessDocument(
                business_id=business.id,
                category_id=category.id if category else None,
                name=(request.form.get("name") or saved["original_filename"]).strip()[:255],
                notes=(request.form.get("notes") or "").strip(),
                expiry_date=parse_date(request.form.get("expiry_date")),
                verification_status="unverified",
                **saved,
            )
            db.session.add(doc)
            db.session.commit()
            audit("document.upload", "document", doc.id, business_id=business.id)
            flash("Document uploaded. It is unverified until an authorised user confirms it.", "success")
            next_url = request.form.get("next", "")
            if next_url.startswith("/"):
                return redirect(next_url)
            return redirect(url_for("documents.list_documents"))
        except (UploadError, ValueError) as exc:
            flash(str(exc), "error")
    selected_category_id = request.args.get("category_id", type=int)
    return render_template(
        "documents/upload.html",
        categories=categories,
        business=business,
        selected_category_id=selected_category_id,
    )


@documents_bp.route("/documents/<int:doc_id>/verify", methods=["POST"])
@login_required
@business_required
def verify(doc_id: int):
    business = current_business()
    is_owner = db.session.query(BusinessMember).filter_by(
        business_id=business.id, user_id=current_user.id, role="owner"
    ).first() is not None
    if current_user.role != "admin" and not is_owner:
        abort(403)
    doc = db.session.get(BusinessDocument, doc_id)
    if not doc or doc.business_id != business.id:
        abort(404)
    decision = request.form.get("decision", "verified")
    doc.verification_status = "verified" if decision == "verified" else "rejected"
    doc.verified_by = current_user.id
    doc.verified_at = utcnow()
    db.session.commit()
    audit("document.verification", "document", doc.id,
          {"decision": doc.verification_status}, business_id=doc.business_id)
    flash(f"Document marked {doc.verification_status}.", "success")
    return redirect(url_for("documents.list_documents"))


@documents_bp.route("/documents/<int:doc_id>/extract", methods=["POST"])
@login_required
@business_required
def extract(doc_id: int):
    doc = db.session.get(BusinessDocument, doc_id)
    if not doc or doc.business_id != current_business().id:
        abort(404)
    try:
        metadata = extract_document_metadata(doc, user_id=current_user.id)
        if metadata.get("_partial"):
            flash("No readable text in this file (it may be a scan). AI could not read it — "
                  "add the details manually from the document.", "info")
        else:
            flash(f"AI metadata extracted using {metadata.get('_model', 'AI')}. "
                  "This does not verify the document.", "success")
    except CaimexError as exc:
        flash(f"AI metadata extraction failed: {exc}", "error")
    return redirect(url_for("documents.list_documents"))


@documents_bp.route("/documents/<int:doc_id>/download")
@login_required
@business_required
def download(doc_id: int):
    doc = db.session.get(BusinessDocument, doc_id)
    if not doc or doc.business_id != current_business().id:
        abort(404)
    path = Path(doc.stored_path)
    if not path.is_file():
        abort(404)
    audit("document.download", "document", doc.id, business_id=doc.business_id)
    return send_file(path, as_attachment=True, download_name=secure_filename(doc.original_filename))


@documents_bp.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
@business_required
def delete(doc_id: int):
    doc = db.session.get(BusinessDocument, doc_id)
    if not doc or doc.business_id != current_business().id:
        abort(404)
    path = Path(doc.stored_path)
    db.session.delete(doc)
    db.session.commit()
    if path.is_file():
        try:
            path.unlink()
        except OSError:
            pass
    audit("document.delete", "document", doc.id, business_id=doc.business_id)
    flash("Document removed.", "info")
    return redirect(url_for("documents.list_documents"))
