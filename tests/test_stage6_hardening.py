from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.main import app
from app.store import STORE


client = TestClient(app)


def setup_function():
    STORE.clear()


def test_context_versioning_idempotency_and_counts():
    body = {
        "scope": "merchant",
        "context_id": "m_ctx",
        "version": 1,
        "payload": {"merchant_id": "m_ctx", "category_slug": "dentists"},
        "delivered_at": "2026-04-26T10:00:00Z",
    }

    first = client.post("/v1/context", json=body)
    same = client.post("/v1/context", json=body)
    lower = client.post("/v1/context", json={**body, "version": 0})
    higher = client.post("/v1/context", json={**body, "version": 2, "payload": {"merchant_id": "m_ctx", "category_slug": "salons"}})

    assert first.status_code == 200
    assert first.json()["accepted"] is True
    assert same.status_code == 409
    assert same.json() == {"accepted": False, "reason": "stale_version", "current_version": 1}
    assert lower.status_code == 409
    assert lower.json() == {"accepted": False, "reason": "stale_version", "current_version": 1}
    assert higher.status_code == 200
    assert higher.json()["accepted"] is True
    assert STORE.get_payload("merchant", "m_ctx")["category_slug"] == "salons"
    assert client.get("/v1/healthz").json()["contexts_loaded"]["merchant"] == 1


def test_context_rejects_malformed_scope_and_missing_context_id_safely():
    invalid_scope = client.post(
        "/v1/context",
        json={"scope": "bad", "context_id": "x", "version": 1, "payload": {}, "delivered_at": "2026-04-26T10:00:00Z"},
    )
    missing_id = client.post(
        "/v1/context",
        json={"scope": "merchant", "version": 1, "payload": {}, "delivered_at": "2026-04-26T10:00:00Z"},
    )
    empty_payload = client.post(
        "/v1/context",
        json={"scope": "merchant", "context_id": "empty", "version": 1, "payload": {}, "delivered_at": "2026-04-26T10:00:00Z"},
    )

    assert invalid_scope.status_code == 400
    assert invalid_scope.json() == {"accepted": False, "reason": "invalid_scope"}
    assert missing_id.status_code == 422
    assert empty_payload.status_code == 200
    assert empty_payload.json()["accepted"] is True


def test_repeated_warmup_pushes_do_not_corrupt_counts():
    payload = {"slug": "dentists", "voice": {"vocab_taboo": []}, "digest": []}
    req = {"scope": "category", "context_id": "dentists", "version": 1, "payload": payload, "delivered_at": "2026-04-26T10:00:00Z"}

    for _ in range(5):
        response = client.post("/v1/context", json=req)
        assert response.status_code in {200, 409}

    assert client.get("/v1/healthz").json()["contexts_loaded"]["category"] == 1


def test_tick_empty_unknown_and_missing_contexts_return_valid_json():
    assert client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": []}).json() == {"actions": []}
    assert client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": ["missing"]}).json() == {"actions": []}

    push_trigger("trg_missing_merchant", "perf_dip", merchant_id="missing")
    assert tick(["trg_missing_merchant"]) == []

    push_merchant("m_missing_cat", "missing")
    push_trigger("trg_missing_cat", "perf_dip", merchant_id="m_missing_cat")
    assert tick(["trg_missing_cat"]) == []

    push_category("gyms")
    push_merchant("m_1", "gyms")
    push_trigger("trg_missing_customer", "recall_due", scope="customer", customer_id="c_missing")
    assert tick(["trg_missing_customer"]) == []


def test_tick_duplicates_and_equal_priority_ordering():
    push_category("dentists")
    push_merchant("m_1", "dentists")
    push_trigger("trg_b", "perf_spike", payload={"metric": "calls", "delta_pct": 0.1, "likely_driver": "post"}, expires_at="2026-05-03T00:00:00Z")
    push_trigger("trg_a", "perf_spike", payload={"metric": "calls", "delta_pct": 0.1, "likely_driver": "post"}, expires_at="2026-05-03T00:00:00Z")

    actions = tick(["trg_b", "trg_a", "trg_b"])

    assert [action["trigger_id"] for action in actions] == ["trg_a", "trg_b"]
    assert len({action["suppression_key"] for action in actions}) == 2
    assert tick(["trg_a"]) == []


