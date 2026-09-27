from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app
from app.store import STORE


client = TestClient(app)


def setup_function():
    STORE.clear()


def test_healthz_initial_counts():
    response = client.get("/v1/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["contexts_loaded"] == {"category": 0, "customer": 0, "merchant": 0, "trigger": 0}


def test_metadata_contract():
    response = client.get("/v1/metadata")
    assert response.status_code == 200
    assert set(response.json()) == {
        "team_name",
        "team_members",
        "model",
        "approach",
        "contact_email",
        "version",
        "submitted_at",
    }


def test_context_versioning_accepts_higher_version_and_rejects_stale():
    body = {
        "scope": "merchant",
        "context_id": "m_001",
        "version": 1,
        "payload": {"merchant_id": "m_001", "category_slug": "dentists"},
        "delivered_at": "2026-04-26T10:00:00Z",
    }
    first = client.post("/v1/context", json=body)
    assert first.status_code == 200
    assert first.json()["accepted"] is True

    stale = client.post("/v1/context", json=body)
    assert stale.status_code == 409
    assert stale.json() == {"accepted": False, "reason": "stale_version", "current_version": 1}

    body["version"] = 2
    body["payload"] = {"merchant_id": "m_001", "category_slug": "salons"}
    newer = client.post("/v1/context", json=body)
    assert newer.status_code == 200
    assert newer.json()["accepted"] is True
    assert STORE.get_payload("merchant", "m_001")["category_slug"] == "salons"


def test_context_rejects_invalid_scope():
    response = client.post(
        "/v1/context",
        json={
            "scope": "unknown",
            "context_id": "x",
            "version": 1,
            "payload": {},
            "delivered_at": "2026-04-26T10:00:00Z",
        },
    )
    assert response.status_code == 400
    assert response.json() == {"accepted": False, "reason": "invalid_scope"}


def test_tick_returns_action_for_loaded_trigger():
    push_context("category", "dentists", {"slug": "dentists", "display_name": "Dentists"})
    push_context(
        "merchant",
        "m_001",
        {
            "merchant_id": "m_001",
            "category_slug": "dentists",
            "identity": {"name": "Dr. Meera's Dental Clinic", "owner_first_name": "Meera"},
            "subscription": {},
            "performance": {},
            "offers": [],
            "conversation_history": [],
            "customer_aggregate": {},
            "signals": [],
        },
    )
    push_context(
        "trigger",
        "trg_001",
        {
            "id": "trg_001",
            "scope": "merchant",
            "kind": "research_digest",
            "source": "external",
            "merchant_id": "m_001",
            "customer_id": None,
            "payload": {"top_item_id": "d_001"},
            "urgency": 2,
            "suppression_key": "research:dentists:W17",
            "expires_at": "2026-05-03T00:00:00Z",
        },
    )

    response = client.post(
        "/v1/tick",
        json={"now": "2026-04-26T10:30:00Z", "available_triggers": ["trg_001"]},
    )
    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["merchant_id"] == "m_001"
    assert action["send_as"] == "vera"
    assert action["trigger_id"] == "trg_001"
    assert action["suppression_key"] == "research:dentists:W17"


def test_reply_routes_auto_reply_intent_and_stop():
    auto = client.post(
        "/v1/reply",
        json=reply_payload("Thank you for contacting us! Our team will respond shortly."),
    )
    assert auto.status_code == 200
    assert auto.json()["action"] == "wait"
    assert auto.json()["wait_seconds"] == 14400

    intent = client.post("/v1/reply", json=reply_payload("Ok lets do it. Whats next?", "conv_intent"))
    assert intent.status_code == 200
    assert intent.json()["action"] == "send"
    assert intent.json()["cta"] == "binary_confirm_cancel"

    stop = client.post("/v1/reply", json=reply_payload("Not interested. Stop messaging me.", "conv_stop"))
    assert stop.status_code == 200
    assert stop.json()["action"] == "end"


def test_perf_dip_strategy_uses_grounded_facts():
    seed_merchant_context("dentists")
    push_context(
        "trigger",
        "trg_perf",
        trigger_payload("trg_perf", "perf_dip", {"metric": "calls", "delta_pct": -0.50, "window": "7d", "vs_baseline": 12}, urgency=4),
    )

    action = tick_one("trg_perf")
    assert action["template_name"] == "vera_performance_recovery_v1"
    assert "calls are down 50% over 7 days" in action["body"]
    assert "baseline 12" in action["body"]
    assert "metric:" not in action["body"]
    assert action["cta"] == "binary_yes_no"


def test_recall_due_strategy_is_customer_facing():
    seed_merchant_context("dentists")
    seed_customer_context("c_001", "lapsed_soft")
    push_context(
        "trigger",
        "trg_recall",
        trigger_payload(
            "trg_recall",
            "recall_due",
            {
                "service_due": "6_month_cleaning",
                "last_service_date": "2026-05-12",
                "due_date": "2026-11-12",
                "available_slots": [{"iso": "2026-11-05T18:00:00+05:30", "label": "Wed 5 Nov, 6pm"}],
            },
            scope="customer",
            customer_id="c_001",
            urgency=3,
        ),
    )

    action = tick_one("trg_recall")
    assert action["send_as"] == "merchant_on_behalf"
    assert action["template_name"] == "merchant_customer_recall_v1"
    assert "6 month cleaning recall" in action["body"]
    assert "12 Nov 2026" in action["body"]
    assert "Wed 5 Nov, 6pm" in action["body"]
    assert "6_month_cleaning" not in action["body"]
    assert action["cta"] == "multi_choice_slot"


def test_ipl_match_today_strategy_uses_event_facts():
    seed_merchant_context("restaurants")
    push_context(
        "trigger",
        "trg_ipl",
        trigger_payload(
            "trg_ipl",
            "ipl_match_today",
            {"match": "DC vs MI", "venue": "Arun Jaitley Stadium", "match_time_iso": "2026-04-26T19:30:00+05:30", "is_weeknight": False},
            urgency=3,
        ),
    )

    action = tick_one("trg_ipl")
    assert action["template_name"] == "vera_local_event_plan_v1"
    assert "DC vs MI at Arun Jaitley Stadium" in action["body"]
    assert "26 Apr 2026, 7:30 PM" in action["body"]
    assert "+05:30" not in action["body"]
    assert action["cta"] == "binary_yes_no"


def test_customer_lapsed_hard_strategy_uses_customer_and_payload():
    seed_merchant_context("gyms")
    seed_customer_context("c_lapsed", "lapsed_hard")
    push_context(
        "trigger",
        "trg_lapsed",
        trigger_payload(
            "trg_lapsed",
            "customer_lapsed_hard",
            {"days_since_last_visit": 57, "previous_focus": "weight_loss", "previous_membership_months": 5},
            scope="customer",
            customer_id="c_lapsed",
            urgency=3,
        ),
    )

    action = tick_one("trg_lapsed")
    assert action["template_name"] == "merchant_customer_winback_v1"
    assert "57 days since your last visit" in action["body"]
    assert "weight loss" in action["body"]
    assert "weight_loss" not in action["body"]
    assert "after 5 months with us" in action["body"]


def test_supply_alert_strategy_uses_batch_facts_and_ranks_first():
    seed_merchant_context("pharmacies")
    push_context(
        "trigger",
        "trg_low",
        trigger_payload("trg_low", "curious_ask_due", {"ask_template": "what_service_in_demand_this_week"}, urgency=1),
    )
    push_context(
        "trigger",
        "trg_supply",
        trigger_payload(
            "trg_supply",
            "supply_alert",
            {"molecule": "atorvastatin", "affected_batches": ["AT2024-1102", "AT2024-1108"], "manufacturer": "MfrZ"},
            urgency=5,
        ),
    )

    response = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": ["trg_low", "trg_supply"]})
    actions = response.json()["actions"]
    assert actions[0]["trigger_id"] == "trg_supply"
    assert actions[0]["template_name"] == "vera_compliance_alert_v1"
    assert "alert for atorvastatin" in actions[0]["body"]
    assert "AT2024-1102 and AT2024-1108" in actions[0]["body"]


def test_chronic_refill_due_strategy_uses_refill_facts():
    seed_merchant_context("pharmacies")
    seed_customer_context("c_refill", "active")
    push_context(
        "trigger",
        "trg_refill",
        trigger_payload(
            "trg_refill",
            "chronic_refill_due",
            {
                "molecule_list": ["metformin", "atorvastatin", "telmisartan"],
                "last_refill": "2026-03-26",
                "stock_runs_out_iso": "2026-04-28T00:00:00+05:30",
                "delivery_address_saved": True,
            },
            scope="customer",
            customer_id="c_refill",
            urgency=3,
        ),
    )

    action = tick_one("trg_refill")
    assert action["template_name"] == "merchant_customer_refill_v1"
    assert "metformin, atorvastatin, and telmisartan" in action["body"]
    assert "runs out on 28 Apr 2026" in action["body"]
    assert "+05:30" not in action["body"]
    assert action["cta"] == "binary_confirm_cancel"


def test_tick_returns_at_most_20_actions():
    seed_merchant_context("salons")
    trigger_ids = []
    for i in range(25):
        trigger_id = f"trg_many_{i}"
        trigger_ids.append(trigger_id)
        push_context("trigger", trigger_id, trigger_payload(trigger_id, "perf_spike", {"metric": "calls", "delta_pct": 0.10, "likely_driver": f"post_{i}"}, urgency=1))

    response = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": trigger_ids})
    assert response.status_code == 200
    assert len(response.json()["actions"]) == 20


def push_context(scope: str, context_id: str, payload: dict):
    response = client.post(
        "/v1/context",
        json={
            "scope": scope,
            "context_id": context_id,
            "version": 1,
            "payload": payload,
            "delivered_at": "2026-04-26T10:00:00Z",
        },
    )
    assert response.status_code == 200


def seed_merchant_context(category_slug: str):
    push_context(
        "category",
        category_slug,
        {
            "slug": category_slug,
            "display_name": category_slug.title(),
            "voice": {"tone": "test_tone", "vocab_taboo": ["miracle"]},
            "digest": [{"id": "d_001", "title": "Digest title", "source": "Digest source", "trial_n": 2100}],
        },
    )
    push_context(
        "merchant",
        "m_001",
        {
            "merchant_id": "m_001",
            "category_slug": category_slug,
            "identity": {"name": "Test Merchant", "owner_first_name": "Asha", "locality": "Lajpat Nagar", "city": "Delhi"},
            "subscription": {"status": "active", "plan": "Pro"},
            "performance": {"views": 100, "calls": 10, "directions": 20, "ctr": 0.1, "leads": 3, "window_days": 30, "delta_7d": {}},
            "offers": [{"id": "o_1", "title": "Test Offer @ 99", "status": "active"}],
            "conversation_history": [],
            "customer_aggregate": {},
            "signals": [],
        },
    )


def seed_customer_context(customer_id: str, state: str):
    push_context(
        "customer",
        customer_id,
        {
            "customer_id": customer_id,
            "merchant_id": "m_001",
            "identity": {"name": "Priya", "phone_redacted": "<phone>", "language_pref": "hi-en mix", "age_band": "25-35"},
            "relationship": {"first_visit": "2025-01-01", "last_visit": "2026-01-01", "visits_total": 2, "services_received": [], "lifetime_value": 1000},
            "state": state,
            "preferences": {"channel": "whatsapp", "reminder_opt_in": True},
            "consent": {"opted_in_at": "2025-01-01", "scope": ["recall_reminders"]},
        },
    )


def trigger_payload(trigger_id: str, kind: str, payload: dict, scope: str = "merchant", customer_id: str | None = None, urgency: int = 1):
    return {
        "id": trigger_id,
        "scope": scope,
        "kind": kind,
        "source": "internal",
        "merchant_id": "m_001",
        "customer_id": customer_id,
        "payload": payload,
        "urgency": urgency,
        "suppression_key": f"{kind}:{trigger_id}",
        "expires_at": "2026-05-03T00:00:00Z",
    }


def tick_one(trigger_id: str):
    response = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": [trigger_id]})
    assert response.status_code == 200
    actions = response.json()["actions"]
    assert len(actions) == 1
    return actions[0]


def reply_payload(message: str, conversation_id: str = "conv_001"):
    return {
        "conversation_id": conversation_id,
        "merchant_id": "m_001",
        "customer_id": None,
        "from_role": "merchant",
        "message": message,
        "received_at": "2026-04-26T10:45:00Z",
        "turn_number": 2,
    }
