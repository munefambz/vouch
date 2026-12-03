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
        raise CaimexError("No readable text could be extracted from this file")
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
