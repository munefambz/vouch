"""Authentication routes with Google Authenticator (TOTP 2FA) and brute-force rate limiting."""
from __future__ import annotations

import base64
import io
import re
import time

import pyotp
import qrcode
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import User, utcnow
from ..services.audit import audit
from ..services.cache import cache_delete_prefix, cache_get, cache_set

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 900  # 15 minutes


def _rate_key(scope: str, ident: str) -> str:
    ip = (request.remote_addr or "unknown").strip()
    return f"rl:{scope}:{ip}:{ident}"


def _is_locked(key: str) -> bool:
    count = cache_get(key)
    return isinstance(count, int) and count >= MAX_LOGIN_ATTEMPTS


def _record_failure(key: str) -> None:
    count = cache_get(key)
    new_count = (count + 1) if isinstance(count, int) else 1
    cache_set(key, new_count, ttl_seconds=LOCKOUT_SECONDS)


def _clear_failures(key: str) -> None:
    cache_delete_prefix(key)


def _qr_data_uri(provisioning_uri: str) -> str:
    img = qrcode.make(provisioning_uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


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
        rkey = _rate_key("login", email or "empty")
        if _is_locked(rkey):
            flash("Too many failed login attempts. Please wait 15 minutes and try again.", "error")
            return render_template("auth/login.html"), 429

        user = db.session.query(User).filter_by(email=email).first()
        if user and user.is_active and check_password_hash(user.password_hash, password):
            _clear_failures(rkey)
            next_url = request.args.get("next", "")
            if user.totp_enabled and user.totp_secret:
                session["pending_2fa_user_id"] = user.id
                session["pending_2fa_exp"] = time.time() + 300
                session["pending_2fa_next"] = next_url if next_url.startswith("/") else ""
                return redirect(url_for("auth.two_factor"))

            login_user(user)
            user.last_login_at = utcnow()
            db.session.commit()
            audit("auth.login", "user", user.id, user_id=user.id)
            return redirect(next_url if next_url.startswith("/") else url_for("main.overview"))

        _record_failure(rkey)
        flash("Incorrect email or password.", "error")
    return render_template("auth/login.html")


@auth_bp.route("/2fa", methods=["GET", "POST"])
def two_factor():
    if current_user.is_authenticated:
        return redirect(url_for("main.overview"))
    uid = session.get("pending_2fa_user_id")
    exp = session.get("pending_2fa_exp", 0)
    if not uid or time.time() > exp:
        session.pop("pending_2fa_user_id", None)
        flash("Your two-factor verification session expired. Please sign in again.", "error")
        return redirect(url_for("auth.login"))

    user = db.session.get(User, uid)
    if not user or not user.is_active or not user.totp_enabled or not user.totp_secret:
        session.pop("pending_2fa_user_id", None)
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        code = re.sub(r"\s+", "", request.form.get("code") or "")
        rkey = _rate_key("2fa", str(user.id))
        if _is_locked(rkey):
            flash("Too many invalid authenticator codes. Please wait 15 minutes.", "error")
            return render_template("auth/two_factor.html"), 429

        totp = pyotp.TOTP(user.totp_secret)
        if totp.verify(code, valid_window=1):
            _clear_failures(rkey)
            next_url = session.pop("pending_2fa_next", "")
            session.pop("pending_2fa_user_id", None)
            session.pop("pending_2fa_exp", None)
            login_user(user)
            user.last_login_at = utcnow()
            db.session.commit()
            audit("auth.login.2fa", "user", user.id, user_id=user.id)
            return redirect(next_url if next_url.startswith("/") else url_for("main.overview"))

        _record_failure(rkey)
        flash("Invalid 6-digit Google Authenticator code.", "error")
    return render_template("auth/two_factor.html")


@auth_bp.route("/2fa/setup", methods=["GET", "POST"])
@login_required
def two_factor_setup():
    if request.method == "POST":
        secret = session.get("setup_totp_secret") or current_user.totp_secret
        code = re.sub(r"\s+", "", request.form.get("code") or "")
        if not secret:
            flash("Setup session expired. Please try again.", "error")
            return redirect(url_for("auth.two_factor_setup"))
        totp = pyotp.TOTP(secret)
        if totp.verify(code, valid_window=1):
            current_user.totp_secret = secret
            current_user.totp_enabled = True
            db.session.commit()
            session.pop("setup_totp_secret", None)
            audit("auth.2fa.enabled", "user", current_user.id, user_id=current_user.id)
            flash("Google Authenticator 2FA is now enabled on your account.", "success")
            return redirect(url_for("notifications.settings"))
        flash("Invalid 6-digit code. Scan the QR code and enter the current code.", "error")
    else:
        secret = pyotp.random_base32()
        session["setup_totp_secret"] = secret

    secret = session.get("setup_totp_secret") or current_user.totp_secret
    uri = pyotp.TOTP(secret).provisioning_uri(name=current_user.email, issuer_name="Vouch")
    qr_uri = _qr_data_uri(uri)
    return render_template("auth/two_factor_setup.html", secret=secret, qr_uri=qr_uri)


@auth_bp.route("/2fa/disable", methods=["POST"])
@login_required
def two_factor_disable():
    password = request.form.get("password") or ""
    code = re.sub(r"\s+", "", request.form.get("code") or "")
    if not check_password_hash(current_user.password_hash, password):
        flash("Incorrect password.", "error")
        return redirect(url_for("notifications.settings"))
    if current_user.totp_enabled and current_user.totp_secret:
        if not pyotp.TOTP(current_user.totp_secret).verify(code, valid_window=1):
            flash("Invalid 6-digit Google Authenticator code.", "error")
            return redirect(url_for("notifications.settings"))
    current_user.totp_enabled = False
    current_user.totp_secret = ""
    db.session.commit()
    audit("auth.2fa.disabled", "user", current_user.id, user_id=current_user.id)
    flash("Two-factor authentication has been disabled.", "info")
    return redirect(url_for("notifications.settings"))


@auth_bp.route("/logout", methods=["POST"])
def logout():
    if current_user.is_authenticated:
        audit("auth.logout", "user", current_user.id)
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.index"))
