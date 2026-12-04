"""FambisAi-powered tender requirement extraction."""
from __future__ import annotations

import json

from ..extensions import db
from ..models import Tender, TenderAnalysis, TenderRequirement, utcnow
from ..services.audit import audit
from ..services.files import extract_text
from .client import CaimexError, get_client
from .schemas import EXTRACTION_SCHEMA, NOT_STATED, normalise_extraction

SYSTEM_PROMPT = """You are the tender requirement extraction engine for Vouch, a procurement-readiness platform for Zimbabwean SMEs.
You analyse ONLY the source material supplied by the user.
Rules you must follow:
- Extract only facts that are explicitly present in the source. Never invent, guess or complete missing requirements.
- If a field is not present in the source, use the exact string: "Not stated in the available source".
- For every requirement, include an "evidence" field containing a short verbatim quote from the source. If you cannot quote the source, use "Not stated in the available source".
- Distinguish mandatory requirements from optional or informational statements.
- Return a single JSON object only. No markdown, no commentary outside the JSON.
Required keys: tender_reference, procuring_entity, tender_title, scope_of_work, products_services,
mandatory_requirements, required_registrations, submission_documents, financial_requirements,
experience_requirements, submission_deadline, evaluation_criteria, summary, confidence_notes.
mandatory_requirements, required_registrations, submission_documents, financial_requirements and
experience_requirements must be arrays of objects with keys "description" and "evidence".
products_services and evaluation_criteria must be arrays of strings.
confidence_notes must state any ambiguity or missing source information.
"""


def _source_text(tender: Tender) -> str:
    parts = [
        f"Portal tender id: {tender.external_id}",
        f"Tender reference / control number: {tender.reference} {tender.control_number}",
        f"Title: {tender.title}",
        f"Procuring entity: {tender.procuring_entity}",
        f"Supplier category: {tender.supplier_category_code} {tender.supplier_category_name}",
        f"Description: {tender.description}",
        f"Scope of work: {tender.scope}",
        f"Location: {tender.location}",
        f"Procurement method: {tender.procurement_method}",
        f"Procurement class: {tender.procurement_class}",
        f"Funding source: {tender.funding_source}",
        f"Published: {tender.publish_date}",
        f"Closing: {tender.closing_date}",
        f"Source URL: {tender.detail_url or tender.source_url}",
    ]
    if tender.raw_detail:
        parts.append("Portal detail fields:\n" + json.dumps(tender.raw_detail, indent=2, default=str)[:9000])
    if tender.document_path:
        text = extract_text(tender.document_path)
        if text:
            parts.append("Uploaded tender document text:\n" + text)
    return "\n\n".join(p for p in parts if p)[:28000]


def analyse_tender(tender: Tender, *, user_id: int | None = None) -> TenderAnalysis:
    """Run a real FambisAi analysis and persist validated extracted requirements."""
    client = get_client()
    analysis = TenderAnalysis(tender_id=tender.id, status="pending", provider="caimex",
                              created_at=utcnow())
    db.session.add(analysis)
    db.session.flush()

    user_prompt = (
        "Analyse the following public procurement opportunity and extract its requirements.\n\n"
        + _source_text(tender)
    )
    try:
        result = client.chat_json_result(
            SYSTEM_PROMPT, user_prompt,
            operation="tender_requirement_extraction",
            user_id=user_id, business_id=None, max_tokens=2600,
        )
        extracted = normalise_extraction(result["data"])
        analysis.status = "complete"
        analysis.model = result["model"]
        analysis.served_model = result["served_model"]
        analysis.raw_response = result["raw"]
        analysis.extracted = extracted
        analysis.summary = extracted["summary"]
        db.session.flush()

        # Replace previously AI-extracted requirements so re-analysis is idempotent.
        db.session.query(TenderRequirement).filter(
            TenderRequirement.tender_id == tender.id,
            TenderRequirement.origin == "ai_extracted",
        ).delete()
        groups = [
            ("mandatory", extracted["mandatory_requirements"]),
            ("eligibility", extracted["required_registrations"]),
            ("document", extracted["submission_documents"]),
            ("financial", extracted["financial_requirements"]),
            ("experience", extracted["experience_requirements"]),
            ("evaluation", [{"description": d, "evidence": ""} for d in extracted["evaluation_criteria"]]),
        ]
        for category, items in groups:
            for item in items:
                desc = item.get("description") if isinstance(item, dict) else str(item)
                evidence = item.get("evidence", "") if isinstance(item, dict) else ""
                if not desc or desc == NOT_STATED:
                    continue
                db.session.add(TenderRequirement(
                    tender_id=tender.id,
                    category=category,
                    description=desc[:1200],
                    evidence=(evidence or "")[:1200],
                    origin="ai_extracted",
                    analysis_id=analysis.id,
                ))
        db.session.commit()
        audit("tender_analysis.complete", "tender", tender.id,
              {"model": analysis.model, "served_model": analysis.served_model})
    except CaimexError as exc:
        analysis.status = "failed"
        analysis.error = str(exc)[:2000]
        db.session.commit()
        audit("tender_analysis.failed", "tender", tender.id, {"error": str(exc)[:500]})
        raise
    except Exception as exc:  # malformed response or validation failure
        analysis.status = "failed"
        analysis.error = f"Invalid FambisAi output: {exc}"[:2000]
        db.session.commit()
        raise CaimexError(f"FambisAi output could not be validated: {exc}") from exc
    return analysis