def test_tick_trusts_available_triggers_even_if_expires_at_is_historical():
    push_category("dentists")
    push_merchant("m_1", "dentists")
    push_trigger("trg_historical", "perf_dip", expires_at="2026-04-25T00:00:00Z")

    actions = tick(["trg_historical"])

    assert [action["trigger_id"] for action in actions] == ["trg_historical"]


def test_tick_malformed_and_unsupported_triggers_do_not_crash():
    push_category("salons")
    push_merchant("m_1", "salons", performance={})
    push_trigger("trg_empty_payload", "perf_dip", payload={})
    push_trigger("trg_unsupported", "unknown_future_kind", payload={"note": "x"})
    push_trigger("trg_no_expiry", "perf_spike", payload={"metric": "calls", "delta_pct": 0.1, "likely_driver": "post"}, expires_at=None)

    response = client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": ["trg_empty_payload", "trg_unsupported", "trg_no_expiry"]})

    assert response.status_code == 200
    actions = response.json()["actions"]
    assert isinstance(actions, list)
    assert "trg_unsupported" not in {action["trigger_id"] for action in actions}


def test_unknown_trigger_kind_is_suppressed():
    push_category("salons")
    push_merchant("m_1", "salons")
    push_trigger("trg_unsupported", "unknown_future_kind", payload={"note": "x"})

    assert tick(["trg_unsupported"]) == []


def test_tick_caps_at_20_and_actions_match_contract():
    push_category("restaurants", taboo=["miracle"])
    push_merchant("m_1", "restaurants")
    trigger_ids = []
    for index in range(25):
        trigger_id = f"trg_{index:02d}"
        trigger_ids.append(trigger_id)
        push_trigger(trigger_id, "perf_spike", payload={"metric": "calls", "delta_pct": 0.1, "likely_driver": f"post_{index}"})

    actions = tick(trigger_ids)

    assert len(actions) == 20
    for action in actions:
        assert action["trigger_id"]
        assert action["merchant_id"] == "m_1"
        assert action["body"]
        assert action["cta"]
        assert action["send_as"] == "vera"
        assert action["suppression_key"]
        assert action["rationale"]
        assert "performance_amplify" not in action["rationale"]
        assert "performance recovery" not in action["rationale"].lower()
        assert "_" not in action["rationale"]
        assert action["template_name"]
        assert "metric:" not in action["body"]
        assert "post_" not in action["body"]
        assert "â‚¹" not in action["body"]
        assert "miracle" not in action["body"].lower()


def test_reply_auto_reply_state_and_safe_edge_cases():
    payload = reply_payload("Thank you for contacting us! Our team will respond shortly.", conversation_id="conv_auto")

    assert client.post("/v1/reply", json=payload).json()["action"] == "wait"
    assert client.post("/v1/reply", json=payload).json()["action"] == "wait"
    assert client.post("/v1/reply", json=payload).json()["action"] == "end"

    assert client.post("/v1/reply", json=reply_payload("unsubscribe me now", "conv_stop")).json()["action"] == "end"
    assert client.post("/v1/reply", json=reply_payload("This is useless, stop", "conv_prior")).json()["action"] == "end"

    first_commit = client.post("/v1/reply", json=reply_payload("yes go ahead", "conv_commit")).json()
    second_commit = client.post("/v1/reply", json=reply_payload("confirm", "conv_commit")).json()
    assert first_commit["action"] == "send"
    assert second_commit["action"] == "send"
    assert "share one detail" not in second_commit.get("body", "")

    tax = client.post("/v1/reply", json=reply_payload("Can you answer GST question?", "conv_tax", merchant_id="missing")).json()
    empty = client.post("/v1/reply", json=reply_payload("", "conv_empty", merchant_id="missing")).json()
    assert tax["action"] == "send"
    assert empty["action"] == "send"


def test_metadata_uses_contact_email_environment(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "team@example.com")
    monkeypatch.setenv("TEAM_NAME", "Team Example")

    body = client.get("/v1/metadata").json()

    assert body["contact_email"] == "team@example.com"
    assert body["team_name"] == "Team Example"


