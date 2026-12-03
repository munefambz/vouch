"""Pipeline tests with an in-test CAIMEX double.

This double exists only to verify parsing, validation and persistence logic.
The application itself never substitutes synthetic responses for real CAIMEX calls.
"""
import json

import pytest


@pytest.fixture
def fake_caimex(app, monkeypatch):
    from vouch.ai import client as cmod

    fake = cmod.CaimexClient(app)
    fake.api_key = "sk-or-test-only"
    monkeypatch.setattr(cmod, "_client", fake)

    extraction = {
        "tender_reference": "DEMO/ZIM/2026/001",
        "procuring_entity": "DEMO PROCURING ENTITY (fictional)",
        "tender_title": "Supply of office furniture",
        "scope_of_work": "Supply and delivery of office furniture",
        "products_services": ["Office desks", "Office chairs"],
        "mandatory_requirements": [
            {"description": "Valid tax clearance certificate", "evidence": "Bidders must attach a valid tax clearance certificate."},
            {"description": "PRAZ supplier registration", "evidence": "Bidders must be registered with PRAZ."},
        ],
        "required_registrations": [{"description": "Company registration certificate", "evidence": "Certificate of incorporation required."}],
        "submission_documents": [{"description": "Tax clearance certificate", "evidence": "Must be attached."}],
        "financial_requirements": [],
        "experience_requirements": [{"description": "Similar contracts in last 3 years", "evidence": "Provide reference letters."}],
        "submission_deadline": "20 Dec 2026",
        "evaluation_criteria": ["Price", "Experience"],
        "summary": "Furniture supply opportunity in Harare.",
        "confidence_notes": "No ambiguity in the demonstration source.",
    }

    def fake_request(endpoint, payload, **kwargs):
        if endpoint.startswith("/models"):
            return {"data": [
                {"id": "caimex/auto", "kind": "chat", "capabilities": ["chat"]},
                {"id": "bge-m3", "kind": "embedding", "capabilities": ["embeddings"]},
                {"id": "bge-reranker-v2-m3", "kind": "rerank", "capabilities": ["rerank"]},
            ]}
        if endpoint == "/chat/completions":
            messages = payload.get("messages", [])
            prompt = messages[-1].get("content", "")
            if "metadata" in prompt.lower():
                content = json.dumps({"document_type": "Tax clearance", "issuer": "", "reference_number": "",
                                      "issue_date": "", "expiry_date": "", "business_name": "", "notes": "AI extracted"})
            elif "assistant" in str(messages[0].get("content", "")).lower():
                content = "Based on Vouch context, upload your tax clearance certificate. Sources: Business profile"
            else:
                content = json.dumps(extraction)
            return {"choices": [{"message": {"content": content}}],
                    "model": "test-model", "usage": {"prompt_tokens": 10, "completion_tokens": 20},
                    "caimex_routing": {"served_model": "test-model"}}
        if endpoint == "/embeddings":
            texts = payload["input"]
            return {"data": [{"index": i, "embedding": [0.1, 0.2, 0.3]} for i in range(len(texts))]}
        if endpoint == "/rerank":
            return {"results": [{"index": i, "relevance_score": 0.75} for i in range(len(payload["documents"]))]}
        if endpoint == "/decisions":
            return {"answers": {key: {"noul": 0.9} for key in payload["questions"]}}
        raise AssertionError(f"Unexpected endpoint {endpoint}")

    monkeypatch.setattr(fake, "_request", fake_request)
    return fake


def test_extraction_and_assessment_pipeline(app, fake_caimex):
    from vouch.ai.extraction import analyse_tender
    from vouch.ai.matching import assess_tender
    from vouch.extensions import db
    from vouch.models import Assessment, Business, Tender, TenderRequirement

    with app.test_request_context():
        tender = db.session.query(Tender).filter_by(is_demo=True).first()
        business = db.session.query(Business).filter_by(is_demo=True).first()
        analysis = analyse_tender(tender, user_id=None)
        assert analysis.status == "complete"
        assert analysis.served_model == "test-model"
        assert analysis.extracted["tender_reference"] == "DEMO/ZIM/2026/001"
        reqs = db.session.query(TenderRequirement).filter_by(tender_id=tender.id).all()
        assert any(r.category == "mandatory" for r in reqs)

        assessment = assess_tender(business, tender, force=True)
        assert assessment.category in {"strong", "potential", "low", "not_eligible"}
        assert assessment.business_relevance > 0
        assert assessment.document_readiness >= 0
        assert isinstance(assessment.reasons, list)
        assert isinstance(assessment.recommended_actions, list)
        assert db.session.query(Assessment).filter_by(business_id=business.id, tender_id=tender.id).count() >= 1


def test_document_metadata_does_not_verify(app, fake_caimex):
    from vouch.ai.documents import extract_document_metadata
    from vouch.extensions import db
    from vouch.models import BusinessDocument

    with app.test_request_context():
        doc = db.session.query(BusinessDocument).first()
        before = doc.verification_status
        metadata = extract_document_metadata(doc, user_id=None)
        assert metadata["document_type"] == "Tax clearance"
        assert doc.verification_status == before
