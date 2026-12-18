"""Smoke tests for the complete Vouch workflow shell."""


def test_public_pages(client):
    assert client.get("/").status_code == 200
    assert client.get("/auth/login").status_code == 200
    assert client.get("/auth/register").status_code == 200
    assert client.get("/api/health").json["status"] == "ok"


def test_login_and_workspace_pages(demo_client):
    paths = [
        "/overview", "/opportunities", "/documents", "/compliance", "/workspace",
        "/assistant", "/notifications", "/settings", "/business", "/business/edit",
        "/tenders/1", "/api/summary", "/api/opportunities",
    ]
    for path in paths:
        response = demo_client.get(path, follow_redirects=True)
        assert response.status_code == 200, f"{path} returned {response.status_code}"


def test_dashboard_requires_login(client):
    assert client.get("/overview", follow_redirects=False).status_code in (302, 401)
    m = client.get("/muridzi", follow_redirects=False)
    assert m.status_code == 302
    assert "/muridzi/login" in m.location


def test_admin_pages(admin_client):
    for path in ["/muridzi", "/muridzi/import", "/muridzi/logs", "/muridzi/status"]:
        response = admin_client.get(path)
        assert response.status_code == 200, f"{path} returned {response.status_code}"
    assert admin_client.get("/admin").status_code == 404


def test_demo_guard(admin_client):
    # A non-admin cannot open the admin area.
    from app import app

    c = app.test_client()
    c.post("/auth/login", data={"email": "demo@vouch.local", "password": "DemoPass1234"})
    assert c.get("/muridzi").status_code == 403


def test_no_fake_ai_when_unconfigured(demo_client):
    # No CAIMEX key in test environment: analysis must report failure, not invent data.
    response = demo_client.post("/tenders/1/analyse", follow_redirects=True)
    assert response.status_code == 200
    assert b"CAIMEX is not configured" in response.data or b"not configured" in response.data


def test_assistant_degrades_gracefully(demo_client):
    from app import app

    with app.test_request_context():
        from vouch.extensions import db
        from vouch.models import AssistantConversation, BusinessMember, User

        user = db.session.query(User).filter_by(email="demo@vouch.local").first()
        member = db.session.query(BusinessMember).filter_by(user_id=user.id).first()
        conv = AssistantConversation(user_id=user.id, title="Test", business_id=member.business_id)
        db.session.add(conv)
        db.session.commit()
        conv_id = conv.id
    response = demo_client.post(f"/assistant/{conv_id}/ask", json={"question": "What am I missing?"})
    assert response.status_code == 200
    assert "unavailable" in response.json["content"].lower()


def test_caimex_client_reports_no_key(app):
    from vouch.ai.client import CaimexClient, CaimexError

    client = CaimexClient(app)
    assert client.configured is False
    try:
        client.chat([{"role": "user", "content": "hi"}], operation="test")
    except CaimexError as exc:
        assert "not configured" in str(exc)
    else:
        raise AssertionError("Expected CaimexError")
