"""Tender import, de-duplication and synchronisation services."""
from __future__ import annotations

import hashlib
from datetime import datetime

from flask import current_app

from ..extensions import db
from ..models import (
    SyncLog, Tender, TenderRequirement, TenderSource, utcnow,
)
from ..sources.praz import PrazAdapter
from .audit import audit
from .files import UploadError, save_upload


def fingerprint(data: dict) -> str:
    parts = [
        str(data.get("reference") or ""),
        str(data.get("title") or ""),
        str(data.get("procuring_entity") or ""),
        str(data.get("closing_date") or ""),
        str(data.get("external_id") or ""),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()


# PRAZ occasionally publishes category lists longer than the VARCHAR columns that
# hold them. PostgreSQL (unlike SQLite) rejects those inserts outright, so fit
# values to their declared widths before writing. The full listing is preserved
# in raw_detail / detail_text, which use unbounded Text columns.
_FIELD_LIMITS = {
    "external_id": 120, "reference": 255, "control_number": 255,
    "title": 500, "procuring_entity": 300, "supplier_category_code": 40,
    "supplier_category_name": 255, "location": 255, "procurement_method": 160,
    "procurement_class": 120, "funding_source": 160, "status": 40,
    "detail_url": 600, "source_url": 600, "import_method": 32,
    "fingerprint": 64, "document_path": 500, "document_filename": 255,
}


def _fit(field: str, value) -> str:
    text = str(value or "")
    limit = _FIELD_LIMITS[field]
    return text[:limit] if len(text) > limit else text


def get_or_create_source(name: str, base_url: str, poll_minutes: int = 15) -> TenderSource:
    source = db.session.query(TenderSource).filter_by(name=name).first()
    if source is None:
        source = TenderSource(
            name=name, base_url=base_url, enabled=True,
            poll_interval_minutes=poll_minutes, last_checked_at=utcnow(),
        )
        db.session.add(source)
        db.session.commit()
    return source


def upsert_tender(data: dict, *, source: TenderSource, import_method: str = "praz_auto",
                  is_demo: bool = False) -> tuple[Tender, bool, bool]:
    external_id = _fit("external_id", str(data.get("external_id") or "").strip())
    if not external_id:
        raise ValueError("A tender identifier is required")
    tender = db.session.query(Tender).filter_by(source_id=source.id, external_id=external_id).first()
    fp = fingerprint(data)
    if tender is None:
        tender = Tender(
            source_id=source.id,
            external_id=external_id,
            reference=_fit("reference", data.get("reference")),
            control_number=_fit("control_number", data.get("control_number")),
            title=_fit("title", data.get("title") or "Untitled tender"),
            procuring_entity=_fit("procuring_entity", data.get("procuring_entity")),
            supplier_category_code=_fit("supplier_category_code", data.get("supplier_category_code")),
            supplier_category_name=_fit("supplier_category_name", data.get("supplier_category_name")),
            description=data.get("description") or "",
            scope=data.get("scope") or "",
            location=_fit("location", data.get("location")),
            procurement_method=_fit("procurement_method", data.get("procurement_method")),
            procurement_class=_fit("procurement_class", data.get("procurement_class")),
            funding_source=_fit("funding_source", data.get("funding_source")),
            publish_date=data.get("publish_date"),
            closing_date=data.get("closing_date"),
            status=_fit("status", data.get("status") or "Published"),
            detail_url=_fit("detail_url", data.get("detail_url")),
            source_url=_fit("source_url", data.get("source_url") or source.base_url),
            import_method=_fit("import_method", import_method),
            is_demo=is_demo,
            fingerprint=fp,
            raw_detail=data.get("raw_detail") or {},
            document_path=_fit("document_path", data.get("document_path")),
            document_filename=_fit("document_filename", data.get("document_filename")),
            last_checked_at=utcnow(),
        )
        db.session.add(tender)
        db.session.flush()
        code = tender.supplier_category_code.strip()
        if code:
            db.session.add(TenderRequirement(
                tender_id=tender.id,
                category="eligibility",
                description=f"Registered supplier category {code} — {tender.supplier_category_name}".strip(),
                evidence=f"PRAZ bulletin board listing: {tender.detail_url or tender.source_url}",
                origin="portal",
            ))
        db.session.commit()
        return tender, True, False

    changed = tender.fingerprint != fp
    if changed:
        tender.reference = _fit("reference", data.get("reference")) or tender.reference
        tender.title = _fit("title", data.get("title")) or tender.title
        tender.procuring_entity = _fit("procuring_entity", data.get("procuring_entity")) or tender.procuring_entity
        tender.description = data.get("description") or tender.description
        tender.scope = data.get("scope") or tender.scope
        tender.publish_date = data.get("publish_date") or tender.publish_date
        tender.closing_date = data.get("closing_date") or tender.closing_date
        tender.status = _fit("status", data.get("status")) or tender.status
        tender.supplier_category_code = _fit("supplier_category_code", data.get("supplier_category_code")) or tender.supplier_category_code
        tender.supplier_category_name = _fit("supplier_category_name", data.get("supplier_category_name")) or tender.supplier_category_name
        tender.raw_detail = data.get("raw_detail") or tender.raw_detail
        tender.fingerprint = fp
        tender.updated_at = utcnow()
    tender.last_checked_at = utcnow()
    db.session.commit()
    return tender, False, changed


def sync_praz(*, manual: bool = False) -> SyncLog:
    """Poll the public PRAZ bulletin board and store new/updated opportunities."""
    source = get_or_create_source(
        "PRAZ e-GP public bulletin board",
        current_app.config["PRAZ_BULLETIN_URL"],
        current_app.config["PRAZ_POLL_MINUTES"],
    )
    log = SyncLog(source_id=source.id, started_at=utcnow(), status="running")
    db.session.add(log)
    db.session.commit()
    found = new = updated = 0
    try:
        adapter = PrazAdapter()
        listings = adapter.fetch_listings()
        found = len(listings)
        for item in listings:
            tender, is_new, changed = upsert_tender(item, source=source, import_method="praz_auto")
            if is_new:
                new += 1
            elif changed:
                updated += 1
            if is_new or changed:
                try:
                    detail = adapter.fetch_detail(item["external_id"])
                    merged = {**item, **{k: v for k, v in detail.items() if v}}
                    merged["raw_detail"] = detail.get("raw_detail") or item.get("raw_detail") or {}
                    upsert_tender(merged, source=source, import_method="praz_auto")
                except Exception as exc:  # keep the listing even if the detail page fails
                    log.details = {**(log.details or {}), "detail_error": str(exc)[:400]}
        source.last_checked_at = utcnow()
        source.last_success_at = utcnow()
        source.last_error = ""
        log.status = "success"
        audit("praz.sync.success", "tender_source", source.id,
              {"found": found, "new": new, "updated": updated, "manual": manual})
    except Exception as exc:
        source.last_checked_at = utcnow()
        source.last_error = str(exc)[:1000]
        log.status = "failed"
        log.error = str(exc)[:2000]
        audit("praz.sync.failed", "tender_source", source.id, {"error": str(exc)[:500]})
    log.finished_at = utcnow()
    log.tenders_found = found
    log.tenders_new = new
    log.tenders_updated = updated
    db.session.commit()
    return log


def import_manual_tender(*, title: str, reference: str, procuring_entity: str,
                         closing_date: datetime | None, publish_date: datetime | None,
                         description: str, source_url: str, file=None,
                         user_id: int | None = None) -> Tender:
    """Manual fallback: an administrator uploads a tender document for CAIMEX analysis."""
    source = get_or_create_source("Manual import", "local", poll_minutes=0)
    digest = hashlib.sha256(f"{title}|{reference}|{procuring_entity}".encode()).hexdigest()[:16]
    path = filename = ""
    if file and file.filename:
        saved = save_upload(file, prefix="tender")
        path, filename = saved["stored_path"], saved["original_filename"]
    data = {
        "external_id": f"manual_{digest}",
        "reference": reference,
        "title": title,
        "procuring_entity": procuring_entity,
        "description": description,
        "scope": description,
        "publish_date": publish_date,
        "closing_date": closing_date,
        "status": "Imported",
        "detail_url": source_url,
        "source_url": source_url or "manual upload",
        "document_path": path,
        "document_filename": filename,
    }
    tender, _, _ = upsert_tender(data, source=source, import_method="manual_upload")
    audit("tender.manual_import", "tender", tender.id,
          {"reference": reference, "filename": filename}, user_id=user_id)
    return tender


def seed_demo_tender() -> Tender:
    """Clearly labelled demonstration tender — never presented as a real PRAZ listing."""
    source = get_or_create_source("Vouch demonstration data", "demo://local", poll_minutes=0)
    data = {
        "external_id": "DEMO-001",
        "reference": "DEMO/ZIM/2026/001",
        "control_number": "DEMO/ZIM/2026/001",
        "title": "DEMO — Supply and delivery of office furniture and equipment",
        "procuring_entity": "DEMO PROCURING ENTITY (fictional)",
        "supplier_category_code": "GF002",
        "supplier_category_name": "Office Furniture and Equipment",
        "description": (
            "Demonstration tender data created by Vouch. Supply and delivery of office desks, chairs, "
            "filing cabinets and computer accessories to a fictional procuring entity in Harare."
        ),
        "scope": "Supply, deliver and install office furniture and accessories.",
        "location": "Harare",
        "procurement_method": "Competitive Bidding (demonstration)",
        "procurement_class": "Goods",
        "funding_source": "Demonstration data",
        "publish_date": datetime(2026, 11, 1, 9, 0),
        "closing_date": datetime(2026, 12, 20, 10, 0),
        "status": "Open (demo)",
        "detail_url": "demo://local/tender/DEMO-001",
        "source_url": "demo://local/tender/DEMO-001",
    }
    tender, _, _ = upsert_tender(data, source=source, import_method="demo", is_demo=True)
    return tender
