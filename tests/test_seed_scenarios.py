from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.composer import compose_action_from_decision
from app.signal_engine import contexts_for_decision, decisions_for_tick
from app.store import InMemoryStore


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"


CASE_STUDY_SEED_TRIGGERS = [
    "trg_001_research_digest_dentists",
    "trg_003_recall_due_priya",
    "trg_007_bridal_followup_kavya",
    "trg_008_curious_ask_studio11",
    "trg_010_ipl_match_delhi",
    "trg_013_corporate_thali_planning",
    "trg_014_seasonal_acquisition_dip_powerhouse",
    "trg_015_winback_rashmi",
    "trg_018_supply_atorvastatin_recall",
    "trg_019_chronic_refill_grandfather",
]


@pytest.mark.parametrize("trigger_id", CASE_STUDY_SEED_TRIGGERS)
def test_seed_case_study_scenarios_render_human_messages(trigger_id: str):
    store = load_seed_store()
    decision = decisions_for_tick(store, [trigger_id], limit=1)[0]
    trigger, merchant, category, customer = contexts_for_decision(store, decision)
    action = compose_action_from_decision(store, decision, trigger, merchant, category, customer)

    assert action is not None
    assert action.body
    assert action.suppression_key == trigger["suppression_key"]
    assert_no_debug_fact_style(action.body)


def test_seed_tick_caps_actions_at_20():
    store = load_seed_store()
    trigger_ids = json.load(open(DATASET / "triggers_seed.json", encoding="utf-8"))["triggers"]
    trigger_ids = [trigger["id"] for trigger in trigger_ids]

    decisions = decisions_for_tick(store, trigger_ids, limit=20)

    assert len(decisions) == 20


def load_seed_store() -> InMemoryStore:
    store = InMemoryStore()
    for path in (DATASET / "categories").glob("*.json"):
        category = json.load(open(path, encoding="utf-8"))
        store.put_context("category", category["slug"], 1, category, "2026-04-26T10:00:00Z")
    for merchant in json.load(open(DATASET / "merchants_seed.json", encoding="utf-8"))["merchants"]:
        store.put_context("merchant", merchant["merchant_id"], 1, merchant, "2026-04-26T10:00:00Z")
    for customer in json.load(open(DATASET / "customers_seed.json", encoding="utf-8"))["customers"]:
        store.put_context("customer", customer["customer_id"], 1, customer, "2026-04-26T10:00:00Z")
    for trigger in json.load(open(DATASET / "triggers_seed.json", encoding="utf-8"))["triggers"]:
        store.put_context("trigger", trigger["id"], 1, trigger, "2026-04-26T10:00:00Z")
    return store


def assert_no_debug_fact_style(body: str):
    assert not re.search(r"\b(metric|drop|baseline|previous_focus|service_due|runs_out|customer_id|merchant_id):", body)
    assert not re.search(r"\b[a-z]+_[a-z0-9_]+\b", body)
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})", body)
    banned_phrases = [
        "weekend trigger",
        "weeknight trigger",
        "match-day trigger",
        "merchant/customer action note",
        "skin prep program 30 day",
        "post resolution window Apr Jun",
    ]
    for phrase in banned_phrases:
        assert phrase not in body


def test_active_planning_moves_to_action_without_confirmation_loop():
    store = load_seed_store()
    decision = decisions_for_tick(store, ["trg_013_corporate_thali_planning"], limit=1)[0]
    trigger, merchant, category, customer = contexts_for_decision(store, decision)
    action = compose_action_from_decision(store, decision, trigger, merchant, category, customer)

    assert "first draft" in action.body
    assert "Reply CONFIRM" not in action.body
    assert action.body.count("prepare") == 0
