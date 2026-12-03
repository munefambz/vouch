import os
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///instance/test_vouch.db"
os.environ["PRAZ_ENABLED"] = "false"

import pytest

from app import app as flask_app


@pytest.fixture(scope="session")
def app():
    # Tests must never spend real CAIMEX credits or depend on live AI state.
    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=False, CAIMEX_API_KEY="")
    with flask_app.app_context():
        runner = flask_app.test_cli_runner()
        runner.invoke(args=["seed-demo"])
    return flask_app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def demo_client(app):
    c = app.test_client()
    response = c.post("/auth/login", data={
        "email": "demo@vouch.local", "password": "DemoPass1234",
    }, follow_redirects=True)
    assert response.status_code == 200
    return c


@pytest.fixture
def admin_client(app):
    c = app.test_client()
    response = c.post("/auth/login", data={
        "email": "admin@vouch.local", "password": "AdminPass1234",
    }, follow_redirects=True)
    assert response.status_code == 200
    return c
