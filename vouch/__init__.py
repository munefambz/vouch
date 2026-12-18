"""Vouch application factory."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from flask import Flask, g, jsonify, render_template, request, session
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config, BASE_DIR

from .extensions import db, init_db, login_manager
from .services.rich_text import render_markdown


DEFAULT_CATEGORIES = [
    ("company_registration", "Company registration documents", "Certificate of incorporation, CR14, constitution.", True),
    ("tax_clearance", "Tax clearance certificate", "Current ZIMRA tax clearance certificate.", True),
    ("praz_registration", "PRAZ / supplier registration", "Evidence of supplier registration with PRAZ or relevant body.", True),
    ("nssa_compliance", "NSSA compliance", "NSSA compliance certificate or equivalent.", False),
    ("vat_registration", "VAT registration", "VAT registration certificate.", False),
    ("insurance", "Insurance certificates", "Public liability, professional indemnity or other cover.", False),
    ("sector_licence", "Sector-specific licences", "Licences required for your industry.", False),
    ("financial", "Financial statements / proof of capacity", "Audited statements, bank letters or proof of financial capacity.", False),
    ("experience", "Previous contracts / reference letters", "Evidence of similar completed work.", False),
    ("other", "Other document", "Any other tender-specific documentation.", False),
]


def create_app(config_class=Config):
    app = Flask(__name__, instance_relative_config=False, template_folder="templates", static_folder="static")
    app.config.from_object(config_class)
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    app.jinja_env.filters["rich"] = render_markdown

    upload_folder = Path(app.config["UPLOAD_FOLDER"])
    if not upload_folder.is_absolute():
        upload_folder = BASE_DIR / upload_folder
    upload_folder.mkdir(parents=True, exist_ok=True)
    app.config["UPLOAD_FOLDER"] = str(upload_folder)
    db_uri = app.config["SQLALCHEMY_DATABASE_URI"]
    if db_uri.startswith("sqlite:///"):
        Path(db_uri.replace("sqlite:///", "", 1)).parent.mkdir(parents=True, exist_ok=True)

    init_db(app)
    login_manager.init_app(app)

    from .models import User, DocumentCategory

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @login_manager.unauthorized_handler
    def unauthorized():
        if request.path.startswith("/api/"):
            return jsonify({"error": "authentication_required"}), 401
        return render_template("errors/401.html"), 401

    # ---- CSRF (double-submit session token) ----
    @app.before_request
    def csrf_protect():
        session.setdefault("csrf_token", secrets.token_urlsafe(32))
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not app.config.get("TESTING"):
            supplied = (
                request.headers.get("X-CSRF-Token")
                or request.headers.get("X-XSRF-Token")
                or request.form.get("csrf_token")
                or (request.get_json(silent=True) or {}).get("csrf_token", "")
            )
            if not supplied or not secrets.compare_digest(str(supplied), session["csrf_token"]):
                if request.path.startswith("/api/"):
                    return jsonify({"error": "csrf_invalid"}), 403
                return render_template("errors/400.html", message="Invalid security token. Please refresh and retry."), 403

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' "
            "https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; "
            "img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
        )
        return response

    @app.context_processor
    def inject_globals():
        from .i18n import SUPPORTED_LANGS, get_lang, t
        from .routes.helpers import current_business

        lang = get_lang()
        return {
            "csrf_token": session.get("csrf_token", ""),
            "current_user": current_user,
            "caimex_configured": bool(app.config.get("CAIMEX_API_KEY")),
            "current_business": current_business(),
            "lang": lang,
            "supported_langs": SUPPORTED_LANGS,
            "t": lambda key: t(key, lang),
        }

    # ---- seed reference data ----
    with app.app_context():
        if db.session.query(DocumentCategory).count() == 0:
            db.session.add_all(
                DocumentCategory(key=k, name=n, description=d, typical_mandatory=m)
                for k, n, d, m in DEFAULT_CATEGORIES
            )
            db.session.commit()

        # Bootstrap admin account from environment variables if configured
        admin_email = (os.getenv("ADMIN_EMAIL") or "").strip().lower()
        admin_pw = os.getenv("ADMIN_PASSWORD") or ""
        if admin_email and admin_pw:
            from werkzeug.security import generate_password_hash
            from .models import User, utcnow

            existing_admin = db.session.query(User).filter_by(email=admin_email).first()
            if existing_admin is None:
                db.session.add(User(
                    email=admin_email,
                    full_name=os.getenv("ADMIN_NAME", "Vouch Administrator"),
                    password_hash=generate_password_hash(admin_pw, method="pbkdf2:sha256:260000"),
                    role="admin",
                    created_at=utcnow(),
                ))
                db.session.commit()
            elif existing_admin.role != "admin":
                existing_admin.role = "admin"
                db.session.commit()

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    # ---- blueprints ----
    from .routes.auth import auth_bp
    from .routes.main import main_bp
    from .routes.business import business_bp
    from .routes.documents import documents_bp
    from .routes.tenders import tenders_bp
    from .routes.workspace import workspace_bp
    from .routes.assistant import assistant_bp
    from .routes.notifications import notifications_bp
    from .routes.admin import admin_bp
    from .routes.api import api_bp

    for bp in (
        auth_bp,
        main_bp,
        business_bp,
        documents_bp,
        tenders_bp,
        workspace_bp,
        assistant_bp,
        notifications_bp,
        admin_bp,
        api_bp,
    ):
        app.register_blueprint(bp)

    @app.errorhandler(404)
    def not_found(_):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_):
        db.session.rollback()
        return render_template("errors/500.html"), 500

    # ---- background monitoring (disabled in tests/reloader child) ----
    if (
        not app.config.get("TESTING")
        and app.config.get("PRAZ_ENABLED")
        and os.environ.get("WERKZEUG_RUN_MAIN") in (None, "true")
    ):
        from .services.monitor import start_monitor

        start_monitor(app)

    return app
