from __future__ import annotations

import re
from typing import Any

from app.formatters import normalize_currency_text


DEFAULT_TABOOS = ("guaranteed", "miracle", "best in city", "100% safe")


def category_slug(category: dict[str, Any] | None) -> str:
    return str((category or {}).get("slug") or "general")


def tone_label(category: dict[str, Any] | None) -> str:
    voice = (category or {}).get("voice", {})
    return str(voice.get("tone") or "practical")


def taboo_phrases(category: dict[str, Any] | None) -> list[str]:
    voice = (category or {}).get("voice", {})
    phrases = list(voice.get("vocab_taboo") or [])
    phrases.extend(DEFAULT_TABOOS)
    return sorted({p for p in phrases if p})


def salutation(merchant: dict[str, Any], category: dict[str, Any] | None) -> str:
    identity = merchant.get("identity", {})
    owner = identity.get("owner_first_name")
    name = identity.get("name") or merchant.get("merchant_id", "there")
    slug = category_slug(category)
    if slug == "dentists" and owner:
        return f"Dr. {owner}" if not str(owner).lower().startswith("dr") else str(owner)
    return str(owner or name)


def merchant_label(merchant: dict[str, Any]) -> str:
    identity = merchant.get("identity", {})
    parts = [identity.get("name"), identity.get("locality"), identity.get("city")]
    return ", ".join(str(p) for p in parts if p)


def clean_body(body: str, category: dict[str, Any] | None) -> str:
    cleaned = normalize_currency_text(re.sub(r"\s+", " ", body).strip())
    for phrase in taboo_phrases(category):
        if not phrase:
            continue
        cleaned = re.sub(re.escape(phrase), "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def active_offer_titles(merchant: dict[str, Any], limit: int = 2) -> list[str]:
    offers = []
    for offer in merchant.get("offers", []) or []:
        if offer.get("status") == "active" and offer.get("title"):
            offers.append(str(offer["title"]))
    return offers[:limit]
