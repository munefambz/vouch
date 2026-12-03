"""Regression tests for importing real PRAZ data into size-limited columns."""


def test_long_praz_fields_fit_database_columns(app):
    from vouch.extensions import db
    from vouch.models import Tender
    from vouch.services.tenders import get_or_create_source, upsert_tender

    with app.app_context():
        source = get_or_create_source("PRAZ test source", "https://example.invalid")
        db.session.query(Tender).filter_by(
            source_id=source.id, external_id="test-long-fields"
        ).delete(synchronize_session=False)
        db.session.commit()

        tender, is_new, _ = upsert_tender({
            "external_id": "test-long-fields",
            "title": "T" * 700,
            "procuring_entity": "E" * 400,
            "supplier_category_name": "Category: " + "x" * 500,
            "detail_url": "https://example.invalid/" + "d" * 700,
        }, source=source)

        assert is_new
        assert len(tender.title) == 500
        assert len(tender.procuring_entity) == 300
        assert len(tender.supplier_category_name) == 255
        assert len(tender.detail_url) == 600
