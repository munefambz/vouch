"""Explainable, multi-dimensional tender matching.

Business relevance, mandatory eligibility, document readiness and submission
readiness are kept separate. Similarity is never presented as eligibility.
"""
from __future__ import annotations

import hashlib
import math
import re
from datetime import datetime

from ..extensions import db
from ..models import (
    Assessment, Business, BusinessDocument, Embedding, Tender, TenderRequirement,
    utcnow,
)
from .client import CaimexError, get_client
from .extraction import analyse_tender
from .schemas import NOT_STATED

STOPWORDS = {"the", "and", "for", "of", "to", "in", "a", "an", "with", "by", "on", "or", "at", "is", "are"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOPWORDS and len(w) > 2}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def _business_text(business: Business) -> str:
    pref = business.preferences
    extra = ""
    if pref:
        extra = " ".join([pref.tender_types, pref.sectors, pref.geographies, pref.capacity_notes])
    return f"{business.capability_text} {extra}".strip()


def _tender_text(tender: Tender) -> str:
    analysis = next((a for a in tender.analyses if a.status == "complete"), None)
    summary = ""
    if analysis and analysis.extracted:
        summary = analysis.extracted.get("summary", "") + " " + " ".join(
            analysis.extracted.get("products_services") or []
        )
    return " ".join([
        tender.title, tender.description, tender.scope, summary,
        tender.supplier_category_name, tender.procuring_entity, tender.location,
    ]).strip()


def _embedding_for(entity_type: str, entity_id: int, text: str, *, business_id=None,
                   tender_id=None, user_id=None) -> list[float] | None:
    digest = _hash(text)
    existing = db.session.query(Embedding).filter_by(
        entity_type=entity_type, entity_id=entity_id
    ).order_by(Embedding.created_at.desc()).first()
    if existing and existing.source_text_hash == digest and existing.vector:
        return existing.vector
    client = get_client()
    try:
        vector = client.embeddings([text[:12000]], user_id=user_id, business_id=business_id)[0]
        if existing:
            existing.vector = vector
            existing.source_text_hash = digest
            existing.model = client.embedding_model
            existing.created_at = utcnow()
        else:
            db.session.add(Embedding(
                entity_type=entity_type, entity_id=entity_id, business_id=business_id,
                tender_id=tender_id, model=client.embedding_model, vector=vector,
                source_text_hash=digest, created_at=utcnow(),
            ))
        db.session.commit()
        return vector
    except CaimexError:
        db.session.rollback()
        return None


CATEGORY_HINTS = [
    ("tax_clearance", ("tax clearance", "zimra", "tax compliance")),
    ("praz_registration", ("praz", "supplier registration", "public procurement registration")),
    ("company_registration", ("company registration", "certificate of incorporation", "cr14", "registered company")),
    ("nssa_compliance", ("nssa", "social security")),
    ("vat_registration", ("vat registration", "vat certificate")),
    ("insurance", ("insurance", "public liability", "indemnity")),
    ("sector_licence", ("licence", "license", "permit")),
    ("financial", ("financial statement", "audited", "bank statement", "proof of financial", "turnover", "bid bond")),
    ("experience", ("experience", "reference letter", "previous contract", "similar projects", "track record")),
]


def _document_category_for(text: str) -> str | None:
    low = (text or "").lower()
    for key, hints in CATEGORY_HINTS:
        if any(h in low for h in hints):
            return key
    return None


def _document_checks(business: Business, tender: Tender) -> tuple[list[dict], float | None]:
    reqs = db.session.query(TenderRequirement).filter(
        TenderRequirement.tender_id == tender.id,
        TenderRequirement.category.in_(["document", "mandatory", "eligibility", "financial", "experience"]),
    ).all()
    required: dict[str, str] = {}
    for r in reqs:
        key = _document_category_for(r.description)
        if key and key not in required:
            required[key] = r.description

    # Most tenders never get a full AI extraction, so derive requirements from the
    # tender text and the standard documents every Zimbabwean public bid needs.
    raw = tender.raw_detail if isinstance(tender.raw_detail, dict) else {}
    text = " ".join(str(v or "") for v in (
        tender.title, tender.description, tender.scope,
        tender.supplier_category_name, tender.reference, raw.get("detail_text", ""),
    )).lower()
    for key, hints in CATEGORY_HINTS:
        if key not in required and any(h in text for h in hints):
            required[key] = f"Mentioned in this tender: {key.replace('_', ' ')}"
    for key in ("company_registration", "tax_clearance", "praz_registration"):
        required.setdefault(key, f"Standard public procurement document: {key.replace('_', ' ')}")
    docs = db.session.query(BusinessDocument).filter_by(business_id=business.id).all()
    checks = []
    for key, requirement in required.items():
        candidates = [d for d in docs if d.category and d.category.key == key]
        verified = [d for d in candidates if d.status_label == "Verified"]
        unverified = [d for d in candidates if d.status_label not in {"Verified", "Expired"}]
        expired = [d for d in candidates if d.status_label == "Expired"]
        if verified:
            state = "available"
            detail = f"Available: {verified[0].name} (verified)"
        elif unverified:
            state = "needs_verification"
            detail = f"Uploaded but not verified: {unverified[0].name}"
        elif expired:
            state = "expired"
            detail = f"Document expired: {expired[0].name}"
        else:
            state = "missing"
            detail = "No document found in the business profile"
        checks.append({
            "category": key, "requirement": requirement, "state": state, "detail": detail,
            "evidence": f"{tender.reference or tender.external_id} — {requirement[:220]}"
                        + (f" ({tender.detail_url})" if tender.detail_url else ""),
        })
    satisfied = sum(1 for c in checks if c["state"] == "available")
    return checks, round(satisfied / len(checks), 2)


