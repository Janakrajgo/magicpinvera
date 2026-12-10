from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.llm_client import LLM_CLIENT  # noqa: E402


@pytest.fixture(autouse=True)
def _disable_live_llm_by_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(LLM_CLIENT, "enabled", False)
    LLM_CLIENT.reset_state()
