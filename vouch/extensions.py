"""Flask/SQLAlchemy wiring without extra ORM layers."""
from __future__ import annotations

from flask import g
from flask_login import LoginManager
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import scoped_session, sessionmaker

login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message = "Please sign in to continue."
login_manager.login_message_category = "info"

_engine = None
_session_factory = None


class _DBProxy:
    @property
    def session(self):
        if _session_factory is None:
            raise RuntimeError("Database is not initialised")
        if "db_session" not in g:
            g.db_session = _session_factory()
        return g.db_session


db = _DBProxy()


def init_db(app) -> None:
    global _engine, _session_factory
    _engine = create_engine(
        app.config["SQLALCHEMY_DATABASE_URI"],
        pool_pre_ping=True,
        future=True,
        connect_args={"check_same_thread": False}
        if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite")
        else {},
    )
    _session_factory = scoped_session(sessionmaker(bind=_engine, expire_on_commit=False))

    @app.teardown_appcontext
    def remove_session(exception=None):
        session = g.pop("db_session", None)
        if session is not None:
            session.close()

    from vouch.models import Base  # imported lazily so models can import db

    Base.metadata.create_all(_engine)
    _ensure_columns(_engine)


def _ensure_columns(engine) -> None:
    """Safely add new columns to existing SQLite/Postgres tables without a full migration tool."""
    insp = inspect(engine)
    additions = {
        "users": [
            ("totp_secret", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("totp_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ],
        "tender_requirements": [
            ("requirement_code", "VARCHAR(32) NOT NULL DEFAULT ''"),
            ("page_number", "INTEGER"),
        ],
        "bid_workspaces": [
            ("zig_usd_rate", "FLOAT NOT NULL DEFAULT 26.5"),
            ("contingency_pct", "FLOAT NOT NULL DEFAULT 10.0"),
            ("vat_pct", "FLOAT NOT NULL DEFAULT 15.0"),
        ],
    }
    with engine.begin() as conn:
        for table, cols in additions.items():
            if not insp.has_table(table):
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for col_name, col_def in cols:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}"))


def get_engine():
    return _engine
