"""Notification delivery: in-app first, email when configured.

SMS/WhatsApp are deliberately not claimed — no such integration exists here.
"""
from __future__ import annotations

import html as html_lib
import json
import smtplib
import urllib.error
import urllib.request
from datetime import timedelta
from email.message import EmailMessage

from flask import current_app, url_for

from ..extensions import db
from ..models import (
    Assessment, BusinessDocument, Notification, NotificationPreference, Tender,
    User, utcnow,
)


def _prefs(user_id: int) -> NotificationPreference:
    prefs = db.session.query(NotificationPreference).filter_by(user_id=user_id).first()
    if prefs is None:
        prefs = NotificationPreference(user_id=user_id)
        db.session.add(prefs)
        db.session.commit()
    return prefs


def create_notification(*, user_id: int, business_id: int, tender: Tender,
                        assessment: Assessment, kind: str = "new_opportunity") -> Notification | None:
    prefs = _prefs(user_id)
    if not prefs.in_app_enabled and not prefs.email_enabled:
        return None
    if not prefs.new_opportunity:
        return None
    order = ["strong", "potential", "low", "not_eligible"]
    if order.index(assessment.category) > order.index(prefs.min_match_category):
        return None
    closing = tender.closing_date.strftime("%d %b %Y") if tender.closing_date else "not stated"
    dedupe = f"{user_id}:{tender.id}:{assessment.category}:{closing}"
    existing = db.session.query(Notification).filter_by(dedupe_key=dedupe).first()
    if existing:
        return existing

    payload = {
        "tender_id": tender.id,
        "assessment_id": assessment.id,
        "closing_date": closing,
        "match_category": assessment.category,
        "match_label": assessment.business_relevance,
        "why": (assessment.reasons or [])[:3],
        "satisfied": [s.get("detail") for s in (assessment.satisfied or [])][:3],
        "missing": [m.get("detail") for m in (assessment.missing or [])][:3],
        "next_action": (assessment.recommended_actions or ["Open the opportunity"])[0],
        "entity": tender.procuring_entity,
    }
    note = Notification(
        user_id=user_id,
        business_id=business_id,
        tender_id=tender.id,
        assessment_id=assessment.id,
        kind=kind,
        title=f"{assessment.category.replace('_', ' ').title()} match: {tender.title[:120]}",
        payload=payload,
        dedupe_key=dedupe,
    )
    db.session.add(note)
    db.session.commit()
    return note


def _public_url(endpoint: str, **values) -> str:
    """Build an external URL even when no HTTP request is active."""
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    with current_app.test_request_context(base_url=base or None):
        return url_for(endpoint, _external=True, **values)


