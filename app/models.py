from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FlexibleModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class OfferTemplate(FlexibleModel):
    id: str | None = None
    title: str
    value: str | None = None
    audience: str | None = None
    type: str | None = None


class VoiceProfile(FlexibleModel):
    tone: str | None = None
    register_: str | None = Field(default=None, alias="register")
    code_mix: str | None = None
    vocab_allowed: list[str] = Field(default_factory=list)
    vocab_taboo: list[str] = Field(default_factory=list)
    taboos: list[str] = Field(default_factory=list)


class PeerStats(FlexibleModel):
    scope: str | None = None
    avg_rating: float | None = None
    avg_reviews: int | None = None
    avg_review_count: int | None = None
    avg_ctr: float | None = None


class DigestItem(FlexibleModel):
    id: str
    kind: str | None = None
    title: str
    source: str | None = None
    summary: str | None = None


class ContentItem(FlexibleModel):
    id: str
    title: str
    channel: str | None = None
    body: str | None = None


class SeasonalBeat(FlexibleModel):
    month_range: str | None = None
    month: str | None = None
    note: str


class TrendSignal(FlexibleModel):
    query: str
    delta_yoy: float | None = None


class CategoryContext(FlexibleModel):
    slug: str
    offer_catalog: list[OfferTemplate] = Field(default_factory=list)
    voice: VoiceProfile = Field(default_factory=VoiceProfile)
    peer_stats: PeerStats = Field(default_factory=PeerStats)
    digest: list[DigestItem] = Field(default_factory=list)
    patient_content_library: list[ContentItem] = Field(default_factory=list)
    seasonal_beats: list[SeasonalBeat] = Field(default_factory=list)
    trend_signals: list[TrendSignal] = Field(default_factory=list)


class MerchantContext(FlexibleModel):
    merchant_id: str
    category_slug: str
    identity: dict[str, Any]
    subscription: dict[str, Any]
    performance: dict[str, Any]
    offers: list[dict[str, Any]] = Field(default_factory=list)
    conversation_history: list[dict[str, Any]] = Field(default_factory=list)
    customer_aggregate: dict[str, Any] = Field(default_factory=dict)
    signals: list[str] = Field(default_factory=list)


class CustomerContext(FlexibleModel):
    customer_id: str
    merchant_id: str
    identity: dict[str, Any]
    relationship: dict[str, Any]
    state: Literal["new", "active", "lapsed_soft", "lapsed_hard", "churned"]
    preferences: dict[str, Any]
    consent: dict[str, Any]


class TriggerContext(FlexibleModel):
    id: str
    scope: Literal["merchant", "customer"]
    kind: str
    source: Literal["external", "internal"]
    merchant_id: str
    customer_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    urgency: int = Field(ge=1, le=5)
    suppression_key: str
    expires_at: datetime


class ContextPushRequest(BaseModel):
    scope: str
    context_id: str
    version: int
    payload: dict[str, Any]
    delivered_at: datetime


class ContextAcceptedResponse(BaseModel):
    accepted: Literal[True]
    ack_id: str
    stored_at: datetime


class ContextRejectedResponse(BaseModel):
    accepted: Literal[False]
    reason: str
    current_version: int | None = None
    details: str | None = None


class TickRequest(BaseModel):
    now: datetime
    available_triggers: list[str] = Field(default_factory=list)


class TickAction(BaseModel):
    conversation_id: str
    merchant_id: str
    customer_id: str | None = None
    send_as: Literal["vera", "merchant_on_behalf"]
    trigger_id: str
    template_name: str
    template_params: list[str]
    body: str
    cta: str
    suppression_key: str
    rationale: str


class TickResponse(BaseModel):
    actions: list[TickAction]


class ReplyRequest(BaseModel):
    conversation_id: str
    merchant_id: str | None = None
    customer_id: str | None = None
    from_role: Literal["merchant", "customer"]
    message: str
    received_at: datetime
    turn_number: int


class ReplyResponse(BaseModel):
    action: Literal["send", "wait", "end"]
    body: str | None = None
    cta: str | None = None
    wait_seconds: int | None = None
    rationale: str


class HealthResponse(BaseModel):
    status: Literal["ok"]
    uptime_seconds: int
    contexts_loaded: dict[str, int]


class MetadataResponse(BaseModel):
    team_name: str
    team_members: list[str]
    model: str
    approach: str
    contact_email: str
    version: str
    submitted_at: datetime
