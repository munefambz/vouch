"""Relational model for Vouch.

Business-level isolation is enforced in queries by scoping on business_id;
every user-facing query must pass through the current business.
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_token() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class User(Base, UserMixin):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="user")  # user | admin
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    totp_secret: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_login_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)

    memberships: Mapped[list["BusinessMember"]] = relationship(back_populates="user")
    notifications: Mapped[list["Notification"]] = relationship(back_populates="user")
    notification_prefs: Mapped["NotificationPreference | None"] = relationship(
        back_populates="user", uselist=False
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(back_populates="user")
    ai_usage_logs: Mapped[list["AIUsageLog"]] = relationship(back_populates="user")
    saved_opportunities: Mapped[list["SavedOpportunity"]] = relationship(back_populates="user")
    conversations: Mapped[list["AssistantConversation"]] = relationship(back_populates="user")


class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    registered_name: Mapped[str] = mapped_column(String(255), nullable=False)
    trading_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    registration_number: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    business_type: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    location: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    year_established: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    website: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    contact_email: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    contact_phone: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    onboarding_complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    members: Mapped[list["BusinessMember"]] = relationship(back_populates="business")
    capabilities: Mapped[list["BusinessCapability"]] = relationship(back_populates="business")
    categories: Mapped[list["BusinessSupplierCategory"]] = relationship(back_populates="business")
    preferences: Mapped["BusinessPreference | None"] = relationship(
        back_populates="business", uselist=False
    )
    documents: Mapped[list["BusinessDocument"]] = relationship(back_populates="business")
    assessments: Mapped[list["Assessment"]] = relationship(back_populates="business")
    saved_opportunities: Mapped[list["SavedOpportunity"]] = relationship(back_populates="business")
    workspaces: Mapped[list["BidWorkspace"]] = relationship(back_populates="business")
    notifications: Mapped[list["Notification"]] = relationship(back_populates="business")
    embeddings: Mapped[list["Embedding"]] = relationship(back_populates="business")

    @property
    def display_name(self) -> str:
        return self.trading_name or self.registered_name

    @property
    def capability_text(self) -> str:
        chunks = [self.description, self.business_type, self.location]
        chunks += [c.value for c in self.capabilities]
        chunks += [c.name for c in self.categories]
        return ". ".join(c for c in chunks if c).strip()


class BusinessMember(Base):
    __tablename__ = "business_members"
    __table_args__ = (UniqueConstraint("business_id", "user_id", name="uq_business_user"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(32), default="owner", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    business: Mapped[Business] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")


class BusinessCapability(Base):
    __tablename__ = "business_capabilities"
    __table_args__ = (Index("ix_cap_business_kind", "business_id", "kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # industry | product | service | region | experience | specialisation | project
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)

    business: Mapped[Business] = relationship(back_populates="capabilities")


class BusinessSupplierCategory(Base):
    __tablename__ = "business_supplier_categories"
    __table_args__ = (UniqueConstraint("business_id", "code", name="uq_business_cat"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    business: Mapped[Business] = relationship(back_populates="categories")


class BusinessPreference(Base):
    __tablename__ = "business_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    tender_types: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sectors: Mapped[str] = mapped_column(Text, default="", nullable=False)
    geographies: Mapped[str] = mapped_column(Text, default="", nullable=False)
    capacity_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    business: Mapped[Business] = relationship(back_populates="preferences")


class DocumentCategory(Base):
    __tablename__ = "document_categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    typical_mandatory: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class BusinessDocument(Base):
    __tablename__ = "business_documents"
    __table_args__ = (Index("ix_doc_business_cat", "business_id", "category_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("document_categories.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    upload_date: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    expiry_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(24), default="unverified", nullable=False
    )  # uploaded | unverified | verified | rejected
    verified_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ai_extracted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    business: Mapped[Business] = relationship(back_populates="documents")
    category: Mapped[DocumentCategory | None] = relationship()

    @property
    def status_label(self) -> str:
        if self.verification_status == "verified":
            if self.expiry_date and self.expiry_date < utcnow():
                return "Expired"
            if self.expiry_date and (self.expiry_date - utcnow()).days <= 30:
                return "Expiring soon"
            return "Verified"
        if self.verification_status == "rejected":
            return "Rejected"
        return "Unverified"


class TenderSource(Base):
    __tablename__ = "tender_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    poll_interval_minutes: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    tenders: Mapped[list["Tender"]] = relationship(back_populates="source")


class Tender(Base):
    __tablename__ = "tenders"
    __table_args__ = (
        UniqueConstraint("source_id", "external_id", name="uq_source_external"),
        Index("ix_tender_closing", "closing_date"),
        Index("ix_tender_fingerprint", "fingerprint"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tender_sources.id", ondelete="SET NULL"), nullable=True
    )
    external_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    reference: Mapped[str] = mapped_column(String(255), default="", nullable=False, index=True)
    control_number: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    procuring_entity: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    supplier_category_code: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    supplier_category_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scope: Mapped[str] = mapped_column(Text, default="", nullable=False)
    location: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    procurement_method: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    procurement_class: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    funding_source: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    publish_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closing_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="Open", nullable=False, index=True)
    detail_url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    source_url: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    import_method: Mapped[str] = mapped_column(
        String(32), default="praz_auto", nullable=False
    )  # praz_auto | manual_upload | demo
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    raw_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    document_path: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    document_filename: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    source: Mapped[TenderSource | None] = relationship(back_populates="tenders")
    requirements: Mapped[list["TenderRequirement"]] = relationship(back_populates="tender")
    analyses: Mapped[list["TenderAnalysis"]] = relationship(back_populates="tender")
    assessments: Mapped[list["Assessment"]] = relationship(back_populates="tender")
    embeddings: Mapped[list["Embedding"]] = relationship(back_populates="tender")
    workspaces: Mapped[list["BidWorkspace"]] = relationship(back_populates="tender")


class TenderRequirement(Base):
    __tablename__ = "tender_requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tender_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    # mandatory | eligibility | document | financial | experience | submission | evaluation
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str] = mapped_column(Text, default="", nullable=False)
    origin: Mapped[str] = mapped_column(
        String(24), default="ai_extracted", nullable=False
    )  # portal | ai_extracted | user
    requirement_code: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    analysis_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tender_analyses.id", ondelete="SET NULL"), nullable=True
    )

    tender: Mapped[Tender] = relationship(back_populates="requirements")


class TenderAnalysis(Base):
    __tablename__ = "tender_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tender_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    # pending | complete | failed
    provider: Mapped[str] = mapped_column(String(40), default="caimex", nullable=False)
    model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    served_model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    extracted: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    raw_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    tender: Mapped[Tender] = relationship(back_populates="analyses")


class Assessment(Base):
    __tablename__ = "assessments"
    __table_args__ = (
        Index("ix_assessment_business_tender", "business_id", "tender_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tender_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tender_analyses.id", ondelete="SET NULL"), nullable=True
    )
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    category: Mapped[str] = mapped_column(String(24), default="low", nullable=False, index=True)
    # strong | potential | low | not_eligible
    business_relevance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    semantic_similarity: Mapped[float | None] = mapped_column(Float, nullable=True)
    rerank_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    eligibility_status: Mapped[str] = mapped_column(
        String(24), default="unknown", nullable=False
    )  # met | partial | not_met | unknown
    document_readiness: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    submission_readiness: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reasons: Mapped[list | None] = mapped_column(JSON, nullable=True)
    satisfied: Mapped[list | None] = mapped_column(JSON, nullable=True)
    missing: Mapped[list | None] = mapped_column(JSON, nullable=True)
    disqualifiers: Mapped[list | None] = mapped_column(JSON, nullable=True)
    recommended_actions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    business: Mapped[Business] = relationship(back_populates="assessments")
    tender: Mapped[Tender] = relationship(back_populates="assessments")
    analysis: Mapped[TenderAnalysis | None] = relationship()


class Embedding(Base):
    __tablename__ = "embeddings"
    __table_args__ = (UniqueConstraint("entity_type", "entity_id", "model", name="uq_embedding"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(24), nullable=False)  # business | tender
    entity_id: Mapped[int] = mapped_column(Integer, nullable=False)
    business_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=True
    )
    tender_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=True
    )
    model: Mapped[str] = mapped_column(String(160), nullable=False)
    vector: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_text_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    business: Mapped[Business | None] = relationship(back_populates="embeddings")
    tender: Mapped[Tender | None] = relationship(back_populates="embeddings")


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_notification_dedupe"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tender_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=True
    )
    assessment_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("assessments.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(40), default="new_opportunity", nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="notifications")
    business: Mapped[Business] = relationship(back_populates="notifications")


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    in_app_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    new_opportunity: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    deadline_reminder: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    min_match_category: Mapped[str] = mapped_column(String(24), default="potential", nullable=False)

    user: Mapped[User] = relationship(back_populates="notification_prefs")


class SavedOpportunity(Base):
    __tablename__ = "saved_opportunities"
    __table_args__ = (UniqueConstraint("user_id", "tender_id", name="uq_user_tender"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tender_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    state: Mapped[str] = mapped_column(String(16), default="saved", nullable=False)  # saved|dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship(back_populates="saved_opportunities")
    business: Mapped[Business] = relationship(back_populates="saved_opportunities")


class BidWorkspace(Base):
    __tablename__ = "bid_workspaces"
    __table_args__ = (UniqueConstraint("business_id", "tender_id", name="uq_business_workspace"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tender_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    owner_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    important_dates: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="preparing", nullable=False)
    zig_usd_rate: Mapped[float] = mapped_column(Float, default=26.5, nullable=False)
    contingency_pct: Mapped[float] = mapped_column(Float, default=10.0, nullable=False)
    vat_pct: Mapped[float] = mapped_column(Float, default=15.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    business: Mapped[Business] = relationship(back_populates="workspaces")
    tender: Mapped[Tender] = relationship(back_populates="workspaces")
    tasks: Mapped[list["BidTask"]] = relationship(back_populates="workspace")
    boq_items: Mapped[list["BoqItem"]] = relationship(
        back_populates="workspace", order_by="BoqItem.id"
    )

    @property
    def progress(self) -> int:
        if not self.tasks:
            return 0
        done = sum(1 for t in self.tasks if t.status == "done")
        return int(round(100 * done / len(self.tasks)))


class BidTask(Base):
    __tablename__ = "bid_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("bid_workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(24), default="task", nullable=False)  # document|task
    requirement_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tender_requirements.id", ondelete="SET NULL"), nullable=True
    )
    document_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("business_documents.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="todo", nullable=False)
    due_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    workspace: Mapped[BidWorkspace] = relationship(back_populates="tasks")
    document: Mapped[BusinessDocument | None] = relationship("BusinessDocument")


class BoqItem(Base):
    __tablename__ = "boq_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("bid_workspaces.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_no: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(String(32), default="No", nullable=False)
    quantity: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    supplier_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(12), default="USD", nullable=False)
    cost_unit: Mapped[str] = mapped_column(String(64), default="each", nullable=False)
    boq_units_per_cost_unit: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    markup_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    unit_rate_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_provisional: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_missing_price: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)

    workspace: Mapped[BidWorkspace] = relationship(back_populates="boq_items")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    business_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("businesses.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User | None] = relationship(back_populates="audit_logs")


class AIUsageLog(Base):
    __tablename__ = "ai_usage_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    business_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("businesses.id"), nullable=True)
    provider: Mapped[str] = mapped_column(String(40), default="caimex", nullable=False)
    endpoint: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    operation: Mapped[str] = mapped_column(String(80), default="", nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    served_model: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    request_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="ok", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)

    user: Mapped[User | None] = relationship(back_populates="ai_usage_logs")


class SyncLog(Base):
    __tablename__ = "sync_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("tender_sources.id"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="running", nullable=False)
    tenders_found: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tenders_new: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tenders_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AssistantConversation(Base):
    __tablename__ = "assistant_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("businesses.id", ondelete="SET NULL"), nullable=True
    )
    tender_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("tenders.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), default="New conversation", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    user: Mapped[User] = relationship(back_populates="conversations")
    business: Mapped["Business | None"] = relationship()
    tender: Mapped["Tender | None"] = relationship()
    messages: Mapped[list["AssistantMessage"]] = relationship(back_populates="conversation")


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("assistant_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sources: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    conversation: Mapped[AssistantConversation] = relationship(back_populates="messages")