def _eligibility_checks(business: Business, tender: Tender, user_id=None) -> dict:
    mandatory = db.session.query(TenderRequirement).filter(
        TenderRequirement.tender_id == tender.id,
        TenderRequirement.category.in_(["mandatory", "eligibility"]),
    ).order_by(TenderRequirement.id).all()
    if not mandatory:
        return {"status": "unknown", "checks": [], "disqualifiers": [],
                "note": "No explicit mandatory conditions were extracted from the tender."}

    documents = db.session.query(BusinessDocument).filter_by(business_id=business.id).all()
    state = {
        "business": {
            "name": business.registered_name,
            "type": business.business_type,
            "location": business.location,
            "description": business.description,
            "capabilities": [c.value for c in business.capabilities],
            "supplier_categories": [c.name or c.code for c in business.categories],
        },
        "documents": [
            {"name": d.name, "category": d.category.name if d.category else "",
             "status": d.status_label, "ai_metadata": d.ai_metadata}
            for d in documents
        ],
    }
    questions = {}
    for i, req in enumerate(mandatory[:8]):
        questions[f"r{i}"] = {
            "type": "noul",
            "instructions": (
                "Based ONLY on the business information and documents provided, does this business "
                f"satisfy the mandatory tender requirement: {req.description[:500]}?"
            ),
            "criteria": {
                "true": "The provided business information or documents explicitly evidence this requirement",
                "false": "The provided information does not evidence this requirement",
            },
        }
    probabilities: dict[int, float] = {}
    try:
        answers = get_client().decisions(state, questions, user_id=user_id, business_id=business.id)
        for i in range(len(mandatory[:8])):
            ans = answers.get(f"r{i}") or {}
            value = ans.get("noul", ans.get("probability"))
            if isinstance(value, (int, float)):
                probabilities[i] = float(value)
    except CaimexError:
        pass  # status stays unknown — never assume eligibility

    checks = []
    disqualifiers = []
    doc_checks, _ = _document_checks(business, tender)
    missing_categories = {c["category"] for c in doc_checks if c["state"] in {"missing", "expired"}}
    for i, req in enumerate(mandatory):
        p = probabilities.get(i)
        category = _document_category_for(req.description)
        if p is None:
            verdict = "unknown"
            detail = "FambisAi could not assess this requirement — manual verification required."
        elif p >= 0.7:
            verdict = "appears_satisfied"
            detail = f"FambisAi assessment: evidence appears present (confidence {p:.2f})."
        elif p <= 0.25:
            verdict = "requires_verification"
            detail = f"FambisAi found no clear evidence (confidence {p:.2f}). Verify manually."
            if category in missing_categories and p <= 0.15:
                disqualifiers.append({
                    "requirement": req.description[:400],
                    "reason": "Explicit mandatory requirement is not evidenced by the business profile or documents.",
                    "evidence": req.evidence or req.description[:220],
                    "confidence": round(p, 2),
                })
        else:
            verdict = "unknown"
            detail = f"FambisAi assessment inconclusive (confidence {p:.2f}). Manual verification required."
        checks.append({
            "requirement": req.description[:600],
            "verdict": verdict,
            "detail": detail,
            "confidence": round(p, 2) if p is not None else None,
            "evidence": req.evidence or "",
        })

    status = "met" if checks and all(c["verdict"] == "appears_satisfied" for c in checks) else "partial"
    if any(c["verdict"] in {"unknown", "requires_verification"} for c in checks):
        status = "unknown"
    if disqualifiers:
        status = "not_met"

    if status == "unknown":
        # The AI decision endpoint is often unavailable for this key. Fall back to a
        # transparent document-based rule so the card still says something useful.
        core_missing = {"company_registration", "tax_clearance", "praz_registration"} & missing_categories
        if core_missing:
            status = "needs_documents"
            checks.append({
                "requirement": "Core registration documents",
                "verdict": "requires_verification",
                "detail": "Missing or unverified: " + ", ".join(sorted(core_missing)),
                "confidence": None, "evidence": "Checked against your business documents",
            })
        elif doc_checks and not missing_categories:
            status = "appears_eligible"
            checks.append({
                "requirement": "Core registration documents",
                "verdict": "appears_satisfied",
                "detail": "Core documents are verified in your profile",
                "confidence": None, "evidence": "Checked against your business documents",
            })
        else:
            status = "to_confirm"

    notes = {
        "needs_documents": "Core documents are missing or unverified. Confirm with the tender document.",
        "appears_eligible": "Based on your verified documents only — not an official eligibility decision.",
        "to_confirm": "Not enough evidence to judge eligibility. Confirm with the procuring entity.",
    }
    return {"status": status, "checks": checks, "disqualifiers": disqualifiers,
            "note": notes.get(status, "AI interpretation only. Confirm with the procuring entity before submitting.")}


