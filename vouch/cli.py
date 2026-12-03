"""Operational CLI: admin accounts, demo data and one-off monitoring."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import click
from werkzeug.security import generate_password_hash

from .extensions import db
from .models import (
    Business, BusinessCapability, BusinessDocument, BusinessMember, BusinessPreference,
    BusinessSupplierCategory, DocumentCategory, User, utcnow,
)


def register_cli(app) -> None:
    @app.cli.command("create-admin")
    @click.argument("email")
    @click.argument("password")
    @click.argument("full_name", required=False)
    def create_admin(email, password, full_name):
        """Create or promote an administrator account."""
        email = email.strip().lower()
        user = db.session.query(User).filter_by(email=email).first()
        if user is None:
            user = User(
                email=email, full_name=full_name or "Administrator",
                password_hash=generate_password_hash(password, method="pbkdf2:sha256:260000"),
                role="admin", created_at=utcnow(),
            )
            db.session.add(user)
        else:
            user.role = "admin"
            user.password_hash = generate_password_hash(password, method="pbkdf2:sha256:260000")
        db.session.commit()
        click.echo(f"Administrator ready: {email}")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create clearly labelled demonstration data."""
        if db.session.query(Business).filter_by(is_demo=True).first():
            click.echo("Demo data already exists.")
            return
        demo_user = db.session.query(User).filter_by(email="demo@vouch.local").first()
        if demo_user is None:
            demo_user = User(
                email="demo@vouch.local", full_name="Demo User",
                password_hash=generate_password_hash("DemoPass1234", method="pbkdf2:sha256:260000"),
                role="user", created_at=utcnow(),
            )
            db.session.add(demo_user)
            db.session.flush()
        admin = db.session.query(User).filter_by(role="admin").first()
        if admin is None:
            admin = User(
                email="admin@vouch.local", full_name="Vouch Administrator",
                password_hash=generate_password_hash("AdminPass1234", method="pbkdf2:sha256:260000"),
                role="admin", created_at=utcnow(),
            )
            db.session.add(admin)
            db.session.flush()

        business = Business(
            registered_name="Tendai Furniture Supplies (Pty) Ltd",
            trading_name="Tendai Furniture",
            registration_number="DEMO-REG-2015-1122",
            business_type="Private company (Pty) Ltd",
            location="Harare, Zimbabwe",
            year_established="2015",
            description=(
                "Demonstration SME that manufactures and supplies office and institutional furniture, "
                "including desks, chairs, filing cabinets and custom joinery, with delivery and "
                "installation across Harare and Bulawayo."
            ),
            website="https://example.org/tendai-furniture (demonstration)",
            contact_email="demo@vouch.local",
            contact_phone="+263 700 000 000 (demo)",
            is_demo=True,
            onboarding_complete=True,
        )
        db.session.add(business)
        db.session.flush()
        db.session.add(BusinessMember(business_id=business.id, user_id=demo_user.id, role="owner"))
        db.session.add(BusinessMember(business_id=business.id, user_id=admin.id, role="admin"))

        for kind, value in [
            ("industry", "Furniture manufacturing"),
            ("product", "Office desks"),
            ("product", "Office chairs"),
            ("product", "Filing cabinets"),
            ("service", "Delivery and installation"),
            ("region", "Harare"),
            ("region", "Bulawayo"),
            ("experience", "Supply of school furniture under prior contracts"),
            ("specialisation", "Custom joinery"),
        ]:
            db.session.add(BusinessCapability(business_id=business.id, kind=kind, value=value))
        db.session.add(BusinessSupplierCategory(
            business_id=business.id, code="GF002", name="Office Furniture and Equipment"
        ))
        db.session.add(BusinessPreference(
            business_id=business.id,
            tender_types="Goods supply, furniture supply and installation",
            sectors="Education, health, government ministries",
            geographies="Harare, Bulawayo",
            capacity_notes="Demonstration capacity: workshop in Harare, delivery nationwide.",
        ))

        from .services.tenders import seed_demo_tender

        seed_demo_tender()

        upload_dir = Path(app.config["UPLOAD_FOLDER"])
        upload_dir.mkdir(parents=True, exist_ok=True)
        cat = {c.key: c for c in db.session.query(DocumentCategory).all()}
        doc_specs = [
            ("company_registration", "Certificate of incorporation (DEMO)", None, "verified"),
            ("tax_clearance", "Tax clearance certificate (DEMO)", datetime.now() + timedelta(days=200), "unverified"),
            ("praz_registration", "PRAZ supplier registration (DEMO)", datetime.now() + timedelta(days=12), "unverified"),
            ("experience", "Reference letters — previous furniture contracts (DEMO)", None, "verified"),
        ]
        for key, name, expiry, status in doc_specs:
            path = upload_dir / f"demo_{key}.txt"
            path.write_text(
                "DEMONSTRATION DATA — NOT A REAL CERTIFICATE OR OFFICIAL DOCUMENT.\n"
                f"Vouch sample document: {name}.\n"
                "Issued to the fictional demonstration business Tendai Furniture Supplies (Pty) Ltd.\n"
                "This file exists only to demonstrate document management and AI metadata extraction.\n",
                encoding="utf-8",
            )
            db.session.add(BusinessDocument(
                business_id=business.id,
                category_id=cat[key].id if key in cat else None,
                name=name,
                original_filename=path.name,
                stored_path=str(path),
                mime_type="text/plain",
                size_bytes=path.stat().st_size,
                expiry_date=expiry,
                verification_status=status,
                verified_by=admin.id if status == "verified" else None,
                verified_at=utcnow() if status == "verified" else None,
                notes="Fictional demonstration document.",
            ))
        db.session.commit()
        click.echo("Demo data created. Sign in as demo@vouch.local / DemoPass1234")
        click.echo("Administrator: admin@vouch.local / AdminPass1234")

    @app.cli.command("monitor-once")
    def monitor_once():
        """Run one PRAZ synchronisation immediately."""
        from .services.tenders import sync_praz

        log = sync_praz(manual=True)
        click.echo(f"Sync {log.status}: found={log.tenders_found} new={log.tenders_new} "
                   f"updated={log.tenders_updated} error={log.error[:200]}")