def _send_email(to: str, subject: str, body: str, html_body: str | None = None) -> bool:
    cfg = current_app.config
    if not to:
        return False

    # Render (and many hosts) block outbound SMTP. An HTTPS email API works there.
    if cfg.get("EMAIL_PROVIDER", "smtp") == "resend" and cfg.get("RESEND_API_KEY"):
        payload = {
            "from": cfg.get("RESEND_FROM") or cfg["SMTP_FROM"],
            "to": [to],
            "subject": subject,
            "text": body,
        }
        if html_body:
            payload["html"] = html_body
        request = urllib.request.Request(
            "https://api.resend.com/emails",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {cfg['RESEND_API_KEY']}",
                "Content-Type": "application/json",
                # Resend sits behind Cloudflare, which rejects urllib's default UA.
                "User-Agent": "Vouch/1.0 (FambisAi integration)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return 200 <= response.status < 300
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")[:300]
            current_app.logger.warning("Resend delivery failed to %s: %s %s", to, exc, detail)
            return False
        except Exception as exc:
            current_app.logger.warning("Resend delivery failed to %s: %s", to, exc)
            return False

    if not cfg.get("SMTP_HOST"):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["SMTP_FROM"]
    msg["To"] = to
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    try:
        port = int(cfg["SMTP_PORT"])
        if port == 465:
            with smtplib.SMTP_SSL(cfg["SMTP_HOST"], port, timeout=15) as server:
                server.login(cfg["SMTP_USER"], cfg.get("SMTP_PASSWORD", ""))
                server.send_message(msg)
        else:
            with smtplib.SMTP(cfg["SMTP_HOST"], port, timeout=15) as server:
                if cfg.get("SMTP_USER"):
                    server.starttls()
                    server.login(cfg["SMTP_USER"], cfg.get("SMTP_PASSWORD", ""))
                server.send_message(msg)
        return True
    except Exception as exc:
        current_app.logger.warning("Email delivery failed to %s: %s", to, exc)
        return False


def _match_email_html(note: Notification, link: str, settings_link: str) -> str:
    """A polished, self-contained HTML email (no external images or fonts)."""
    p = note.payload or {}
    esc = html_lib.escape

    def bullets(values, empty: str) -> str:
        items = [str(v) for v in (values or []) if v]
        if not items:
            items = [empty]
        return "".join(
            f'<li style="margin:0 0 8px;line-height:1.5;">{esc(item)}</li>' for item in items
        )

    category = esc(str(p.get("match_category") or "match").replace("_", " ").title())
    strong = str(p.get("match_category") or "") == "strong"
    badge_bg = "#d8f5e3" if strong else "#eee7fa"
    badge_fg = "#17603a" if strong else "#4b3684"
    title = esc(str(p.get("title") or note.title))
    entity = esc(str(p.get("entity") or "Not stated"))
    closing = esc(str(p.get("closing_date") or "Not stated"))
    relevance = esc(str(p.get("match_label") or ""))
    action = esc(str(p.get("next_action") or "Review this opportunity"))
    section = (
        '<section style="margin:24px 0 0;">'
        '<div style="font-size:11px;letter-spacing:1.4px;text-transform:uppercase;'
        'color:#8a8a94;font-weight:700;margin-bottom:10px;">{heading}</div>'
        '<ul style="margin:0;padding-left:18px;color:#3b3b44;font-size:14px;">{items}</ul>'
        '</section>'
    )
    return f"""<!doctype html>
<html><body style="margin:0;padding:32px 12px;background:#f5f4f1;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
       style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:20px;
              overflow:hidden;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;">
  <tr><td style="background:#1d1d1f;padding:26px 32px;">
    <div style="color:#ffffff;font-size:22px;font-weight:700;letter-spacing:-0.5px;">Vouch</div>
    <div style="color:#b9b9c2;font-size:12px;margin-top:4px;">Procurement readiness, made simple.</div>
  </td></tr>
  <tr><td style="padding:32px;">
    <div style="display:inline-block;background:{badge_bg};color:{badge_fg};
                padding:7px 14px;border-radius:999px;font-size:12px;font-weight:700;">
      {category} match{f' &middot; {relevance}% relevance' if relevance else ''}
    </div>
    <h1 style="font-size:23px;line-height:1.35;margin:18px 0 10px;color:#1d1d1f;">{title}</h1>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
           style="border:1px solid #eceaf3;border-radius:14px;margin:18px 0;">
      <tr><td style="padding:14px 18px;font-size:13px;color:#7a7a85;width:38%;">Procuring entity</td>
          <td style="padding:14px 18px;font-size:14px;color:#24242a;font-weight:600;">{entity}</td></tr>
      <tr><td style="padding:14px 18px;font-size:13px;color:#7a7a85;border-top:1px solid #eceaf3;">Closing date</td>
          <td style="padding:14px 18px;font-size:14px;color:#24242a;font-weight:600;border-top:1px solid #eceaf3;">{closing}</td></tr>
    </table>
    {section.format(heading='Why this matches you', items=bullets(p.get('why'), 'Mapped to your business profile.'))}
    {section.format(heading='Requirements you already cover', items=bullets(p.get('satisfied'), 'None recorded yet.'))}
    {section.format(heading='Documents still missing or unverified', items=bullets(p.get('missing'), 'None identified.'))}
    <div style="margin:24px 0 0;padding:16px 18px;background:#f0f8f2;border-radius:14px;
                font-size:14px;color:#2c5c3e;">
      <strong>Next step:</strong> {action}
    </div>
    <div style="margin:28px 0 0;">
      <a href="{esc(link)}" style="display:inline-block;background:#1d1d1f;color:#ffffff;
         text-decoration:none;padding:13px 24px;border-radius:999px;font-size:14px;font-weight:700;">
        View this opportunity &rarr;
      </a>
    </div>
  </td></tr>
  <tr><td style="background:#fafaf9;padding:20px 32px;color:#90909a;font-size:11px;line-height:1.6;">
    This is an AI-assisted assessment, not an official procurement decision. Vouch never submits a bid for you.<br>
    You are receiving this because match emails are enabled for your account.
    <a href="{esc(settings_link)}" style="color:#6f6f7a;">Manage notification settings</a>.
  </td></tr>
</table></body></html>"""


def send_pending_emails(limit: int = 20) -> tuple[int, int]:
    sent = failed = 0
    notes = db.session.query(Notification).filter(
        Notification.email_sent_at.is_(None)
    ).order_by(Notification.id).limit(limit).all()
    for note in notes:
        user = db.session.get(User, note.user_id)
        prefs = _prefs(note.user_id)
        if not user or not prefs.email_enabled:
            # Leave it queued: enabling email later should still deliver it.
            continue
        tender = db.session.get(Tender, note.tender_id) if note.tender_id else None
        payload = note.payload or {}
        link = _public_url("tenders.detail", tender_id=tender.id) if tender else ""
        settings_link = _public_url("notifications.settings")
        body = (
            f"{note.title}\n\n"
            f"Procuring entity: {payload.get('entity', 'not stated')}\n"
            f"Closing date: {payload.get('closing_date', 'not stated')}\n"
            f"Match: {payload.get('match_category')} (relevance {payload.get('match_label')}%)\n\n"
            "Why it matches:\n" + "\n".join(f"- {r}" for r in payload.get("why", [])) + "\n\n"
            "Requirements already satisfied:\n" + "\n".join(f"- {r}" for r in payload.get("satisfied", [])) + "\n\n"
            "Missing or unverified documents:\n" + "\n".join(f"- {r}" for r in payload.get("missing", [])) + "\n\n"
            f"Recommended next action: {payload.get('next_action', '')}\n\n"
            f"Open the opportunity: {link}\n\n"
            "This is an AI-assisted assessment, not an official procurement decision.\n"
            "You are receiving this because of your Vouch notification preferences."
        )
        html_body = _match_email_html(note, link, settings_link) if tender else ""
        if _send_email(user.email, note.title, body, html_body):
            note.email_sent_at = utcnow()
            sent += 1
        else:
            failed += 1
    db.session.commit()
    if sent or failed:
        current_app.logger.info("Match emails: sent=%s failed=%s", sent, failed)
    return sent, failed


def notify_new_matches(limit: int | None = None) -> tuple[int, int]:
    """Assess newly synced tenders for every active user and queue match notifications.

    Called by the background monitor after each PRAZ sync, so a match can result
    in an email without anyone opening the app first.
    """
    from ..ai.matching import assess_tenders

    cfg = current_app.config
    if not cfg.get("AUTO_MATCH_NOTIFICATIONS", True):
        return 0, 0
    limit = limit if limit is not None else int(cfg.get("AUTO_MATCH_LIMIT", 5))
    assessed = notified = 0
    for user in db.session.query(User).filter_by(is_active=True).all():
        for membership in user.memberships:
            business = membership.business
            prefs = _prefs(user.id)
            if cfg.get("AUTO_EMAIL_NOTIFICATIONS") and not prefs.email_enabled:
                prefs.email_enabled = True
                db.session.commit()
            if not prefs.new_opportunity or (not prefs.in_app_enabled and not prefs.email_enabled):
                continue
            recent = db.session.query(Tender).order_by(Tender.id.desc()).limit(
                max(limit * 4, 20)
            ).all()
            for assessment in assess_tenders(business, recent, user_id=user.id, limit=limit):
                assessed += 1
                note = create_notification(
                    user_id=user.id, business_id=business.id,
                    tender=assessment.tender, assessment=assessment,
                )
                notified += bool(note)
    return assessed, notified


def send_expiry_reminders() -> int:
    soon = utcnow() + timedelta(days=30)
    docs = db.session.query(BusinessDocument).filter(
        BusinessDocument.expiry_date.isnot(None),
        BusinessDocument.expiry_date <= soon,
        BusinessDocument.expiry_date >= utcnow(),
    ).all()
    count = 0
    for doc in docs:
        for member in doc.business.members:
            dedupe = f"expiry:{doc.id}:{member.user_id}:{doc.expiry_date.date()}"
            if db.session.query(Notification).filter_by(dedupe_key=dedupe).first():
                continue
            db.session.add(Notification(
                user_id=member.user_id,
                business_id=doc.business_id,
                kind="expiry_reminder",
                title=f"Document expiring: {doc.name}",
                payload={"document_id": doc.id, "expiry": doc.expiry_date.strftime("%d %b %Y")},
                dedupe_key=dedupe,
            ))
            count += 1
    db.session.commit()
    return count