def _chat_relevance(business: Business, tender: Tender) -> float | None:
    """Fallback when the key cannot call the embedding endpoint.

    This is a real FambisAi chat call, clearly labelled as chat-based relevance —
    it is not an embedding similarity and never affects eligibility.
    """
    system = (
        "You assess how well a business profile fits a procurement opportunity. "
        "Return only a JSON object with keys 'score' (a number from 0 to 100) and "
        "'reason' (one short sentence). Base the score only on the supplied text. "
        "A high score means the business appears capable of the stated scope. "
        "Do not infer eligibility, registrations or documents from similarity."
    )
    user = (
        f"BUSINESS PROFILE:\n{_business_text(business)[:7000]}\n\n"
        f"TENDER OPPORTUNITY:\n{_tender_text(tender)[:7000]}"
    )
    try:
        result = get_client().chat_json_result(
            system, user, operation="relevance_scoring", max_tokens=200
        )
        value = float(result["data"].get("score"))
        if 0 <= value <= 100:
            return round(value, 1)
    except (CaimexError, ValueError, TypeError):
        return None
    return None


def _business_relevance(business: Business, tender: Tender, similarity: float | None) -> tuple[float, list[str]]:
    reasons = []
    btokens = _tokens(_business_text(business))
    ttokens = _tokens(_tender_text(tender))
    lexical = 0.0
    if btokens and ttokens:
        lexical = len(btokens & ttokens) / max(1, len(ttokens)) * 100
    llm_score = None
    if similarity is None:
        llm_score = _chat_relevance(business, tender)
    score = similarity * 100 if similarity is not None else (
        llm_score if llm_score is not None else min(lexical * 3, 100)
    )

    code = (tender.supplier_category_code or "").strip().upper()
    if code and any((c.code or "").strip().upper() == code for c in business.categories):
        score += 18
        reasons.append(f"Your registered supplier category matches the tender category ({code}).")
    name = (tender.supplier_category_name or "").lower()
    if name and name in (business.capability_text or "").lower():
        score += 12
        reasons.append("The required supplier category appears in your listed capabilities.")
    loc = (tender.location or "").lower()
    if loc and loc in (business.location or "").lower():
        score += 8
        reasons.append("The delivery location matches your stated area of operation.")
    if similarity is not None:
        reasons.append(
            f"FambisAi semantic similarity between your profile and the tender is {similarity:.0%}."
        )
    elif llm_score is not None:
        reasons.append(
            f"FambisAi chat-based relevance scoring: {llm_score:.0f}% "
            "(embedding endpoint unavailable for this key). This is not an eligibility decision."
        )
    else:
        reasons.append("FambisAi similarity was unavailable; this pre-match uses text overlap only.")
    return round(max(0.0, min(100.0, score)), 1), reasons


