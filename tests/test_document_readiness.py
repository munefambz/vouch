"""Document readiness must work even without an AI requirements extraction."""


def test_readiness_uses_standard_documents(app):
    from vouch.ai.matching import _document_checks
    from vouch.extensions import db
    from vouch.models import Business, Tender
    from vouch.services.tenders import get_or_create_source

    with app.app_context():
        source = get_or_create_source("Readiness test source", "https://example.invalid")
        db.session.query(Tender).filter_by(source_id=source.id, external_id="readiness-test").delete(
            synchronize_session=False
        )
        db.session.commit()
        tender = Tender(
            source_id=source.id, external_id="readiness-test",
            title="Supply of stationery", status="Open", import_method="praz_auto",
            detail_url="https://example.invalid/tender/1",
        )
        db.session.add(tender)
        db.session.commit()

        checks, ratio = _document_checks(db.session.query(Business).first(), tender)
        keys = {c["category"] for c in checks}
        assert {"company_registration", "tax_clearance", "praz_registration"} <= keys
        assert ratio is not None
        db.session.delete(tender)
        db.session.commit()
