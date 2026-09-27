from __future__ import annotations

import re
from typing import Any, Callable

from app.category_style import active_offer_titles, clean_body, merchant_label, salutation, tone_label
from app.formatters import (
    format_bool,
    format_date,
    format_datetime,
    format_duration_token,
    format_list,
    format_percent,
    format_rupees,
    format_slots,
    humanize_identifier,
)
from app.models import ReplyRequest, ReplyResponse, TickAction
from app.store import InMemoryStore
from app.strategies import Decision


AUTO_REPLY_PATTERNS = (
    "thank you for contacting",
    "our team will respond",
    "automated assistant",
    "we will get back",
)
STOP_PATTERNS = ("stop", "unsubscribe", "opt out", "opt-out", "not interested", "don't message", "do not message", "useless", "spam")
COMMIT_PATTERNS = ("yes", "ok", "okay", "go ahead", "let's do it", "lets do it", "confirm", "send")


def compose_action_from_decision(
    store: InMemoryStore,
    decision: Decision,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> TickAction | None:
    suppression_key = trigger.get("suppression_key", "")
    if suppression_key and suppression_key in store.used_suppression_keys:
        return None

    body = clean_body(render_body(decision, trigger, merchant, category, customer), category)
    conversation_id = f"conv_{decision.merchant_id}_{decision.trigger_id}"
    action = TickAction(
        conversation_id=conversation_id,
        merchant_id=decision.merchant_id,
        customer_id=decision.customer_id,
        send_as="merchant_on_behalf" if decision.customer_id else "vera",
        trigger_id=decision.trigger_id,
        template_name=_template_name(decision, customer),
        template_params=_template_params(decision, merchant, category, customer),
        body=body,
        cta=decision.cta,
        suppression_key=suppression_key,
        rationale=render_rationale(decision, trigger),
    )
    store.used_suppression_keys.add(suppression_key)
    store.conversations.setdefault(conversation_id, []).append({"from": "bot", "body": body})
    return action


def compose_action(
    store: InMemoryStore,
    trigger_id: str,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> TickAction | None:
    from app.strategies import build_decision

    decision = build_decision(trigger_id, trigger, merchant, category, customer)
    return compose_action_from_decision(store, decision, trigger, merchant, category, customer)


def compose_reply(store: InMemoryStore, req: ReplyRequest) -> ReplyResponse:
    turns = store.conversations.setdefault(req.conversation_id, [])
    turns.append({"from": req.from_role, "body": req.message})
    normalized = _normalize(req.message)
    repeated_count = sum(1 for turn in turns if turn.get("from") == req.from_role and _normalize(turn.get("body", "")) == normalized)

    if any(pattern in normalized for pattern in STOP_PATTERNS):
        return ReplyResponse(action="end", rationale="Merchant or customer explicitly asked to stop or showed clear hostility.")

    if any(pattern in normalized for pattern in AUTO_REPLY_PATTERNS):
        if repeated_count >= 3:
            return ReplyResponse(action="end", rationale="Same auto-reply repeated three times; ending the conversation.")
        return ReplyResponse(action="wait", wait_seconds=14400, rationale="Detected likely WhatsApp Business auto-reply; backing off.")

    if any(pattern in normalized for pattern in COMMIT_PATTERNS):
        body = "Great, I will move this forward. Reply CONFIRM and I will prepare the next draft from the context already shared."
        turns.append({"from": "bot", "body": body})
        return ReplyResponse(action="send", body=body, cta="binary_confirm_cancel", rationale="Merchant showed intent, so the next step switches to action instead of more qualification.")

    if "gst" in normalized or "tax" in normalized:
        body = "That part is better handled by your CA. For this Vera task, I can help with the profile, offer, post, or customer message already in progress."
        turns.append({"from": "bot", "body": body})
        return ReplyResponse(action="send", body=body, cta="open_ended", rationale="Politely declined off-topic work and redirected to the active Vera scope.")

    body = "Understood. I will keep this simple: share one detail you want changed, and I will draft the next version."
    turns.append({"from": "bot", "body": body})
    return ReplyResponse(action="send", body=body, cta="open_ended", rationale="Acknowledged the reply and asked for the next concrete input.")


def render_body(
    decision: Decision,
    trigger: dict[str, Any],
    merchant: dict[str, Any],
    category: dict[str, Any],
    customer: dict[str, Any] | None,
) -> str:
    renderer = RENDERERS.get(decision.strategy, _render_generic)
    return renderer(decision, trigger, merchant, category, customer)


def render_rationale(decision: Decision, trigger: dict[str, Any]) -> str:
    kind = humanize_identifier(trigger.get("kind"))
    scope = "customer-facing" if decision.customer_id else "merchant-facing"
    facts = _fact_summary(decision)
    if facts:
        return f"Recommended a timely {scope} action for {kind} because the available context shows {facts}."
    return f"Recommended a timely {scope} action for {kind} using only the available context."


def _render_performance_recovery(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    metric = humanize_identifier(payload.get("metric"))
    drop = _drop_percent(payload.get("delta_pct"))
    window = format_duration_token(payload.get("window"))
    baseline = payload.get("vs_baseline")
    baseline_text = f" against baseline {baseline}" if baseline is not None else ""
    return f"{salutation(merchant, category)}, {metric} {_verb_for_metric(metric)} down {drop} over {window}{baseline_text}. Want me to draft a recovery post?"


def _render_performance_amplify(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    metric = humanize_identifier(payload.get("metric"))
    increase = format_percent(payload.get("delta_pct"), signed=True)
    driver = humanize_identifier(payload.get("likely_driver"))
    driver_text = f", likely from {driver}" if driver else ""
    return f"{salutation(merchant, category)}, {metric} {_verb_for_metric(metric)} up {increase}{driver_text}. Want me to extend this with a follow-up post while demand is warm?"


def _render_customer_recall(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    service = humanize_identifier(payload.get("service_due"))
    last_visit = format_date(payload.get("last_service_date"))
    due_date = format_date(payload.get("due_date"))
    slots = format_slots(payload.get("available_slots"))
    service_text = f"your {service} recall" if service else "your recall"
    visit_text = f" Last visit: {last_visit}." if last_visit else ""
    slot_text = f" Slots available: {slots}." if slots else ""
    cta = "Reply 1 or 2 to pick a slot, or STOP to opt out." if slots and " or " in slots else "Reply YES for a callback, or STOP to opt out."
    return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. {service_text} is due on {due_date}.{visit_text}{slot_text} {cta}"


def _render_local_event_plan(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    day_text = "weeknight" if payload.get("is_weeknight") is True else "weekend" if payload.get("is_weeknight") is False else "match-day"
    return f"{salutation(merchant, category)}, {payload.get('match')} at {payload.get('venue')} is on {format_datetime(payload.get('match_time_iso'))}; it falls on a {day_text}. Want me to draft the campaign copy?"


def _render_planning_continuation(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    topic = humanize_identifier(payload.get("intent_topic"))
    offers = active_offer_titles(merchant, limit=1)
    offer_text = f" anchored on your active {offers[0]}" if offers else ""
    said_text = f' You said: "{payload.get("merchant_last_message")}".' if payload.get("merchant_last_message") else ""
    return f"{salutation(merchant, category)}, {topic} first draft{offer_text}: 3 tiers, clear order cutoff, and one WhatsApp pitch for nearby offices.{said_text} I can turn this into the final merchant-ready copy next."


def _render_seasonal_reframe(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    expected = "expected " if payload.get("is_expected_seasonal") else ""
    metric = humanize_identifier(payload.get("metric"))
    retention_anchor = _retention_anchor(merchant)
    if category.get("slug") == "gyms":
        anchor_text = f" You already have {retention_anchor}, so retention is the better lever than chasing cold leads right now." if retention_anchor else " Retention is the better lever than chasing cold leads right now."
        return f"{salutation(merchant, category)}, {metric} {_verb_for_metric(metric)} down {_drop_percent(payload.get('delta_pct'))} in the {humanize_identifier(payload.get('season_note'))}; this is an {expected}acquisition lull.{anchor_text} Want me to draft a 14-day member challenge?"
    anchor_text = f" You have {retention_anchor} to work with." if retention_anchor else ""
    return f"{salutation(merchant, category)}, {metric} {_verb_for_metric(metric)} down {_drop_percent(payload.get('delta_pct'))} in the {humanize_identifier(payload.get('season_note'))}; this is an {expected}acquisition lull.{anchor_text} Want me to draft a retention challenge?"


def _render_customer_winback(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    months = payload.get("previous_membership_months")
    membership = f" after {months} months with us" if months else ""
    focus = humanize_identifier(payload.get("previous_focus"))
    focus_text = f" Your earlier focus was {focus}." if focus else ""
    return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. It has been {payload.get('days_since_last_visit')} days since your last visit{membership}.{focus_text} No pressure; reply YES for a trial slot, or STOP to opt out."


def _render_compliance_alert(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    if trigger.get("kind") == "supply_alert":
        return f"{salutation(merchant, category)}, alert for {payload.get('molecule')}: affected batches {format_list(payload.get('affected_batches'))} from {payload.get('manufacturer')}. Want me to draft the customer WhatsApp update?"
    digest = _digest_item(category, payload.get("top_item_id"))
    title = digest.get("title") if digest else humanize_identifier(payload.get("top_item_id"))
    source = f" Source: {digest.get('source')}." if digest and digest.get("source") else ""
    return f"{salutation(merchant, category)}, compliance update: {title}. Deadline: {format_date(payload.get('deadline_iso'))}.{source} Want me to draft the action note?"


def _render_customer_refill(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    address = format_bool(payload.get("delivery_address_saved"), true_text="saved address", false_text="address not saved")
    return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. Your refill for {format_list(payload.get('molecule_list'))} runs out on {format_date(payload.get('stock_runs_out_iso'))}. Delivery address: {address}. Reply CONFIRM to dispatch, or STOP to opt out."


def _render_customer_followup(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    if trigger.get("kind") == "wedding_package_followup":
        return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. Your wedding is on {format_date(payload.get('wedding_date'))} ({payload.get('days_to_wedding')} days away), and your trial was on {format_date(payload.get('trial_completed'))}. The next step is {humanize_identifier(payload.get('next_step_window_open'))}. Reply YES if this works, or STOP to opt out."
    slots = format_slots(payload.get("next_session_options"))
    slot_text = f" Next option: {slots}." if slots else ""
    return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. Following up on your trial from {format_date(payload.get('trial_date'))}.{slot_text} Reply YES if this works, or STOP to opt out."


def _render_competitive_response(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    return f"{salutation(merchant, category)}, {payload.get('competitor_name')} opened {payload.get('distance_km')} km away on {format_date(payload.get('opened_date'))} with {payload.get('their_offer')}. Want me to draft a response offer?"


def _render_seasonal_action(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    if trigger.get("kind") == "festival_upcoming":
        return f"{salutation(merchant, category)}, {payload.get('festival')} is {payload.get('days_until')} days away on {format_date(payload.get('date'))}. Want me to draft one timely seasonal post for your category?"
    trends = payload.get("trends", [])
    trend_text = _trend_recommendation(category.get("slug"), trends)
    return f"{salutation(merchant, category)}, {humanize_identifier(payload.get('season'))} demand is shifting: {trend_text}. Want me to draft the operational post?"


def _render_renewal_nudge(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    return f"{salutation(merchant, category)}, your {payload.get('plan')} renewal is due in {payload.get('days_remaining')} days at {format_rupees(payload.get('renewal_amount'))}. Want me to prepare the renewal message?"


def _render_review_recovery(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    quote = f' One quote says: "{payload.get("common_quote")}".' if payload.get("common_quote") else ""
    return f"{salutation(merchant, category)}, {payload.get('occurrences_30d')} reviews now mention {humanize_identifier(payload.get('theme'))}.{quote} Want me to draft the reply and fix post?"


def _render_milestone_push(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    metric = humanize_identifier(payload.get("metric"))
    return f"{salutation(merchant, category)}, {metric} is at {payload.get('value_now')} and close to {payload.get('milestone_value')}. Want me to draft a review push so you cross it this week?"


def _render_gbp_verification(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    return f"{salutation(merchant, category)}, your Google profile is still unverified; the grounded uplift estimate is {format_percent(payload.get('estimated_uplift_pct'), signed=True)}. Want me to send a simple {humanize_identifier(payload.get('verification_path'))} checklist?"


def _render_research_digest(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    digest = _digest_item(category, trigger.get("payload", {}).get("top_item_id"))
    if not digest:
        return _render_generic(decision, trigger, merchant, category, customer)
    trial = f" ({digest['trial_n']} patients)" if digest.get("trial_n") else ""
    return f"{salutation(merchant, category)}, new {humanize_identifier(digest.get('kind'))} item: {digest.get('title')}{trial}. Source: {digest.get('source')}. Want me to pull this and draft a shareable note?"


def _render_professional_development(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    digest = _digest_item(category, payload.get("digest_item_id"))
    title = digest.get("title") if digest else humanize_identifier(payload.get("digest_item_id"))
    source = f" from {digest.get('source')}" if digest and digest.get("source") else ""
    date = f" on {format_datetime(digest.get('date'))}" if digest and digest.get("date") else ""
    return f"{salutation(merchant, category)}, CDE opportunity{source}: {title}{date}. Credits: {payload.get('credits')}; fee: {humanize_identifier(payload.get('fee'))}. Want me to pull the registration details?"


def _render_curious_ask(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    ask = humanize_identifier(trigger.get("payload", {}).get("ask_template"))
    offers = active_offer_titles(merchant, limit=1)
    anchor = _merchant_anchor(merchant)
    offer_text = f" I can turn your answer into a post around {offers[0]}." if offers else " I can turn your answer into a useful Google post."
    return f"{salutation(merchant, category)}, {anchor} Quick check: {ask}?{offer_text}"


def _render_dormancy_reengage(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    topic = humanize_identifier(payload.get("last_topic"))
    support = _dormant_support_summary(payload.get("last_topic"), merchant)
    return f"{salutation(merchant, category)}, on the {topic} thread, {support}. Want me to draft the restart note?"


def _render_merchant_winback(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    payload = trigger.get("payload", {})
    return f"{salutation(merchant, category)}, your plan expired {payload.get('days_since_expiry')} days ago; performance is down {format_percent(payload.get('perf_dip_pct'))} and {payload.get('lapsed_customers_added_since_expiry')} lapsed customers were added since expiry. Want me to draft the restart plan?"


def _render_generic(decision: Decision, trigger: dict[str, Any], merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> str:
    facts = _fact_summary(decision)
    if customer:
        return f"Hi {_customer_name(customer)}, {_merchant_name(merchant)} here. {facts}. Reply YES if this works, or STOP to opt out."
    return f"{salutation(merchant, category)}, {facts}. Want me to draft the next step?"


RENDERERS: dict[str, Callable[[Decision, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any] | None], str]] = {
    "compliance_alert": _render_compliance_alert,
    "competitive_response": _render_competitive_response,
    "curious_ask": _render_curious_ask,
    "customer_followup": _render_customer_followup,
    "customer_recall": _render_customer_recall,
    "customer_refill": _render_customer_refill,
    "customer_winback": _render_customer_winback,
    "dormancy_reengage": _render_dormancy_reengage,
    "gbp_verification": _render_gbp_verification,
    "local_event_plan": _render_local_event_plan,
    "merchant_winback": _render_merchant_winback,
    "milestone_push": _render_milestone_push,
    "performance_amplify": _render_performance_amplify,
    "performance_recovery": _render_performance_recovery,
    "planning_continuation": _render_planning_continuation,
    "professional_development": _render_professional_development,
    "renewal_nudge": _render_renewal_nudge,
    "research_digest": _render_research_digest,
    "review_recovery": _render_review_recovery,
    "seasonal_action": _render_seasonal_action,
    "seasonal_reframe": _render_seasonal_reframe,
}


def _template_name(decision: Decision, customer: dict[str, Any] | None) -> str:
    return f"{'merchant' if customer else 'vera'}_{decision.strategy}_v1"


def _template_params(decision: Decision, merchant: dict[str, Any], category: dict[str, Any], customer: dict[str, Any] | None) -> list[str]:
    if customer:
        return [_customer_name(customer), _merchant_name(merchant), tone_label(category)]
    return [salutation(merchant, category), merchant_label(merchant), tone_label(category)]


def _fact_summary(decision: Decision) -> str:
    if not decision.selected_facts:
        return humanize_identifier(decision.strategy)
    facts = []
    for fact in decision.selected_facts:
        label = humanize_identifier(fact.label)
        value = _humanize_fact_value(fact.value)
        facts.append(f"{label} {value}" if label else value)
    return "; ".join(facts)


def _humanize_fact_value(value: Any) -> str:
    text = str(value or "")
    if "T" in text and ("+" in text or text.endswith("Z")):
        return format_datetime(text)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return format_date(text)
    if "_" in text:
        return humanize_identifier(text)
    return text


def _customer_name(customer: dict[str, Any] | None) -> str:
    return str((customer or {}).get("identity", {}).get("name") or "there")


def _merchant_name(merchant: dict[str, Any]) -> str:
    return str(merchant.get("identity", {}).get("name") or "the merchant")


def _digest_item(category: dict[str, Any], item_id: Any) -> dict[str, Any] | None:
    if not item_id:
        return None
    for item in category.get("digest", []) or []:
        if item.get("id") == item_id:
            return item
    return None


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def _drop_percent(value: Any) -> str:
    return format_percent(value).lstrip("-")


def _verb_for_metric(metric: str) -> str:
    return "are" if metric.lower() in {"calls", "views", "directions", "leads", "orders", "reviews"} else "is"


def _trend_recommendation(category_slug: str | None, trends: Any) -> str:
    trend_items = [humanize_identifier(item) for item in trends] if isinstance(trends, list) else []
    if category_slug == "pharmacies" and trend_items:
        return f"{format_list(trend_items[:3])}. Move the rising-demand items to counter visibility"
    if trend_items:
        return f"{format_list(trend_items[:3])}. Lead with the strongest service in this week's post"
    return "use the seasonal demand shift in one practical post"


def _merchant_anchor(merchant: dict[str, Any]) -> str:
    performance = merchant.get("performance") or {}
    delta = performance.get("delta_7d") or {}
    if isinstance(delta, dict):
        for metric, value in delta.items():
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if abs(number) >= 0.05:
                direction = "up" if number > 0 else "down"
                return f"{humanize_identifier(metric.removesuffix('_pct'))} {_verb_for_metric(humanize_identifier(metric.removesuffix('_pct')))} {direction} {format_percent(abs(number))} over the last 7 days."
    history = merchant.get("conversation_history") or []
    for turn in reversed(history):
        if turn.get("engagement") or turn.get("body"):
            engagement = humanize_identifier(turn.get("engagement"))
            return f"Recent context: {engagement}."
    signals = merchant.get("signals") or []
    if signals:
        return f"Current signal: {humanize_identifier(signals[0])}."
    return "One useful update for this week."


def _retention_anchor(merchant: dict[str, Any]) -> str:
    aggregate = merchant.get("customer_aggregate") or {}
    if aggregate.get("total_active_members") is not None:
        return f"{aggregate['total_active_members']} active members"
    if aggregate.get("monthly_churn_pct") is not None:
        return f"{format_percent(aggregate['monthly_churn_pct'])} monthly churn"
    if aggregate.get("trial_to_paid_pct") is not None:
        return f"{format_percent(aggregate['trial_to_paid_pct'])} trial-to-paid conversion"
    for key, value in aggregate.items():
        if "retention" in str(key) and value is not None:
            return f"{format_percent(value)} {humanize_identifier(key)}"
    return ""


def _dormant_support_summary(last_topic: Any, merchant: dict[str, Any]) -> str:
    topic = str(last_topic or "").lower()
    subscription = merchant.get("subscription") or {}
    performance = merchant.get("performance") or {}
    delta = performance.get("delta_7d") or {}
    aggregate = merchant.get("customer_aggregate") or {}
    parts: list[str] = []
    if "subscription" in topic or "expiry" in topic or "renewal" in topic:
        if subscription.get("status") == "expired":
            days = subscription.get("days_since_expiry")
            parts.append(f"your {subscription.get('plan', 'plan')} has been expired for {days} days" if days is not None else "your plan is expired")
        calls_delta = delta.get("calls_pct") if isinstance(delta, dict) else None
        if calls_delta is not None:
            try:
                if float(calls_delta) < 0:
                    parts.append(f"calls are down {format_percent(abs(float(calls_delta)))}")
            except (TypeError, ValueError):
                pass
        if aggregate.get("lapsed_90d_plus") is not None:
            parts.append(f"{aggregate['lapsed_90d_plus']} customers are 90+ days lapsed")
    if not parts and merchant.get("conversation_history"):
        parts.append("there is recent conversation context to continue")
    if not parts and merchant.get("review_themes"):
        theme = merchant["review_themes"][0].get("theme")
        if theme:
            parts.append(f"reviews point to {humanize_identifier(theme)}")
    return format_list(parts[:2])