def assess_tender(business: Business, tender: Tender, *, user_id=None, force: bool = False) -> Assessment:
    existing = db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=tender.id, is_current=True
    ).first()
    if existing and not force:
        return existing

    analysis = next((a for a in tender.analyses if a.status == "complete"), None)
    if analysis is None:
        try:
            analysis = analyse_tender(tender, user_id=user_id)
        except CaimexError as exc:
            # Still produce a transparent partial assessment rather than a fake one.
            analysis = None

    client = get_client()
    btext = _business_text(business)
    ttext = _tender_text(tender)
    similarity = None
    bvec = _embedding_for("business", business.id, btext, business_id=business.id, user_id=user_id)
    tvec = _embedding_for("tender", tender.id, ttext, tender_id=tender.id, business_id=business.id,
                          user_id=user_id)
    if bvec and tvec:
        similarity = round(_cosine(bvec, tvec), 4)

    rerank_score = None
    try:
        results = client.rerank(btext[:4000], [ttext[:8000]], top_n=1,
                                user_id=user_id, business_id=business.id)
        if results:
            rerank_score = round(float(results[0].get("relevance_score", 0)), 4)
    except CaimexError:
        pass

    relevance, reasons = _business_relevance(business, tender, similarity)
    document_checks, doc_readiness = _document_checks(business, tender)
    eligibility = _eligibility_checks(business, tender, user_id=user_id)

    workspace = next((w for w in tender.workspaces if w.business_id == business.id), None)
    progress = workspace.progress if workspace else 0
    submission = round(0.6 * (doc_readiness or 0) * 100 + 0.4 * progress, 1) if doc_readiness is not None else float(progress)

    if eligibility["disqualifiers"]:
        category = "not_eligible"
    elif relevance >= 70 and doc_readiness is not None and doc_readiness >= 0.6 and eligibility["status"] != "not_met":
        category = "strong"
    elif relevance >= 45:
        category = "potential"
    else:
        category = "low"

    missing = [
        {"category": c["category"], "detail": c["detail"], "requirement": c["requirement"]}
        for c in document_checks if c["state"] in {"missing", "expired", "needs_verification"}
    ]
    actions = []
    for c in document_checks:
        if c["state"] == "missing":
            actions.append(f"Upload a {c['category'].replace('_', ' ')} document to the document centre.")
        elif c["state"] == "needs_verification":
            actions.append(f"Confirm the authenticity of {c['detail']} with an authorised reviewer.")
        elif c["state"] == "expired":
            actions.append(f"Renew the expired document: {c['detail']}.")
    for d in eligibility["disqualifiers"]:
        actions.append(f"Verify the mandatory condition before pursuing this tender: {d['requirement'][:140]}")
    if not actions:
        actions.append("Open the bid workspace and work through the requirement checklist.")
    if not analysis:
        actions.append("FambisAi analysis is unavailable — retry when the service or API key is restored.")

    evidence = []
    for c in document_checks:
        evidence.append(c["evidence"])
    for chk in eligibility["checks"]:
        if chk["evidence"]:
            evidence.append(f"{tender.reference or tender.external_id} — {chk['evidence'][:220]}")
    evidence.append(f"Original source: {tender.detail_url or tender.source_url or 'not recorded'}")

    if existing:
        existing.is_current = False
    assessment = Assessment(
        business_id=business.id,
        tender_id=tender.id,
        analysis_id=analysis.id if analysis else None,
        is_current=True,
        category=category,
        business_relevance=relevance,
        semantic_similarity=similarity,
        rerank_score=rerank_score,
        eligibility_status=eligibility["status"],
        document_readiness=round((doc_readiness or 0) * 100, 1),
        submission_readiness=submission,
        reasons=reasons,
        satisfied=[c for c in document_checks if c["state"] == "available"],
        missing=missing,
        disqualifiers=eligibility["disqualifiers"],
        recommended_actions=actions,
        evidence=evidence,
        model=analysis.served_model if analysis and analysis.served_model else "",
        created_at=utcnow(),
    )
    db.session.add(assessment)
    db.session.commit()
    return assessment


def assess_tenders(business: Business, tenders: list[Tender], *, user_id=None,
                   limit: int = 5) -> list[Assessment]:
    results = []
    pending = [t for t in tenders if not db.session.query(Assessment).filter_by(
        business_id=business.id, tender_id=t.id, is_current=True).first()]
    for tender in pending[:limit]:
        try:
            results.append(assess_tender(business, tender, user_id=user_id))
        except CaimexError:
            continue
    return results


def rerank_tenders(business: Business, tenders: list[Tender], *, user_id=None) -> dict[int, float]:
    if not tenders:
        return {}
    query = _business_text(business)[:4000]
    docs = [_tender_text(t)[:8000] for t in tenders]
    try:
        results = get_client().rerank(query, docs, user_id=user_id, business_id=business.id)
        return {tenders[int(r["index"])].id: float(r.get("relevance_score", 0)) for r in results
                if int(r.get("index", -1)) < len(tenders)}
    except (CaimexError, ValueError, TypeError):
        return {}
