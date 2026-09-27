from __future__ import annotations

from datetime import datetime
from typing import Any


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def humanize_identifier(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    phrase_replacements = {
        "skin_prep_program_30day": "30-day skin prep program",
        "post_resolution_window_apr_jun": "Apr-Jun post-resolution period",
        "corporate_bulk_thali_package": "corporate bulk thali package",
    }
    if text in phrase_replacements:
        return phrase_replacements[text]
    replacements = {
        "gbp": "Google profile",
        "rx": "Rx",
        "cde": "CDE",
        "dci": "DCI",
        "ida": "IDA",
        "ipl": "IPL",
        "apr": "Apr",
        "jun": "Jun",
    }
    parts = [part for part in text.replace("-", "_").split("_") if part]
    human_parts = []
    for part in parts:
        lower = part.lower()
        if lower in replacements:
            human_parts.append(replacements[lower])
        elif len(part) > 1 and part[:-3].isdigit() and part[-3:].isalpha():
            human_parts.append(f"{part[:-3]} {part[-3:]}")
        elif len(part) > 1 and part[:-2].isdigit() and part[-2:].isalpha():
            human_parts.append(f"{part[:-2]} {part[-2:]}")
        else:
            human_parts.append(part)
    return " ".join(human_parts)


def format_date(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = _parse_datetime(text)
    if not parsed:
        return text
    return f"{parsed.day} {MONTHS[parsed.month - 1]} {parsed.year}"


def format_datetime(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parsed = _parse_datetime(text)
    if not parsed:
        return text
    hour = parsed.hour % 12 or 12
    minute = f":{parsed.minute:02d}" if parsed.minute else ""
    suffix = "AM" if parsed.hour < 12 else "PM"
    return f"{parsed.day} {MONTHS[parsed.month - 1]} {parsed.year}, {hour}{minute} {suffix}"


def format_percent(value: Any, signed: bool = False) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str) and value.endswith("%"):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number) <= 1:
        number *= 100
    sign = "+" if signed and number > 0 else ""
    return f"{sign}{number:.0f}%"


def format_list(values: Any, conjunction: str = "and") -> str:
    if values is None:
        return ""
    if isinstance(values, str):
        items = [values]
    else:
        try:
            items = [str(item) for item in values if item is not None and str(item) != ""]
        except TypeError:
            items = [str(values)]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f" {conjunction} ".join(items)
    return f"{', '.join(items[:-1])}, {conjunction} {items[-1]}"


def format_slots(slots: Any) -> str:
    if not isinstance(slots, list):
        return ""
    labels = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        label = slot.get("label")
        if label:
            labels.append(str(label))
        elif slot.get("iso"):
            labels.append(format_datetime(slot["iso"]))
    return format_list(labels[:2], conjunction="or")


def format_bool(value: Any, true_text: str = "yes", false_text: str = "no") -> str:
    if value is True:
        return true_text
    if value is False:
        return false_text
    return str(value) if value is not None else ""


def format_duration_token(value: Any) -> str:
    text = str(value or "").strip()
    if text.endswith("d") and text[:-1].isdigit():
        return f"{text[:-1]} days"
    if text.endswith("mo") and text[:-2].isdigit():
        return f"{text[:-2]} months"
    return humanize_identifier(text)


def format_rupees(value: Any) -> str:
    if value is None or value == "":
        return ""
    text = str(value)
    text = text.replace("â‚¹", "Rs ").replace("₹", "Rs ")
    return text if text.strip().lower().startswith("rs") else f"Rs {text}"


def normalize_currency_text(value: str) -> str:
    return value.replace("â‚¹", "Rs ").replace("₹", "Rs ")


def first_present(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


def _parse_datetime(value: str) -> datetime | None:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None
