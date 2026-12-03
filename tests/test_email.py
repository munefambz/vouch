"""Notification email rendering and link generation."""


def test_public_url_uses_configured_base(app):
    from vouch.services.notifications import _public_url

    original = app.config.get("PUBLIC_BASE_URL", "")
    app.config["PUBLIC_BASE_URL"] = "https://vouch.example"
    try:
        with app.app_context():
            assert _public_url("tenders.detail", tender_id=7) == \
                "https://vouch.example/tenders/7"
    finally:
        app.config["PUBLIC_BASE_URL"] = original


def test_match_email_is_styled_and_escaped(app):
    from types import SimpleNamespace

    from vouch.services.notifications import _match_email_html

    note = SimpleNamespace(
        title="Strong match: Office chairs",
        payload={
            "match_category": "strong", "match_label": "88",
            "title": "Supply & install <chairs> for offices",
            "entity": "Grain Marketing Board", "closing_date": "10 Dec 2026",
            "why": ["Furniture manufacturing", "Harare delivery"],
            "satisfied": ["Company registration"], "missing": ["Tax clearance"],
            "next_action": "Verify your documents",
        },
    )
    with app.app_context():
        html = _match_email_html(note, "https://vouch.example/tenders/7",
                                 "https://vouch.example/settings")
    assert "View this opportunity" in html
    assert "Supply &amp; install &lt;chairs&gt; for offices" in html
    assert "Strong match" in html
    assert "https://vouch.example/tenders/7" in html
    assert "<script" not in html.lower()
