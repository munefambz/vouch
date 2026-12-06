"""Opportunity status colours and clickable KPI cards."""


def test_status_badges_and_kpi_links(demo_client, app):
    from datetime import timedelta

    from bs4 import BeautifulSoup

    from vouch.extensions import db
    from vouch.models import Tender, utcnow
    from vouch.services.tenders import get_or_create_source

    with app.app_context():
        source = get_or_create_source("UI test source", "https://example.invalid")
        for external_id, title, status, days in (
            ("ui-open", "UI OPEN TEST", "Open", 5),
            ("ui-closed", "UI CLOSED TEST", "Open", -5),
            ("ui-published", "UI PUBLISHED TEST", "Published", 5),
        ):
            tender = db.session.query(Tender).filter_by(
                source_id=source.id, external_id=external_id
            ).first()
            if not tender:
                tender = Tender(source_id=source.id, external_id=external_id,
                                import_method="praz_auto")
                db.session.add(tender)
            tender.title = title
            tender.status = status
            tender.closing_date = utcnow() + timedelta(days=days)
        db.session.commit()

    soup = BeautifulSoup(demo_client.get("/opportunities").data, "html.parser")
    found = {}
    for card in soup.select(".opp-card"):
        title_el = card.select_one("h3 a")
        if not title_el:
            continue
        classes = {
            b.get_text(strip=True): " ".join(b.get("class", []))
            for b in card.select("span.badge")
        }
        status = next((v for k, v in classes.items()
                       if k in {"Closed", "Open", "Published", "Imported", "Awarded"}), "")
        found[title_el.get_text(strip=True)] = status
    assert "danger" in found.get("UI CLOSED TEST", "")
    assert "success" in found.get("UI OPEN TEST", "")
    assert "warning" in found.get("UI PUBLISHED TEST", "")

    overview = BeautifulSoup(demo_client.get("/overview").data, "html.parser")
    assert len(overview.select(".kpi-card[data-href]")) >= 3
