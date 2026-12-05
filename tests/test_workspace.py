"""Workspace pages with mapped documents must render without errors."""


def test_workspace_with_mapped_document(demo_client, app):
    from vouch.extensions import db
    from vouch.models import (
        BidTask, BidWorkspace, Business, BusinessDocument, Tender,
    )
    from vouch.services.tenders import get_or_create_source

    with app.app_context():
        source = get_or_create_source("Workspace test source", "https://example.invalid")
        tender = db.session.query(Tender).filter_by(
            source_id=source.id, external_id="workspace-mapped-doc"
        ).first()
        if not tender:
            tender = Tender(source_id=source.id, external_id="workspace-mapped-doc",
                            title="Test tender", status="Open", import_method="praz_auto")
            db.session.add(tender)
            db.session.commit()
        business_id = db.session.query(Business).first().id
        workspace = db.session.query(BidWorkspace).filter_by(
            business_id=business_id, tender_id=tender.id
        ).first()
        if not workspace:
            workspace = BidWorkspace(business_id=business_id, tender_id=tender.id,
                                     owner_user_id=1, status="preparing")
            db.session.add(workspace)
            db.session.commit()
        document = db.session.query(BusinessDocument).filter_by(business_id=business_id).first()
        task = db.session.query(BidTask).filter_by(workspace_id=workspace.id).first()
        if not task:
            task = BidTask(workspace_id=workspace.id, title="Map a document", kind="document")
            db.session.add(task)
        task.document_id = document.id if document else None
        db.session.commit()
        tender_id, workspace_id = tender.id, workspace.id

    response = demo_client.get(f"/workspace/{tender_id}")
    assert response.status_code == 200
