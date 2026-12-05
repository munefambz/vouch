"""Opportunity feed distinguishes open from past-closing tenders."""


def test_open_and_closed_filters(demo_client, app):
    from datetime import timedelta

    from vouch.extensions import db
    from vouch.models import Tender, utcnow
    from vouch.services.tenders import get_or_create_source

    with app.app_context():
        source = get_or_create_source("Filter test source", "https://example.invalid")
        for external_id, title, days in (
            ("filter-open", "OPEN FILTER TEST TENDER", 7),
            ("filter-closed", "CLOSED FILTER TEST TENDER", -7),
        ):
            tender = db.session.query(Tender).filter_by(
                source_id=source.id, external_id=external_id
            ).first()
            if not tender:
                tender = Tender(source_id=source.id, external_id=external_id,
                                import_method="praz_auto", title=title)
                db.session.add(tender)
            tender.title = title
            tender.status = "Open"
            tender.closing_date = utcnow() + timedelta(days=days)
        db.session.commit()

    open_page = demo_client.get("/opportunities?state=open&q=OPEN%20FILTER%20TEST")
    closed_page = demo_client.get("/opportunities?state=closed&q=CLOSED%20FILTER%20TEST")
    assert open_page.status_code == 200
    assert closed_page.status_code == 200
    assert b"OPEN FILTER TEST TENDER" in open_page.data
    assert b"CLOSED FILTER TEST TENDER" in closed_page.data
    assert b"CLOSED FILTER TEST TENDER" not in open_page.data
    assert b"OPEN FILTER TEST TENDER" not in closed_page.data
