"""Scanned documents with no text layer are handled honestly."""


def test_extraction_degrades_for_scanned_file(app):
    from pathlib import Path
    from tempfile import gettempdir

    from vouch.ai.documents import extract_document_metadata
    from vouch.extensions import db
    from vouch.models import Business, BusinessDocument

    path = Path(gettempdir()) / "vouch-empty-scan-test.txt"
    path.write_text("   \n")
    with app.app_context():
        business = db.session.query(Business).first()
        doc = BusinessDocument(
            business_id=business.id, name="Scan.pdf", original_filename="Scan.pdf",
            stored_path=str(path), verification_status="unverified",
        )
        db.session.add(doc)
        db.session.commit()
        metadata = extract_document_metadata(doc, user_id=1)
        assert metadata["_partial"] is True
        assert "No readable text" in metadata["notes"]
        assert doc.ai_metadata["_partial"] is True
        db.session.delete(doc)
        db.session.commit()
    path.unlink(missing_ok=True)
