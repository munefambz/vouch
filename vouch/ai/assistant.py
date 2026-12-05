"""Context-grounded Vouch AI assistant (AI-powered)."""
from __future__ import annotations

from ..extensions import db
from ..models import Assessment, AssistantConversation, AssistantMessage, Tender, utcnow
from .client import get_client

SYSTEM = """You are the Vouch AI assistant, embedded in a procurement-readiness platform for Zimbabwean SMEs.
You help business owners understand tender requirements, procurement terminology, their eligibility assessment,
document gaps and the steps needed to prepare a bid.

Grounding rules:
- Use ONLY the platform context supplied by Vouch and the conversation history. If the answer is not in the
  context, say clearly that the information is not available in Vouch and suggest where the user can find it.
- Never fabricate tender requirements, documents, deadline dates or business facts.
- Never present an AI assessment as an official procurement decision. Tell the user to confirm with the procuring entity.
- Distinguish facts extracted from the tender from AI interpretation.
- Be practical, concise and specific. Refer to the user's business by name when helpful.
- Include a short "Sources" line listing the context items you relied on, or "No Vouch source available" if none.
"""


def build_context(conversation: AssistantConversation) -> tuple[str, list[str]]:
    sources = []
    lines = []
    business = conversation.business
    if business:
        lines.append(f"BUSINESS PROFILE: {business.display_name}")
        lines.append(f"Registered name: {business.registered_name}; type: {business.business_type}; location: {business.location}")
        lines.append(f"Description: {business.description}")
        caps = [f"{c.kind}: {c.value}" for c in business.capabilities]
        cats = [f"{c.code} {c.name}".strip() for c in business.categories]
        if caps:
            lines.append("Capabilities: " + "; ".join(caps))
        if cats:
            lines.append("Supplier categories: " + "; ".join(cats))
        sources.append(f"Business profile: {business.display_name}")

        docs = business.documents[:30]
        if docs:
            lines.append("DOCUMENTS:")
            for d in docs:
                lines.append(f"- {d.name} | category: {d.category.name if d.category else 'uncategorised'} | status: {d.status_label} | expiry: {d.expiry_date or 'not recorded'}")
            sources.append(f"{len(docs)} business documents")
        else:
            lines.append("DOCUMENTS: none uploaded")

        prefs = business.preferences
        if prefs:
            lines.append(f"PREFERENCES: tender types: {prefs.tender_types}; sectors: {prefs.sectors}; geographies: {prefs.geographies}; capacity: {prefs.capacity_notes}")

    tender = conversation.tender
    if tender:
        lines.append(f"TENDER: {tender.title} ({tender.reference or tender.external_id})")
        lines.append(f"Procuring entity: {tender.procuring_entity}; closing: {tender.closing_date}; status: {tender.status}")
        lines.append(f"Description: {tender.description[:2500]}")
        lines.append(f"Scope: {tender.scope[:2500]}")
        lines.append(f"Source: {tender.detail_url or tender.source_url or 'not recorded'}")
        sources.append(f"Tender: {tender.reference or tender.external_id}")
        analysis = next((a for a in tender.analyses if a.status == "complete"), None)
        if analysis and analysis.extracted:
            lines.append("AI-EXTRACTED TENDER REQUIREMENTS (interpretation, verify with procuring entity):")
            for key in ("mandatory_requirements", "submission_documents", "financial_requirements",
                        "experience_requirements", "evaluation_criteria", "submission_deadline"):
                value = analysis.extracted.get(key)
                if value:
                    lines.append(f"{key}: {str(value)[:2500]}")
            sources.append(f"AI analysis #{analysis.id}")
        assessment = next((a for a in tender.assessments if a.business_id == business.id and a.is_current), None) if business else None
        if assessment:
            lines.append(f"ASSESSMENT (AI interpretation): category={assessment.category}, "
                         f"relevance={assessment.business_relevance}, eligibility={assessment.eligibility_status}, "
                         f"document readiness={assessment.document_readiness}%")
            lines.append("Reasons: " + "; ".join(assessment.reasons or []))
            lines.append("Missing: " + "; ".join(str(m.get("detail", "")) for m in (assessment.missing or [])))
            lines.append("Recommended actions: " + "; ".join(assessment.recommended_actions or []))
            sources.append(f"Assessment #{assessment.id}")
    else:
        # General chat: include top assessments and recent open tenders so FambisAi can recommend fits.
        assessments = (
            db.session.query(Assessment)
            .filter_by(business_id=business.id, is_current=True)
            .order_by(Assessment.business_relevance.desc())
            .limit(12)
            .all()
            if business
            else []
        )
        amap = {a.tender_id: a for a in assessments}
        tenders = (
            db.session.query(Tender)
            .order_by(Tender.closing_date.asc().nullslast(), Tender.created_at.desc())
            .limit(20)
            .all()
        )
        if tenders:
            lines.append("AVAILABLE OPPORTUNITIES IN VOUCH:")
            for t in tenders:
                a = amap.get(t.id)
                closing = t.closing_date.strftime("%Y-%m-%d") if t.closing_date else "TBA"
                base_line = f"- [{t.reference or t.external_id}] {t.title} | Entity: {t.procuring_entity or 'TBA'} | Closes: {closing} | Status: {t.status}"
                if a:
                    base_line += (
                        f" | Assessment: {a.category} (relevance {int(a.business_relevance)}%, "
                        f"docs {int(a.document_readiness)}%)"
                    )
                if t.description:
                    base_line += f" | Summary: {t.description[:220]}"
                lines.append(base_line)
            sources.append(f"{len(tenders)} Vouch opportunities")
    return "\n".join(lines)[:22000], sources


def answer(
    conversation: AssistantConversation,
    question: str,
    *,
    user_id: int | None = None,
    attachment_name: str | None = None,
    attachment_text: str | None = None,
) -> AssistantMessage:
    client = get_client()
    context, sources = build_context(conversation)
    history = db.session.query(AssistantMessage).filter_by(conversation_id=conversation.id).order_by(
        AssistantMessage.id
    ).all()[-10:]
    messages = [{"role": "system", "content": SYSTEM}]
    if context:
        messages.append({"role": "system", "content": "VOUCH PLATFORM CONTEXT:\n" + context})
    if attachment_name and attachment_text:
        messages.append({
            "role": "system",
            "content": f"USER-ATTACHED DOCUMENT ({attachment_name}):\n{attachment_text[:12000]}",
        })
        sources.append(f"Attached file: {attachment_name}")
    for m in history:
        messages.append({"role": m.role, "content": m.content})
    messages.append({"role": "user", "content": question})

    try:
        result = client.chat(messages, operation="assistant", user_id=user_id,
                             business_id=conversation.business_id, temperature=0.2, max_tokens=900)
        content = result["content"].strip() or "AI returned an empty response. Please try again."
    except Exception as exc:
        content = (
            "The AI assistant is unavailable right now. I cannot answer without the AI service. "
            f"Details: {str(exc)[:300]}"
        )
        sources = []
    reply = AssistantMessage(
        conversation_id=conversation.id,
        role="assistant",
        content=content,
        sources=sources,
        created_at=utcnow(),
    )
    db.session.add(reply)
    conversation.updated_at = utcnow()
    db.session.commit()
    return reply
