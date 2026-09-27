from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.composer import compose_action_from_decision, compose_reply
from app.models import (
    ContextAcceptedResponse,
    ContextPushRequest,
    ContextRejectedResponse,
    HealthResponse,
    MetadataResponse,
    ReplyRequest,
    ReplyResponse,
    TickRequest,
    TickResponse,
)
from app.store import STORE, VALID_SCOPES
from app.signal_engine import contexts_for_decision, decisions_for_tick


app = FastAPI(title="magicpin Vera Challenge Bot", version="0.1.0")


@app.get("/v1/healthz", response_model=HealthResponse)
async def healthz() -> HealthResponse:
    return HealthResponse(status="ok", uptime_seconds=STORE.uptime_seconds(), contexts_loaded=STORE.counts())


@app.get("/v1/metadata", response_model=MetadataResponse)
async def metadata() -> MetadataResponse:
    return MetadataResponse(
        team_name=os.getenv("TEAM_NAME", "magicpin-vera-deterministic-bot"),
        team_members=["Abhinav Sinha"],
        model="deterministic-python-no-llm",
        approach="FastAPI bot with in-memory versioned contexts, deterministic signal ranking, quality gates, category-aware templates, suppression, and reply state handling.",
        contact_email=os.getenv("CONTACT_EMAIL", ""),
        version="0.6.0",
        submitted_at="2026-09-27T00:00:00Z",
    )


@app.post(
    "/v1/context",
    response_model=ContextAcceptedResponse | ContextRejectedResponse,
    responses={400: {"model": ContextRejectedResponse}, 409: {"model": ContextRejectedResponse}},
)
async def push_context(req: ContextPushRequest):
    if req.scope not in VALID_SCOPES:
        return JSONResponse(status_code=400, content={"accepted": False, "reason": "invalid_scope"})

    accepted, stored = STORE.put_context(req.scope, req.context_id, req.version, req.payload, req.delivered_at)
    if not accepted and stored:
        return JSONResponse(status_code=409, content={"accepted": False, "reason": "stale_version", "current_version": stored.version})

    assert stored is not None
    return ContextAcceptedResponse(
        accepted=True,
        ack_id=f"ack_{req.context_id}_v{req.version}",
        stored_at=stored.stored_at,
    )


@app.post("/v1/tick", response_model=TickResponse)
async def tick(req: TickRequest) -> TickResponse:
    actions = []
    for decision in decisions_for_tick(STORE, req.available_triggers, limit=20, now=req.now):
        trigger, merchant, category, customer = contexts_for_decision(STORE, decision)
        action = compose_action_from_decision(STORE, decision, trigger, merchant, category, customer)
        if action:
            actions.append(action)
    return TickResponse(actions=actions)


@app.post("/v1/reply", response_model=ReplyResponse)
async def reply(req: ReplyRequest) -> ReplyResponse:
    return compose_reply(STORE, req)
