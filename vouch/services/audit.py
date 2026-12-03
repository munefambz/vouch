"""Server-side audit and AI usage logging."""
from __future__ import annotations

from flask import has_app_context, has_request_context, request
from flask_login import current_user

from ..extensions import db
from ..models import AIUsageLog, AuditLog, utcnow


def audit(action: str, entity_type: str = "", entity_id="", details: dict | None = None,
          business_id: int | None = None, user_id: int | None = None) -> None:
    if not has_app_context():
        return
    try:
        uid = user_id if user_id is not None else (
            current_user.id if has_request_context() and current_user.is_authenticated else None
        )
        db.session.add(
            AuditLog(
                user_id=uid,
                business_id=business_id,
                action=action,
                entity_type=entity_type,
                entity_id=str(entity_id),
                details=details or {},
                ip_address=(request.remote_addr or "") if has_request_context() else "",
                created_at=utcnow(),
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()


def log_ai_usage(*, endpoint: str, operation: str, model: str, served_model: str = "",
                 prompt_tokens: int = 0, completion_tokens: int = 0, cost: float = 0.0,
                 latency_ms: int = 0, status: str = "ok", error: str = "",
                 request_id: str = "", user_id: int | None = None,
                 business_id: int | None = None) -> None:
    """Usage is recorded from real gateway responses only. Never fabricate metrics."""
    if not has_app_context():
        return
    try:
        if user_id is None and has_request_context() and current_user.is_authenticated:
            user_id = current_user.id
        db.session.add(
            AIUsageLog(
                user_id=user_id,
                business_id=business_id,
                provider="caimex",
                endpoint=endpoint,
                operation=operation,
                model=model,
                served_model=served_model or model,
                request_id=request_id,
                prompt_tokens=prompt_tokens or 0,
                completion_tokens=completion_tokens or 0,
                cost_usd=cost or 0.0,
                latency_ms=latency_ms or 0,
                status=status,
                error=error[:2000],
                created_at=utcnow(),
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
