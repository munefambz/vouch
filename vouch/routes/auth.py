"""Authentication routes."""
from __future__ import annotations

import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import User, utcnow
from ..services.audit import audit

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.overview"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        name = (request.form.get("full_name") or "").strip()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm") or ""
        errors = []
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            errors.append("Enter a valid email address.")
        if len(name) < 2:
            errors.append("Enter your full name.")
        if len(password) < 10:
            errors.append("Use a password of at least 10 characters.")
        if password != confirm:
            errors.append("Passwords do not match.")
        if db.session.query(User).filter_by(email=email).first():
            errors.append("An account with that email already exists.")
        if errors:
            for error in errors:
                flash(error, "error")
        else:
            user = User(
                email=email,
                full_name=name,
                password_hash=generate_password_hash(password, method="pbkdf2:sha256:260000"),
                role="user",
                created_at=utcnow(),
            )
            db.session.add(user)
            db.session.commit()
            audit("auth.register", "user", user.id, user_id=user.id)
            login_user(user)
            flash("Welcome to Vouch. Let's set up your business profile.", "success")
            return redirect(url_for("business.onboarding"))
    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.overview"))
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        user = db.session.query(User).filter_by(email=email).first()
        if user and user.is_active and check_password_hash(user.password_hash, password):
            login_user(user)
            user.last_login_at = utcnow()
            db.session.commit()
            audit("auth.login", "user", user.id, user_id=user.id)
            next_url = request.args.get("next", "")
            return redirect(next_url if next_url.startswith("/") else url_for("main.overview"))
        flash("Incorrect email or password.", "error")
    return render_template("auth/login.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    if current_user.is_authenticated:
        audit("auth.logout", "user", current_user.id)
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.index"))
