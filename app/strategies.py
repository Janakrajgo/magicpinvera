from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.category_style import active_offer_titles
from app.formatters import normalize_currency_text


@dataclass(frozen=True)
class SelectedFact:
    label: str
    value: str


@dataclass(frozen=True)
class Decision:
    trigger_id: str
    merchant_id: str
    customer_id: str | None
    strategy: str
    priority_score: int
    selected_facts: list[SelectedFact] = field(default_factory=list)
    cta: str = "open_ended"
    rationale: str = ""


@dataclass(frozen=True)
class DecisionSignals:
    actionable_now: int = 0
    merchant_specificity: int = 0
    category_relevance: int = 0
    conversation_continuity: int = 0
    offer_alignment: int = 0
    generic_context_penalty: int = 0
    premature_timing_penalty: int = 0


STRATEGY_BY_KIND = {
    "active_planning_intent": "planning_continuation",
    "category_seasonal": "seasonal_action",
    "cde_opportunity": "professional_development",
    "chronic_refill_due": "customer_refill",
    "competitor_opened": "competitive_response",
    "curious_ask_due": "curious_ask",
    "customer_lapsed_hard": "customer_winback",
    "dormant_with_vera": "dormancy_reengage",
    "festival_upcoming": "seasonal_action",
    "gbp_unverified": "gbp_verification",
    "ipl_match_today": "local_event_plan",
    "milestone_reached": "milestone_push",
    "perf_dip": "performance_recovery",
    "perf_spike": "performance_amplify",
    "recall_due": "customer_recall",
    "regulation_change": "compliance_alert",
    "renewal_due": "renewal_nudge",
    "research_digest": "research_digest",
    "review_theme_emerged": "review_recovery",
    "seasonal_perf_dip": "seasonal_reframe",
    "supply_alert": "compliance_alert",
    "trial_followup": "customer_followup",
    "wedding_package_followup": "customer_followup",
    "winback_eligible": "merchant_winback",
}

CTA_BY_STRATEGY = {
    "compliance_alert": "binary_yes_no",
    "competitive_response": "binary_yes_no",
    "curious_ask": "open_ended",
    "customer_followup": "binary_yes_no",
    "customer_recall": "multi_choice_slot",
    "customer_refill": "binary_confirm_cancel",
    "customer_winback": "binary_yes_no",
    "dormancy_reengage": "binary_yes_no",
    "gbp_verification": "binary_yes_no",
    "local_event_plan": "binary_yes_no",
    "merchant_winback": "binary_yes_no",
    "milestone_push": "binary_yes_no",
    "performance_amplify": "binary_yes_no",
    "performance_recovery": "binary_yes_no",
    "planning_continuation": "binary_confirm_cancel",
    "professional_development": "binary_yes_no",
    "renewal_nudge": "binary_yes_no",
    "research_digest": "open_ended",
    "review_recovery": "binary_yes_no",
    "seasonal_action": "binary_yes_no",
    "seasonal_reframe": "binary_yes_no",
}

KIND_PRIORITY_BONUS = {
    "supply_alert": 90,
    "regulation_change": 80,
    "renewal_due": 70,
    "perf_dip": 65,
    "active_planning_intent": 65,
    "gbp_unverified": 60,
    "review_theme_emerged": 55,
    "recall_due": 55,
    "chronic_refill_due": 55,
    "customer_lapsed_hard": 45,
    "ipl_match_today": 45,
    "winback_eligible": 40,
    "seasonal_perf_dip": 35,
    "competitor_opened": 35,
    "wedding_package_followup": 35,
    "trial_followup": 30,
    "category_seasonal": 25,
    "perf_spike": 20,
    "festival_upcoming": 15,
    "research_digest": 15,
    "cde_opportunity": 10,
    "milestone_reached": 10,
    "curious_ask_due": 5,
    "dormant_with_vera": 5,
}


