"""Environment-based configuration for Vouch. Secrets live only on the server."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-insecure-secret-change-me")
    _raw_db = os.getenv("DATABASE_URL", "sqlite:///instance/vouch.db")
    if _raw_db.startswith("postgres://"):
        _raw_db = _raw_db.replace("postgres://", "postgresql+psycopg://", 1)
    elif _raw_db.startswith("postgresql://"):
        _raw_db = _raw_db.replace("postgresql://", "postgresql+psycopg://", 1)
    SQLALCHEMY_DATABASE_URI = _raw_db
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    MAX_CONTENT_LENGTH = 15 * 1024 * 1024  # 15 MB upload cap

    # CAIMEX
    CAIMEX_API_KEY = os.getenv("CAIMEX_API_KEY", "").strip()
    CAIMEX_BASE_URL = os.getenv("CAIMEX_BASE_URL", "https://api.caimex.ai/v1").rstrip("/")
    CAIMEX_CHAT_MODEL = os.getenv("CAIMEX_CHAT_MODEL", "caimex/auto")
    CAIMEX_EMBEDDING_MODEL = os.getenv("CAIMEX_EMBEDDING_MODEL", "bge-m3")
    CAIMEX_RERANK_MODEL = os.getenv("CAIMEX_RERANK_MODEL", "bge-reranker-v2-m3")
    CAIMEX_TIMEOUT = int(os.getenv("CAIMEX_TIMEOUT", "30"))
    CAIMEX_MAX_RETRIES = int(os.getenv("CAIMEX_MAX_RETRIES", "2"))

    # PRAZ source adapter
    PRAZ_ENABLED = _bool("PRAZ_ENABLED", True)
    PRAZ_POLL_MINUTES = int(os.getenv("PRAZ_POLL_MINUTES", "15"))
    PRAZ_MAX_PAGES = int(os.getenv("PRAZ_MAX_PAGES", "3"))
    PRAZ_USER_AGENT = os.getenv(
        "PRAZ_USER_AGENT", "VouchTenderMonitor/1.0 (+procurement-readiness-platform)"
    )
    # Optional CA bundle override. By default the adapter uses the self-contained
    # root + intermediate bundle shipped for PRAZ's incomplete TLS chain.
    PRAZ_CA_BUNDLE = os.getenv("PRAZ_CA_BUNDLE", "") or True
    # If Python's TLS stack cannot verify the chain, retry with `curl` using the
    # same CA bundle (still verified — never -k/--insecure).
    PRAZ_CURL_FALLBACK = _bool("PRAZ_CURL_FALLBACK", True)
    PRAZ_BULLETIN_URL = "https://egp.praz.org.zw/Indexes/index"
    PRAZ_DETAIL_URL = "https://egp.praz.org.zw/Indexes/viewLiveTenderDetails/{id}"

    # Email
    SMTP_HOST = os.getenv("SMTP_HOST", "")
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USER = os.getenv("SMTP_USER", "")
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    SMTP_FROM = os.getenv("SMTP_FROM", "Vouch <no-reply@vouch.local>")
    # Render blocks outbound SMTP, so an HTTPS email API can be used instead.
    EMAIL_PROVIDER = os.getenv("EMAIL_PROVIDER", "smtp").strip().lower()
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
    RESEND_FROM = os.getenv("RESEND_FROM", "") or SMTP_FROM
    # Absolute base URL used in notification emails (links must work outside a request).
    PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    # Assess newly synced tenders and queue match notifications without a browser session.
    AUTO_MATCH_NOTIFICATIONS = _bool("AUTO_MATCH_NOTIFICATIONS", True)
    AUTO_MATCH_LIMIT = int(os.getenv("AUTO_MATCH_LIMIT", "5"))
    # Opt active users into match emails (otherwise notification preferences default to off).
    AUTO_EMAIL_NOTIFICATIONS = _bool("AUTO_EMAIL_NOTIFICATIONS", False)
    # Match assessments and alert emails run once a day by default instead of on
    # every sync tick (which wastes AI credits and floods inboxes).
    MATCH_DIGEST_ENABLED = _bool("MATCH_DIGEST_ENABLED", True)
    MATCH_DIGEST_HOUR = int(os.getenv("MATCH_DIGEST_HOUR", "8"))
    MATCH_DIGEST_TZ = os.getenv("MATCH_DIGEST_TZ", "Africa/Harare")

    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER", str(BASE_DIR / "instance" / "uploads"))
    REDIS_URL = os.getenv("REDIS_URL", "").strip()

    TESTING = False
    WTF_CSRF_ENABLED = False  # No Flask-WTF; CSRF handled explicitly for state-changing routes
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
