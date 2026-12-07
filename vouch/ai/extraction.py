"""FambisAi-powered tender requirement extraction."""
from __future__ import annotations

import json
import re

from ..extensions import db
from ..models import Tender, TenderAnalysis, TenderRequirement, utcnow
from ..services.audit import audit
from ..services.files import extract_pages, extract_text
from .client import CaimexError, get_client
from .schemas import EXTRACTION_SCHEMA, NOT_STATED, normalise_extraction

REQ_CODE_RE = re.compile(r"\[?(R-\d{1,3})\]?", re.IGNORECASE)
PAGE_RE = re.compile(r"\[Page\s+(\d+)\]", re.IGNORECASE)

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


def _source_chunks(tender: Tender, chunk_limit: int = 22000) -> list[str]:
    """Return full tender text split into manageable chunks, preserving [Page N] markers."""
    header = "\n\n".join(p for p in [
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
    ] if p)
    if tender.raw_detail:
        header += "\n\nPortal detail fields:\n" + json.dumps(tender.raw_detail, indent=2, default=str)[:9000]

    if not tender.document_path:
        return [header[:chunk_limit]]

    pages = extract_pages(tender.document_path, max_pages=120, limit=120000)
    if not pages:
        text = extract_text(tender.document_path, limit=chunk_limit)
        if text:
            return [(header + "\n\nUploaded tender document text:\n" + text)[:chunk_limit]]
        return [header[:chunk_limit]]

    chunks: list[str] = []
    current = header + "\n\nUploaded tender document:\n"
    for page_no, page_txt in pages:
        block = f"\n[Page {page_no}]\n{page_txt}\n"
        if len(current) + len(block) > chunk_limit and len(current) > len(header) + 40:
            chunks.append(current)
            current = f"Tender: {tender.title} ({tender.reference or tender.external_id}) [continued]\n{block}"
        else:
            current += block
    if current.strip():
        chunks.append(current)
    return chunks[:6]


def _source_text(tender: Tender) -> str:
    return _source_chunks(tender)[0]


def analyse_tender(tender: Tender, *, user_id: int | None = None) -> TenderAnalysis:
    """Run a real FambisAi analysis and persist validated extracted requirements."""
    client = get_client()
    analysis = TenderAnalysis(tender_id=tender.id, status="pending", provider="caimex",
                              created_at=utcnow())
    db.session.add(analysis)
    db.session.flush()

    chunks = _source_chunks(tender)
    try:
        merged: dict = {}
        seen_descs: set[str] = set()
        last_result = None
        for idx, chunk in enumerate(chunks):
            user_prompt = (
                f"Analyse the following public procurement opportunity (part {idx + 1} of {len(chunks)}) "
                "and extract its requirements. Include [Page N] and any [R-xx] requirement IDs in evidence.\n\n"
                + chunk
            )
            result = client.chat_json_result(
                SYSTEM_PROMPT, user_prompt,
                operation="tender_requirement_extraction",
                user_id=user_id, business_id=None, max_tokens=2600,
            )
            last_result = result
            part = normalise_extraction(result["data"])
            if not merged:
                merged = part
                for k in ("mandatory_requirements", "required_registrations", "submission_documents",
                          "financial_requirements", "experience_requirements"):
                    for item in merged[k]:
                        if isinstance(item, dict) and item.get("description"):
                            seen_descs.add(item["description"].strip().lower())
            else:
                for k in ("mandatory_requirements", "required_registrations", "submission_documents",
                          "financial_requirements", "experience_requirements"):
                    for item in part[k]:
                        desc = (item.get("description") if isinstance(item, dict) else str(item)).strip()
                        if desc and desc != NOT_STATED and desc.lower() not in seen_descs:
                            seen_descs.add(desc.lower())
                            merged[k].append(item)
                for k in ("products_services", "evaluation_criteria"):
                    for val in part[k]:
                        if val and val not in merged[k]:
                            merged[k].append(val)
                if merged.get("submission_deadline") in ("", NOT_STATED) and part.get("submission_deadline") not in ("", NOT_STATED):
                    merged["submission_deadline"] = part["submission_deadline"]

        extracted = merged
        analysis.status = "complete"
        analysis.model = last_result["model"]
        analysis.served_model = last_result["served_model"]
        analysis.raw_response = last_result["raw"]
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
                code_m = REQ_CODE_RE.search(desc) or REQ_CODE_RE.search(evidence)
                page_m = PAGE_RE.search(evidence) or PAGE_RE.search(desc)
                db.session.add(TenderRequirement(
                    tender_id=tender.id,
                    category=category,
                    description=desc[:1200],
                    evidence=(evidence or "")[:1200],
                    requirement_code=code_m.group(1).upper() if code_m else "",
                    page_number=int(page_m.group(1)) if page_m else None,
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
