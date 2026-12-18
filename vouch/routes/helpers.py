"""Shared route helpers: access control and business-level isolation."""
from __future__ import annotations

from datetime import datetime
from functools import wraps

from flask import abort, flash, g, redirect, url_for
from flask_login import current_user

from ..extensions import db
from ..models import Business, BusinessMember


def current_business() -> Business | None:
    if not current_user.is_authenticated:
        return None
    if hasattr(g, "vouch_business"):
        return g.vouch_business
    member = db.session.query(BusinessMember).filter_by(user_id=current_user.id).order_by(
        BusinessMember.id
    ).first()
    g.vouch_business = db.session.get(Business, member.business_id) if member else None
    return g.vouch_business


def business_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login", next=__import__("flask").request.full_path))
        business = current_business()
        if business is None:
            flash("Create a business profile first.", "info")
            return redirect(url_for("business.onboarding"))
        return fn(*args, **kwargs)

    return wrapped


def admin_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("admin.login"))
        if current_user.role != "admin":
            abort(403)
        return fn(*args, **kwargs)

    return wrapped


def parse_date(value: str, with_time: bool = False) -> datetime | None:
    value = (value or "").strip()
    if not value:
        return None
    formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"]
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def split_list(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]
