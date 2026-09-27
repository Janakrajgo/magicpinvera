from __future__ import annotations

from app.composer import compose_action_from_decision
from app.signal_engine import contexts_for_decision, decisions_for_tick
from app.store import InMemoryStore


def test_far_away_festival_is_suppressed():
    store = base_store("salons")
    put_trigger(store, "trg_festival", "festival_upcoming", {"festival": "Diwali", "date": "2026-10-31", "days_until": 188, "category_relevance": ["salons"]})

    assert decisions_for_tick(store, ["trg_festival"]) == []


def test_dormant_without_useful_last_topic_is_suppressed():
    store = base_store("salons")
    put_trigger(store, "trg_dormant", "dormant_with_vera", {"days_since_last_merchant_message": 38, "last_topic": None})

    assert decisions_for_tick(store, ["trg_dormant"]) == []


def test_dormant_with_useful_last_topic_continues_work():
    store = base_store(
        "salons",
        subscription={"status": "expired", "plan": "Pro", "days_since_expiry": 38},
        performance_delta={"calls_pct": -0.30},
        customer_aggregate={"lapsed_90d_plus": 180},
    )
    put_trigger(store, "trg_dormant", "dormant_with_vera", {"days_since_last_merchant_message": 38, "last_topic": "subscription_expiry"})

    body = render_one(store, "trg_dormant").body

    assert "subscription expiry thread" in body
    assert "expired for 38 days" in body
    assert "last Vera message" not in body


def test_curious_ask_uses_merchant_specific_anchor():
    store = base_store("salons", offers=[{"id": "o_1", "title": "Haircut @ ₹99", "status": "active"}], performance_delta={"calls_pct": 0.20})
    put_trigger(store, "trg_ask", "curious_ask_due", {"ask_template": "what_service_in_demand_this_week"})

    body = render_one(store, "trg_ask").body

    assert "calls are up 20%" in body
    assert "turn your answer into a post" in body


def test_category_seasonal_uses_operational_wording():
    store = base_store("pharmacies")
    put_trigger(store, "trg_season", "category_seasonal", {"season": "summer_2026", "trends": ["ORS_demand_+40", "sunscreen_demand_+38", "antifungal_demand_+45"], "shelf_action_recommended": True})

    body = render_one(store, "trg_season").body

    assert "Move the rising-demand items to counter visibility" in body
    assert "trend signals are active" not in body


def test_gbp_value_framing_uses_uplift_and_checklist():
    store = base_store("pharmacies")
    put_trigger(store, "trg_gbp", "gbp_unverified", {"verified": False, "verification_path": "postcard_or_phone_call", "estimated_uplift_pct": 0.30})

    body = render_one(store, "trg_gbp").body

    assert "uplift estimate is +30%" in body
    assert "checklist" in body


def test_gym_seasonal_emphasizes_retention():
    store = base_store("gyms", customer_aggregate={"total_active_members": 245})
    put_trigger(store, "trg_gym", "seasonal_perf_dip", {"metric": "views", "delta_pct": -0.30, "window": "7d", "is_expected_seasonal": True, "season_note": "post_resolution_window_apr_jun"})

    body = render_one(store, "trg_gym").body

    assert "retention is the better lever" in body
    assert "14-day member challenge" in body
    assert "245 active members" in body


def test_perf_spike_grammar_and_action():
    store = base_store("gyms")
    put_trigger(store, "trg_spike", "perf_spike", {"metric": "calls", "delta_pct": 0.15, "window": "7d", "vs_baseline": 18, "likely_driver": "kids_yoga_post"})

    body = render_one(store, "trg_spike").body

    assert "calls are up +15%" in body
    assert "extend this" in body
    assert "calls is up" not in body


def test_milestone_actionability():
    store = base_store("restaurants")
    put_trigger(store, "trg_milestone", "milestone_reached", {"metric": "review_count", "value_now": 145, "milestone_value": 150, "is_imminent": True})

    body = render_one(store, "trg_milestone").body

    assert "review push" in body
    assert "cross it" in body


def test_cde_professional_framing():
    store = base_store("dentists")
    store.put_context(
        "category",
        "dentists",
        2,
        {
            "slug": "dentists",
            "voice": {"tone": "peer_clinical", "vocab_taboo": []},
            "digest": [{"id": "d_cde", "title": "Digital impressions", "source": "IDA Delhi chapter calendar", "date": "2026-05-02T19:00:00+05:30"}],
        },
        "2026-04-26T10:00:00Z",
    )
    put_trigger(store, "trg_cde", "cde_opportunity", {"digest_item_id": "d_cde", "credits": 2, "fee": "free_for_members"})

    body = render_one(store, "trg_cde").body

    assert "IDA Delhi chapter calendar" in body
    assert "Credits: 2" in body
    assert "registration details" in body