def build_decision(
    trigger_id: str,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> Decision:
    kind = str(trigger.get("kind") or "")
    strategy = STRATEGY_BY_KIND.get(kind, "generic_context_nudge")
    facts = select_facts(kind, trigger, merchant, category, customer)
    signals = decision_signals(kind, trigger, merchant, category, customer)
    score = priority_score(trigger, facts, signals)
    cta = CTA_BY_STRATEGY.get(strategy, "open_ended")
    rationale = f"{strategy} chosen for trigger kind {kind}; using {len(facts)} grounded fact(s)."
    return Decision(
        trigger_id=trigger_id,
        merchant_id=str(trigger["merchant_id"]),
        customer_id=trigger.get("customer_id"),
        strategy=strategy,
        priority_score=score,
        selected_facts=facts,
        cta=cta,
        rationale=rationale,
    )


def should_suppress(
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> bool:
    kind = str(trigger.get("kind") or "")
    payload = trigger.get("payload") or {}
    if kind not in STRATEGY_BY_KIND:
        return True
    if kind == "festival_upcoming":
        days_until = payload.get("days_until")
        if isinstance(days_until, int) and days_until > 45:
            return True
    if kind == "dormant_with_vera":
        return not (_useful_last_topic(payload.get("last_topic")) and _dormant_support_facts(payload.get("last_topic"), merchant))
    if kind == "curious_ask_due":
        return _strong_merchant_anchor(merchant) is None
    return False


def decision_signals(
    kind: str,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> DecisionSignals:
    payload = trigger.get("payload") or {}
    active_offers = active_offer_titles(merchant)
    history = merchant.get("conversation_history") or []
    category_slug = category.get("slug")
    category_relevance = 1
    if kind == "festival_upcoming" and payload.get("category_relevance"):
        category_relevance = 1 if category_slug in payload.get("category_relevance", []) else -2
    days_until = payload.get("days_until")
    premature_penalty = 80 if kind == "festival_upcoming" and isinstance(days_until, int) and days_until > 30 else 0
    actionable_now = 2 if kind in {"perf_dip", "perf_spike", "gbp_unverified", "review_theme_emerged", "milestone_reached", "category_seasonal", "seasonal_perf_dip"} else 1
    if kind == "festival_upcoming" and isinstance(days_until, int):
        actionable_now = 2 if days_until <= 30 else 0
    merchant_specificity = 1
    if merchant.get("performance") or merchant.get("customer_aggregate") or merchant.get("signals"):
        merchant_specificity += 1
    if kind == "dormant_with_vera":
        actionable_now = 1 if _useful_last_topic(payload.get("last_topic")) and _dormant_support_facts(payload.get("last_topic"), merchant) else 0
    if kind == "curious_ask_due" and _strong_merchant_anchor(merchant):
        actionable_now = 1
        merchant_specificity += 1
    conversation_continuity = 1 if history or _useful_last_topic(payload.get("last_topic")) else 0
    offer_alignment = 1 if active_offers else 0
    generic_penalty = 40 if kind in {"curious_ask_due", "category_seasonal", "dormant_with_vera"} and not (history or active_offers or payload.get("trends") or payload.get("last_topic")) else 0
    return DecisionSignals(
        actionable_now=actionable_now,
        merchant_specificity=merchant_specificity,
        category_relevance=category_relevance,
        conversation_continuity=conversation_continuity,
        offer_alignment=offer_alignment,
        generic_context_penalty=generic_penalty,
        premature_timing_penalty=premature_penalty,
    )


def priority_score(trigger: dict[str, Any], facts: list[SelectedFact], signals: DecisionSignals | None = None) -> int:
    kind = str(trigger.get("kind") or "")
    urgency = int(trigger.get("urgency") or 0)
    scope_bonus = 20 if trigger.get("scope") == "customer" else 0
    fact_bonus = min(len(facts), 3) * 5
    signal_bonus = 0
    penalty = 0
    if signals:
        signal_bonus = (
            signals.actionable_now * 20
            + signals.merchant_specificity * 12
            + signals.category_relevance * 15
            + signals.conversation_continuity * 10
            + signals.offer_alignment * 8
        )
        penalty = signals.generic_context_penalty + signals.premature_timing_penalty
    return urgency * 60 + KIND_PRIORITY_BONUS.get(kind, 0) + scope_bonus + fact_bonus + signal_bonus - penalty


def _useful_last_topic(value: Any) -> bool:
    if not value:
        return False
    text = str(value).strip().lower()
    return text not in {"none", "unknown", "n/a", "na", "general", "followup"}


def _strong_merchant_anchor(merchant: dict[str, Any]) -> str | None:
    performance = merchant.get("performance") or {}
    delta = performance.get("delta_7d") or {}
    if isinstance(delta, dict):
        for metric, value in delta.items():
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if abs(number) >= 0.05:
                return f"{metric}:{_pct(number, positive=number > 0)}"

    signals = [str(signal) for signal in merchant.get("signals", []) or []]
    generic_signals = {"no_active_offers", "no_recent_conversation", "delivery_not_set_up"}
    for signal in signals:
        if signal and signal not in generic_signals and not signal.startswith("dormant_with_vera"):
            return signal

    review_themes = merchant.get("review_themes") or []
    if review_themes:
        first = review_themes[0] if isinstance(review_themes[0], dict) else {}
        theme = first.get("theme")
        if theme:
            return f"review_theme:{theme}"

    history = merchant.get("conversation_history") or []
    if history:
        return "recent_conversation"

    return None


def _dormant_support_facts(last_topic: Any, merchant: dict[str, Any]) -> list[str]:
    if not _useful_last_topic(last_topic):
        return []
    topic = str(last_topic).lower()
    facts: list[str] = []
    subscription = merchant.get("subscription") or {}
    performance = merchant.get("performance") or {}
    delta = performance.get("delta_7d") or {}
    aggregate = merchant.get("customer_aggregate") or {}
    signals = [str(signal) for signal in merchant.get("signals", []) or []]

    if "subscription" in topic or "expiry" in topic or "renewal" in topic:
        if subscription.get("status") == "expired":
            days = subscription.get("days_since_expiry")
            facts.append(f"expired:{days}" if days is not None else "expired")
        for metric in ("calls_pct", "views_pct", "ctr_pct"):
            value = delta.get(metric) if isinstance(delta, dict) else None
            try:
                if value is not None and float(value) < 0:
                    facts.append(f"{metric}:{_pct(value)}")
                    break
            except (TypeError, ValueError):
                continue
        if aggregate.get("lapsed_90d_plus") is not None:
            facts.append(f"lapsed_90d_plus:{aggregate.get('lapsed_90d_plus')}")
        if any(signal in {"winback_eligible", "perf_dip_post_expiry"} for signal in signals):
            facts.append("winback_signal")
    elif merchant.get("conversation_history"):
        facts.append("recent_conversation")
    elif merchant.get("review_themes"):
        facts.append("review_theme")

    return facts


def select_facts(
    kind: str,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> list[SelectedFact]:
    payload = trigger.get("payload") or {}
    facts: list[SelectedFact] = []

    def add(label: str, value: Any) -> None:
        if value is None or value == "" or len(facts) >= 3:
            return
        facts.append(SelectedFact(label=label, value=_format_value(value)))

    if kind == "perf_dip":
        add("metric", payload.get("metric"))
        add("drop", _pct(payload.get("delta_pct")))
        add("baseline", payload.get("vs_baseline"))
    elif kind == "recall_due":
        add("service due", payload.get("service_due"))
        add("last visit", payload.get("last_service_date"))
        add("slots", _slot_labels(payload.get("available_slots")))
    elif kind == "ipl_match_today":
        add("match", payload.get("match"))
        add("venue", payload.get("venue"))
        add("time", payload.get("match_time_iso"))
    elif kind == "customer_lapsed_hard":
        add("days away", payload.get("days_since_last_visit"))
        add("previous focus", payload.get("previous_focus"))
        add("membership", _months(payload.get("previous_membership_months")))
    elif kind == "supply_alert":
        add("molecule", payload.get("molecule"))
        add("batches", payload.get("affected_batches"))
        add("manufacturer", payload.get("manufacturer"))
    elif kind == "chronic_refill_due":
        add("medicines", payload.get("molecule_list"))
        add("runs out", payload.get("stock_runs_out_iso"))
        add("address saved", payload.get("delivery_address_saved"))
    elif kind == "active_planning_intent":
        add("topic", payload.get("intent_topic"))
        add("merchant said", payload.get("merchant_last_message"))
    elif kind == "regulation_change":
        add("deadline", payload.get("deadline_iso"))
        add("digest item", _digest_title(category, payload.get("top_item_id")))
        add("source", _digest_source(category, payload.get("top_item_id")))
    elif kind == "renewal_due":
        add("days remaining", payload.get("days_remaining"))
        add("plan", payload.get("plan"))
        add("amount", _rupees(payload.get("renewal_amount")))
    elif kind == "festival_upcoming":
        add("festival", payload.get("festival"))
        add("date", payload.get("date"))
        add("days until", payload.get("days_until"))
    elif kind == "wedding_package_followup":
        add("wedding date", payload.get("wedding_date"))
        add("days to wedding", payload.get("days_to_wedding"))
        add("trial", payload.get("trial_completed"))
    elif kind == "winback_eligible":
        add("expired", _days(payload.get("days_since_expiry")))
        add("performance dip", _pct(payload.get("perf_dip_pct")))
        add("lapsed customers", payload.get("lapsed_customers_added_since_expiry"))
    elif kind == "review_theme_emerged":
        add("theme", payload.get("theme"))
        add("mentions", payload.get("occurrences_30d"))
        add("quote", payload.get("common_quote"))
    elif kind == "milestone_reached":
        add("metric", payload.get("metric"))
        add("current", payload.get("value_now"))
        add("milestone", payload.get("milestone_value"))
    elif kind == "seasonal_perf_dip":
        add("metric", payload.get("metric"))
        add("drop", _pct(payload.get("delta_pct")))
        add("season", payload.get("season_note"))
    elif kind == "trial_followup":
        add("trial date", payload.get("trial_date"))
        add("next slot", _slot_labels(payload.get("next_session_options")))
    elif kind == "category_seasonal":
        add("season", payload.get("season"))
        add("trends", payload.get("trends"))
        add("shelf action", payload.get("shelf_action_recommended"))
    elif kind == "gbp_unverified":
        add("verified", payload.get("verified"))
        add("path", payload.get("verification_path"))
        add("uplift", _pct(payload.get("estimated_uplift_pct"), positive=True))
    elif kind == "cde_opportunity":
        add("credits", payload.get("credits"))
        add("fee", payload.get("fee"))
        add("digest item", _digest_title(category, payload.get("digest_item_id")))
    elif kind == "competitor_opened":
        add("competitor", payload.get("competitor_name"))
        add("distance", _km(payload.get("distance_km")))
        add("their offer", payload.get("their_offer"))
    elif kind == "perf_spike":
        add("metric", payload.get("metric"))
        add("increase", _pct(payload.get("delta_pct"), positive=True))
        add("driver", payload.get("likely_driver"))
    elif kind == "research_digest":
        add("digest item", _digest_title(category, payload.get("top_item_id")))
        add("source", _digest_source(category, payload.get("top_item_id")))
        add("trial size", _digest_field(category, payload.get("top_item_id"), "trial_n"))
    elif kind == "curious_ask_due":
        add("ask", payload.get("ask_template"))
        add("anchor", _strong_merchant_anchor(merchant))
        add("active offers", active_offer_titles(merchant))
    elif kind == "dormant_with_vera":
        add("last topic", payload.get("last_topic"))
        add("support", _dormant_support_facts(payload.get("last_topic"), merchant))
    else:
        add("trigger", kind.replace("_", " "))

    if len(facts) < 3:
        for title in active_offer_titles(merchant, limit=1):
            add("active offer", title)
    if len(facts) < 3 and customer:
        add("customer state", customer.get("state"))
    return facts[:3]


def _digest_item(category: dict[str, Any], item_id: Any) -> dict[str, Any] | None:
    if not item_id:
        return None
    for item in category.get("digest", []) or []:
        if item.get("id") == item_id:
            return item
    return None


def _digest_title(category: dict[str, Any], item_id: Any) -> str | None:
    item = _digest_item(category, item_id)
    return item.get("title") if item else None


def _digest_source(category: dict[str, Any], item_id: Any) -> str | None:
    item = _digest_item(category, item_id)
    return item.get("source") if item else None


def _digest_field(category: dict[str, Any], item_id: Any, field: str) -> Any:
    item = _digest_item(category, item_id)
    return item.get(field) if item else None


def _format_value(value: Any) -> str:
    if isinstance(value, list):
        return normalize_currency_text(", ".join(str(v) for v in value if v is not None))
    if isinstance(value, bool):
        return "yes" if value else "no"
    return normalize_currency_text(str(value))


def _pct(value: Any, positive: bool = False) -> str | None:
    if value is None:
        return None
    try:
        number = float(value) * 100
    except (TypeError, ValueError):
        return str(value)
    sign = "+" if positive and number > 0 else ""
    return f"{sign}{number:.0f}%"


def _rupees(value: Any) -> str | None:
    if value is None:
        return None
    return f"₹{value}"


def _days(value: Any) -> str | None:
    if value is None:
        return None
    return f"{value} days"


def _months(value: Any) -> str | None:
    if value is None:
        return None
    return f"{value} months"


def _km(value: Any) -> str | None:
    if value is None:
        return None
    return f"{value} km"


def _slot_labels(slots: Any) -> str | None:
    if not isinstance(slots, list):
        return None
    labels = [slot.get("label") for slot in slots if isinstance(slot, dict) and slot.get("label")]
    return " or ".join(labels[:2]) if labels else None
