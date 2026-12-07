"""Vouch AI assistant UI and JSON endpoint."""
from __future__ import annotations

from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..ai.assistant import answer
from ..extensions import db
from ..models import AssistantConversation, AssistantMessage, utcnow
from ..services.audit import audit
from ..services.cache import cache_get, cache_set
from ..services.files import UploadError, extract_text, save_upload
from .helpers import current_business

assistant_bp = Blueprint("assistant", __name__, url_prefix="/assistant")


@assistant_bp.route("")
@login_required
def index():
    conversations = db.session.query(AssistantConversation).filter_by(
        user_id=current_user.id
    ).order_by(AssistantConversation.updated_at.desc()).all()
    conv_id = request.args.get("c", type=int)
    active = next((c for c in conversations if c.id == conv_id), None) or (conversations[0] if conversations else None)
    if active is None:
        # Always open a chat so the composer is present, like a ChatGPT workspace.
        active = AssistantConversation(
            user_id=current_user.id,
            business_id=current_business().id if current_business() else None,
            title="New conversation",
            created_at=utcnow(),
        )
        db.session.add(active)
        db.session.commit()
        return redirect(url_for("assistant.index", c=active.id))
    messages = []
    if active:
        messages = db.session.query(AssistantMessage).filter_by(
            conversation_id=active.id
        ).order_by(AssistantMessage.id).all()
    return render_template("assistant/index.html", conversations=conversations,
                           active=active, messages=messages)


@assistant_bp.route("/new", methods=["POST"])
@login_required
def new_conversation():
    tender_id = request.form.get("tender_id", type=int)
    conv = AssistantConversation(
        user_id=current_user.id,
        business_id=current_business().id if current_business() else None,
        tender_id=tender_id if tender_id else None,
        title=(request.form.get("title") or "New conversation")[:200],
        created_at=utcnow(),
    )
    db.session.add(conv)
    db.session.commit()
    audit("assistant.conversation.create", "conversation", conv.id)
    return redirect(url_for("assistant.index", c=conv.id))


@assistant_bp.route("/<int:conv_id>/ask", methods=["POST"])
@login_required
def ask(conv_id: int):
    conv = db.session.get(AssistantConversation, conv_id)
    if not conv or conv.user_id != current_user.id:
        abort(404)

    attachment_name = None
    attachment_text = None
    if request.content_type and "multipart/form-data" in request.content_type:
        question = (request.form.get("question") or "").strip()[:4000]
        uploaded = request.files.get("file")
        if uploaded and uploaded.filename:
            try:
                saved = save_upload(uploaded, prefix="chat")
                attachment_name = saved["original_filename"]
                txt_key = f"file_txt:{saved['sha256']}"
                attachment_text = cache_get(txt_key)
                if attachment_text is None:
                    attachment_text = extract_text(saved["stored_path"], limit=12000)
                    if attachment_text:
                        cache_set(txt_key, attachment_text, ttl_seconds=3600)
                if not attachment_text:
                    attachment_text = "(No readable text could be extracted from this file.)"
            except UploadError as exc:
                return jsonify({"error": str(exc)}), 400
    else:
        question = (request.get_json(silent=True) or {}).get("question", "").strip()[:4000]

    if not question and not attachment_name:
        return jsonify({"error": "Empty question"}), 400
    if not question and attachment_name:
        question = f"Please review the attached file ({attachment_name}) and summarise key points for my bid."

    stored_user_msg = f"{question}\n[Attached: {attachment_name}]" if attachment_name else question
    db.session.add(AssistantMessage(conversation_id=conv.id, role="user", content=stored_user_msg,
                                    created_at=utcnow()))
    db.session.commit()
    reply = answer(
        conv,
        question,
        user_id=current_user.id,
        attachment_name=attachment_name,
        attachment_text=attachment_text,
    )
    from ..services.rich_text import render_markdown

    return jsonify({
        "content": reply.content,
        "html": render_markdown(reply.content),
        "sources": reply.sources or [],
    })
