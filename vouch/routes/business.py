"""Business onboarding and persistent profile."""
from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Business, BusinessCapability, BusinessMember, BusinessPreference, BusinessSupplierCategory
from ..services.audit import audit
from .helpers import current_business, split_list

business_bp = Blueprint("business", __name__)

CAPABILITY_FIELDS = {
    "industries": "industry",
    "products": "product",
    "services": "service",
    "regions": "region",
    "experience": "experience",
    "specialisations": "specialisation",
    "projects": "project",
}


def _form_data() -> dict:
    return {field: (request.form.get(field) or "").strip() for field in [
        "registered_name", "trading_name", "registration_number", "business_type", "location",
        "year_established", "description", "website", "contact_email", "contact_phone",
        "industries", "products", "services", "regions", "experience", "specialisations",
        "projects", "category_codes", "tender_types", "sectors", "geographies", "capacity_notes",
    ]}


def _save_profile(business: Business, data: dict, complete: bool = True) -> None:
    for field in ["registered_name", "trading_name", "registration_number", "business_type",
                  "location", "year_established", "description", "website", "contact_email",
                  "contact_phone"]:
        setattr(business, field, data[field][:500] if field != "description" else data[field])
    business.onboarding_complete = business.onboarding_complete or complete

    db.session.query(BusinessCapability).filter_by(business_id=business.id).delete()
    for form_field, kind in CAPABILITY_FIELDS.items():
        for value in split_list(data.get(form_field, "")):
            db.session.add(BusinessCapability(
                business_id=business.id, kind=kind, value=value[:255]
            ))

    db.session.query(BusinessSupplierCategory).filter_by(business_id=business.id).delete()
    for raw in split_list(data.get("category_codes", "")):
        parts = raw.split("|", 1)
        code = parts[0].strip().upper()[:32]
        name = parts[1].strip()[:255] if len(parts) > 1 else ""
        if code:
            db.session.add(BusinessSupplierCategory(business_id=business.id, code=code, name=name))

    prefs = business.preferences
    if prefs is None:
        prefs = BusinessPreference(business_id=business.id)
        db.session.add(prefs)
    prefs.tender_types = data.get("tender_types", "")[:2000]
    prefs.sectors = data.get("sectors", "")[:2000]
    prefs.geographies = data.get("geographies", "")[:2000]
    prefs.capacity_notes = data.get("capacity_notes", "")[:4000]
    db.session.commit()


def _prefilled(business: Business | None) -> dict:
    if business is None:
        return {}
    data = {field: getattr(business, field, "") for field in [
        "registered_name", "trading_name", "registration_number", "business_type", "location",
        "year_established", "description", "website", "contact_email", "contact_phone",
    ]}
    for form_field, kind in CAPABILITY_FIELDS.items():
        data[form_field] = ", ".join(c.value for c in business.capabilities if c.kind == kind)
    data["category_codes"] = ", ".join(
        f"{c.code} | {c.name}".strip() for c in business.categories
    )
    prefs = business.preferences
    if prefs:
        for key in ["tender_types", "sectors", "geographies", "capacity_notes"]:
            data[key] = getattr(prefs, key)
    return data


def _validate_profile(data: dict) -> list[str]:
    errors = []
    if not data["registered_name"]:
        errors.append("Enter the registered business name.")
    if not data["business_type"]:
        errors.append("Select or specify your business type.")
    if len(data["description"]) < 10:
        errors.append("Enter a company description (at least 10 characters).")
    if not split_list(data.get("industries", "")):
        errors.append("Select or add at least one industry.")
    if not split_list(data.get("tender_types", "")):
        errors.append("Select or add at least one type of tender wanted.")
    if not split_list(data.get("sectors", "")):
        errors.append("Select or add at least one procuring sector of interest.")
    return errors


@business_bp.route("/onboarding", methods=["GET", "POST"])
@login_required
def onboarding():
    creating_new = request.args.get("new") == "1"
    business = None if creating_new else current_business()
    if request.method == "POST":
        data = _form_data()
        errors = _validate_profile(data)
        if errors:
            for err in errors:
                flash(err, "error")
            return render_template("business/onboarding.html", data=data, business=business)
        if business is None:
            business = Business(registered_name=data["registered_name"], is_demo=False)
            db.session.add(business)
            db.session.flush()
            db.session.add(BusinessMember(business_id=business.id, user_id=current_user.id, role="owner"))
        _save_profile(business, data)
        # Invalidate cached business for this request/session.
        from flask import g

        g.pop("vouch_business", None)
        audit("business.onboarded", "business", business.id, business_id=business.id)
        flash("Business profile saved. You can add documents whenever you are ready.", "success")
        return redirect(url_for("documents.list_documents"))
    return render_template("business/onboarding.html", data=_prefilled(business), business=business)


@business_bp.route("/business")
@login_required
def profile():
    business = current_business()
    if business is None:
        return redirect(url_for("business.onboarding"))
    return render_template("business/profile.html", business=business)


@business_bp.route("/business/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    business = current_business()
    if business is None:
        return redirect(url_for("business.onboarding"))
    if request.method == "POST":
        data = _form_data()
        errors = _validate_profile(data)
        if errors:
            for err in errors:
                flash(err, "error")
            return render_template("business/edit.html", business=business, data=data)
        _save_profile(business, data)
        audit("business.updated", "business", business.id, business_id=business.id)
        flash("Profile updated. Future assessments will use the new information.", "success")
        return redirect(url_for("business.profile"))
    return render_template("business/edit.html", business=business, data=_prefilled(business))
