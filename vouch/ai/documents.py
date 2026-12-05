"""CAIMEX-assisted metadata extraction for uploaded business documents.

AI extraction NEVER marks a document as officially verified.
"""
from __future__ import annotations

from datetime import datetime

from ..models import BusinessDocument, utcnow
from ..services.files import extract_text
from .client import CaimexError, get_client
from .schemas import DOC_METADATA_SCHEMA, normalise_document_metadata

SYSTEM = """You read business compliance documents for Vouch and extract only metadata that is explicitly visible in the text.
Return a single JSON object with keys: document_type, issuer, reference_number, issue_date, expiry_date, business_name, notes.
Use an empty string when a value is not present. Do not infer, guess or fabricate values.
Note in 'notes' that this is AI-extracted metadata and is not official verification.
"""


def extract_document_metadata(doc: BusinessDocument, *, user_id: int | None = None) -> dict:
    text = extract_text(doc.stored_path)
    if not text:
        # Scanned/image-only PDFs have no text layer. Do not pretend to have read
        # them and do not surface this as an error — return an honest partial
        # record the user can complete manually.
        from ..extensions import db

        metadata = {
            "document_type": doc.category.name if doc.category else "",
            "issuer": "",
            "reference_number": "",
            "issue_date": "",
            "expiry_date": doc.expiry_date.strftime("%Y-%m-%d") if doc.expiry_date else "",
            "business_name": "",
            "notes": "No readable text in this file (it may be a scan). AI could not read it — "
                     "record the details manually. File: " + (doc.original_filename or doc.name),
            "_model": "no-text-layer",
            "_partial": True,
            "_extracted_at": utcnow().isoformat(),
        }
        doc.ai_metadata = metadata
        doc.ai_extracted_at = utcnow()
        db.session.commit()
        return metadata
    client = get_client()
    result = client.chat_json_result(
        SYSTEM, f"Document name: {doc.name}\n\nDocument text:\n{text[:14000]}",
        operation="document_metadata", user_id=user_id, business_id=doc.business_id,
        max_tokens=600,
    )
    metadata = normalise_document_metadata(result["data"])
    metadata["_model"] = result["served_model"]
    metadata["_extracted_at"] = utcnow().isoformat()
    doc.ai_metadata = metadata
    doc.ai_extracted_at = utcnow()
    # Deliberately leave verification_status unchanged.
    from ..extensions import db

    db.session.commit()
    return metadata


def parse_expiry(value: str) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
    return None
