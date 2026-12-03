"""Validation helpers for structured CAIMEX outputs.

Validators are deliberately conservative: missing or malformed fields become
explicit "not stated" markers rather than invented content.
"""
from __future__ import annotations

from typing import Any

NOT_STATED = "Not stated in the available source"


def as_text(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return default


def as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            text = as_text(item.get("description") or item.get("name") or item.get("text"))
            if text:
                evidence = as_text(item.get("evidence"))
                out.append(f"{text} — {evidence}" if evidence else text)
    return out


def as_requirement_list(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, dict):
            desc = as_text(item.get("description") or item.get("requirement") or item.get("name"))
            if desc:
                out.append({
                    "description": desc,
                    "evidence": as_text(item.get("evidence") or item.get("source_quote")),
                })
        elif isinstance(item, str) and item.strip():
            out.append({"description": item.strip(), "evidence": ""})
    return out


EXTRACTION_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "tender_reference": {"type": "string"},
        "procuring_entity": {"type": "string"},
        "tender_title": {"type": "string"},
        "scope_of_work": {"type": "string"},
        "products_services": {"type": "array", "items": {"type": "string"}},
        "mandatory_requirements": {"type": "array", "items": {"type": "object"}},
        "required_registrations": {"type": "array", "items": {"type": "object"}},
        "submission_documents": {"type": "array", "items": {"type": "object"}},
        "financial_requirements": {"type": "array", "items": {"type": "object"}},
        "experience_requirements": {"type": "array", "items": {"type": "object"}},
        "submission_deadline": {"type": "string"},
        "evaluation_criteria": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "confidence_notes": {"type": "string"},
    },
    "required": list([
        "tender_reference", "procuring_entity", "tender_title", "scope_of_work",
        "products_services", "mandatory_requirements", "required_registrations",
        "submission_documents", "financial_requirements", "experience_requirements",
        "submission_deadline", "evaluation_criteria", "summary", "confidence_notes",
    ]),
}


def normalise_extraction(data: dict) -> dict:
    """Return only validated, normalised fields. No values are invented."""
    return {
        "tender_reference": as_text(data.get("tender_reference")) or NOT_STATED,
        "procuring_entity": as_text(data.get("procuring_entity")) or NOT_STATED,
        "tender_title": as_text(data.get("tender_title")) or NOT_STATED,
        "scope_of_work": as_text(data.get("scope_of_work")) or NOT_STATED,
        "products_services": as_list(data.get("products_services")),
        "mandatory_requirements": as_requirement_list(data.get("mandatory_requirements")),
        "required_registrations": as_requirement_list(data.get("required_registrations")),
        "submission_documents": as_requirement_list(data.get("submission_documents")),
        "financial_requirements": as_requirement_list(data.get("financial_requirements")),
        "experience_requirements": as_requirement_list(data.get("experience_requirements")),
        "submission_deadline": as_text(data.get("submission_deadline")) or NOT_STATED,
        "evaluation_criteria": as_list(data.get("evaluation_criteria")),
        "summary": as_text(data.get("summary")) or NOT_STATED,
        "confidence_notes": as_text(data.get("confidence_notes")) or NOT_STATED,
    }


DOC_METADATA_SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string"},
        "issuer": {"type": "string"},
        "reference_number": {"type": "string"},
        "issue_date": {"type": "string"},
        "expiry_date": {"type": "string"},
        "business_name": {"type": "string"},
        "notes": {"type": "string"},
    },
}


def normalise_document_metadata(data: dict) -> dict:
    return {key: as_text(data.get(key)) for key in DOC_METADATA_SCHEMA["properties"]}
