from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.store import InMemoryStore
from app.strategies import Decision, build_decision, should_suppress


def decisions_for_tick(store: InMemoryStore, available_triggers: list[str], limit: int = 20, now: datetime | None = None) -> list[Decision]:
    decisions: list[tuple[Decision, str, str]] = []
    seen_trigger_ids: set[str] = set()
    for trigger_id in available_triggers:
        if trigger_id in seen_trigger_ids:
            continue
        seen_trigger_ids.add(trigger_id)
        trigger = store.get_payload("trigger", trigger_id)
        if not trigger:
            continue
        suppression_key = str(trigger.get("suppression_key") or "")
        if suppression_key and suppression_key in store.used_suppression_keys:
            continue
        merchant = store.get_payload("merchant", trigger.get("merchant_id"))
        if not merchant:
            continue
        category = store.get_payload("category", merchant.get("category_slug"))
        if not category:
            continue
        customer = store.get_payload("customer", trigger.get("customer_id")) if trigger.get("customer_id") else None
        if trigger.get("scope") == "customer" and not customer:
            continue
        if should_suppress(trigger, merchant, category, customer):
            continue

        decision = build_decision(trigger_id, trigger, merchant, category, customer)
        decisions.append((decision, _expires_at(trigger), trigger_id))

    decisions.sort(key=lambda item: (-item[0].priority_score, item[1], item[2]))
    return [decision for decision, _, _ in decisions[:limit]]


def contexts_for_decision(
    store: InMemoryStore,
    decision: Decision,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    trigger = store.get_payload("trigger", decision.trigger_id)
    merchant = store.get_payload("merchant", decision.merchant_id)
    if not trigger or not merchant:
        raise KeyError("Decision refers to missing trigger or merchant context")
    category = store.get_payload("category", merchant.get("category_slug")) or {}
    customer = store.get_payload("customer", decision.customer_id) if decision.customer_id else None
    return trigger, merchant, category, customer


def _expires_at(trigger: dict[str, Any]) -> str:
    raw = trigger.get("expires_at")
    if not raw:
        return datetime.max.replace(tzinfo=timezone.utc).isoformat()
    return str(raw)


def _is_expired(trigger: dict[str, Any], now: datetime) -> bool:
    expires_at = _parse_datetime(trigger.get("expires_at"))
    if expires_at is None:
        return False
    normalized_now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return expires_at <= normalized_now.astimezone(expires_at.tzinfo or timezone.utc)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif value:
        text = str(value)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
