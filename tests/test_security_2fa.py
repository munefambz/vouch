"""Tests for Google Authenticator (TOTP 2FA), security headers, and login rate limiting."""
from __future__ import annotations

import pyotp

from vouch.extensions import db
from vouch.models import User


def test_security_headers_and_removed_debug_route(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert client.get("/api/_rebrand").status_code == 404


def test_google_authenticator_2fa_flow(app, demo_client):
    # 1. Open setup page & extract secret
    setup_get = demo_client.get("/auth/2fa/setup")
    assert setup_get.status_code == 200
    assert b"data:image/png;base64," in setup_get.data

    with demo_client.session_transaction() as sess:
        secret = sess["setup_totp_secret"]
    code = pyotp.TOTP(secret).now()

    # 2. Enable 2FA with valid TOTP code
    enable = demo_client.post("/auth/2fa/setup", data={"code": code}, follow_redirects=True)
    assert enable.status_code == 200
    assert b"Google Authenticator 2FA is now enabled" in enable.data

    # 3. Log out and log back in — should redirect to /auth/2fa
    demo_client.post("/auth/logout")
    login_resp = demo_client.post(
        "/auth/login",
        data={"email": "demo@vouch.local", "password": "DemoPass1234"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302
    assert "/auth/2fa" in login_resp.location

    # 4. Invalid code fails, valid code logs in
    bad = demo_client.post("/auth/2fa", data={"code": "000000"})
    assert b"Invalid 6-digit Google Authenticator code" in bad.data

    good = demo_client.post(
        "/auth/2fa",
        data={"code": pyotp.TOTP(secret).now()},
        follow_redirects=True,
    )
    assert good.status_code == 200
    assert b"Procurement Overview" in good.data or b"Dheshibhodhi" in good.data

    # Cleanup 2FA for other tests
    with app.app_context():
        u = db.session.query(User).filter_by(email="demo@vouch.local").first()
        u.totp_enabled = False
        u.totp_secret = ""
        db.session.commit()


def test_login_rate_limiting(client):
    email = "ratelimit@vouch.local"
    for _ in range(5):
        r = client.post("/auth/login", data={"email": email, "password": "wrongpassword"})
        assert r.status_code == 200
    locked = client.post("/auth/login", data={"email": email, "password": "wrongpassword"})
    assert locked.status_code == 429
    assert b"Too many failed login attempts" in locked.data