def test_curious_ask_suppressed_without_strong_anchor():
    store = base_store("salons", offers=[{"id": "o_1", "title": "Haircut @ ₹99", "status": "active"}])
    put_trigger(store, "trg_ask", "curious_ask_due", {"ask_template": "what_service_in_demand_this_week"})

    assert decisions_for_tick(store, ["trg_ask"]) == []


def test_curious_ask_with_meaningful_signal_or_history():
    store = base_store("salons", signals=["growing_views_7d"])
    put_trigger(store, "trg_ask", "curious_ask_due", {"ask_template": "what_service_in_demand_this_week"})

    body = render_one(store, "trg_ask").body

    assert "Current signal: growing views 7d" in body
    assert "I can turn your answer" in body


def test_dormant_suppressed_when_topic_lacks_supporting_context():
    store = base_store("salons")
    put_trigger(store, "trg_dormant", "dormant_with_vera", {"days_since_last_merchant_message": 38, "last_topic": "subscription_expiry"})

    assert decisions_for_tick(store, ["trg_dormant"]) == []


def test_dormant_continuation_uses_grounded_supporting_facts():
    store = base_store(
        "salons",
        subscription={"status": "expired", "plan": "Pro", "days_since_expiry": 38},
        performance_delta={"calls_pct": -0.30},
    )
    put_trigger(store, "trg_dormant", "dormant_with_vera", {"days_since_last_merchant_message": 38, "last_topic": "subscription_expiry"})

    body = render_one(store, "trg_dormant").body

    assert "expired for 38 days" in body
    assert "calls are down 30%" in body
    assert "picking up from" not in body


def test_seasonal_gym_message_uses_retention_metric_when_available():
    store = base_store("gyms", customer_aggregate={"monthly_churn_pct": 0.10})
    put_trigger(store, "trg_gym", "seasonal_perf_dip", {"metric": "views", "delta_pct": -0.30, "season_note": "post_resolution_window_apr_jun", "is_expected_seasonal": True})

    body = render_one(store, "trg_gym").body

    assert "10% monthly churn" in body
    assert "retention is the better lever" in body
    assert "14-day member challenge" in body


def test_generated_bodies_have_no_mojibake_currency_text():
    store = base_store("salons", offers=[{"id": "o_1", "title": "Haircut @ â‚¹99", "status": "active"}], performance_delta={"calls_pct": 0.20})
    put_trigger(store, "trg_ask", "curious_ask_due", {"ask_template": "what_service_in_demand_this_week"})

    body = render_one(store, "trg_ask").body

    assert "â‚¹" not in body
    assert "₹" not in body
    assert "Rs 99" in body


def base_store(
    category_slug: str,
    offers: list[dict] | None = None,
    customer_aggregate: dict | None = None,
    subscription: dict | None = None,
    performance_delta: dict | None = None,
    signals: list[str] | None = None,
) -> InMemoryStore:
    store = InMemoryStore()
    store.put_context("category", category_slug, 1, {"slug": category_slug, "voice": {"tone": "test", "vocab_taboo": []}, "digest": []}, "2026-04-26T10:00:00Z")
    store.put_context(
        "merchant",
        "m_001",
        1,
        {
            "merchant_id": "m_001",
            "category_slug": category_slug,
            "identity": {"name": "Test Merchant", "owner_first_name": "Asha", "locality": "Lajpat Nagar", "city": "Delhi"},
            "subscription": subscription or {},
            "performance": {"views": 100, "calls": 10, "delta_7d": performance_delta or {}},
            "offers": offers or [],
            "conversation_history": [],
            "customer_aggregate": customer_aggregate or {},
            "signals": signals or [],
        },
        "2026-04-26T10:00:00Z",
    )
    return store


def put_trigger(store: InMemoryStore, trigger_id: str, kind: str, payload: dict, urgency: int = 2):
    store.put_context(
        "trigger",
        trigger_id,
        1,
        {
            "id": trigger_id,
            "scope": "merchant",
            "kind": kind,
            "source": "internal",
            "merchant_id": "m_001",
            "customer_id": None,
            "payload": payload,
            "urgency": urgency,
            "suppression_key": f"{kind}:{trigger_id}",
            "expires_at": "2026-05-03T00:00:00Z",
        },
        "2026-04-26T10:00:00Z",
    )


def render_one(store: InMemoryStore, trigger_id: str):
    decision = decisions_for_tick(store, [trigger_id], limit=1)[0]
    trigger, merchant, category, customer = contexts_for_decision(store, decision)
    return compose_action_from_decision(store, decision, trigger, merchant, category, customer)