def test_dormant_with_vera_send_and_suppress_cases():
    push_category("salons")
    push_merchant("m_1", "salons", subscription={"status": "expired", "plan": "Pro", "days_since_expiry": 38}, performance={"delta_7d": {"calls_pct": -0.30}}, aggregate={"lapsed_90d_plus": 180})
    push_trigger("trg_send", "dormant_with_vera", payload={"last_topic": "subscription_expiry"})
    assert "subscription expiry thread" in tick(["trg_send"])[0]["body"]

    STORE.used_suppression_keys.clear()
    push_merchant("m_2", "salons")
    push_trigger("trg_suppress", "dormant_with_vera", merchant_id="m_2", payload={"last_topic": "subscription_expiry"})
    assert tick(["trg_suppress"]) == []


def test_healthz_is_lightweight_and_has_no_sensitive_values():
    response = client.get("/v1/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert isinstance(body["uptime_seconds"], int)
    assert body["contexts_loaded"] == {"category": 0, "customer": 0, "merchant": 0, "trigger": 0}
    assert "api_key" not in str(body).lower()
    assert "secret" not in str(body).lower()


def test_performance_smoke_for_ingest_tick_and_reply():
    started = time.perf_counter()
    push_category("gyms")
    push_merchant("m_1", "gyms")
    trigger_ids = []
    for index in range(20):
        trigger_id = f"trg_perf_{index}"
        trigger_ids.append(trigger_id)
        push_trigger(trigger_id, "perf_spike", payload={"metric": "calls", "delta_pct": 0.1, "likely_driver": f"post_{index}"})
    ingest_elapsed = time.perf_counter() - started

    tick_started = time.perf_counter()
    assert len(tick(trigger_ids)) == 20
    tick_elapsed = time.perf_counter() - tick_started

    reply_started = time.perf_counter()
    response = client.post("/v1/reply", json=reply_payload("ok", "conv_perf"))
    reply_elapsed = time.perf_counter() - reply_started

    assert response.status_code == 200
    assert ingest_elapsed < 1.0
    assert tick_elapsed < 1.0
    assert reply_elapsed < 1.0


def push_category(slug: str, taboo: list[str] | None = None):
    push_context("category", slug, {"slug": slug, "voice": {"tone": "test", "vocab_taboo": taboo or []}, "digest": []})


def push_merchant(
    merchant_id: str,
    category_slug: str,
    performance: dict | None = None,
    subscription: dict | None = None,
    aggregate: dict | None = None,
):
    push_context(
        "merchant",
        merchant_id,
        {
            "merchant_id": merchant_id,
            "category_slug": category_slug,
            "identity": {"name": "Test Merchant", "owner_first_name": "Asha", "locality": "Lajpat Nagar", "city": "Delhi"},
            "subscription": subscription or {"status": "active", "plan": "Pro"},
            "performance": performance or {"views": 100, "calls": 10, "delta_7d": {}},
            "offers": [],
            "conversation_history": [],
            "customer_aggregate": aggregate or {},
            "signals": [],
            "review_themes": [],
        },
    )


def push_trigger(
    trigger_id: str,
    kind: str,
    payload: dict | None = None,
    merchant_id: str = "m_1",
    scope: str = "merchant",
    customer_id: str | None = None,
    expires_at: str | None = "2026-05-03T00:00:00Z",
):
    trigger = {
        "id": trigger_id,
        "scope": scope,
        "kind": kind,
        "source": "internal",
        "merchant_id": merchant_id,
        "customer_id": customer_id,
        "payload": payload if payload is not None else {"metric": "calls", "delta_pct": -0.2, "window": "7d"},
        "urgency": 1,
        "suppression_key": f"{kind}:{trigger_id}",
    }
    if expires_at is not None:
        trigger["expires_at"] = expires_at
    push_context("trigger", trigger_id, trigger)


def push_context(scope: str, context_id: str, payload: dict, version: int = 1):
    response = client.post(
        "/v1/context",
        json={"scope": scope, "context_id": context_id, "version": version, "payload": payload, "delivered_at": "2026-04-26T10:00:00Z"},
    )
    assert response.status_code == 200


def tick(trigger_ids: list[str]) -> list[dict]:
    response = client.post("/v1/tick", json={"now": "2026-04-26T10:00:00Z", "available_triggers": trigger_ids})
    assert response.status_code == 200
    return response.json()["actions"]


def reply_payload(message: str, conversation_id: str, merchant_id: str | None = "m_1") -> dict:
    return {
        "conversation_id": conversation_id,
        "merchant_id": merchant_id,
        "customer_id": None,
        "from_role": "merchant",
        "message": message,
        "received_at": "2026-04-26T10:45:00Z",
        "turn_number": 2,
    }
