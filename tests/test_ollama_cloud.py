from __future__ import annotations

import io
import json
from urllib import error as urlerror

from fastapi.testclient import TestClient

import judge_simulator
from app.llm_client import LLM_CLIENT, OllamaCloudClient
from app.main import app
from app.store import STORE


client = TestClient(app)


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def setup_function():
    STORE.clear()
    LLM_CLIENT.reset_state()


def _seed_basic_tick():
    client.post(
        "/v1/context",
        json={
            "scope": "category",
            "context_id": "dentists",
            "version": 1,
            "delivered_at": "2026-04-26T10:00:00Z",
            "payload": {
                "slug": "dentists",
                "voice": {"tone": "peer_clinical", "vocab_taboo": ["guaranteed", "miracle"]},
                "digest": [
                    {
                        "id": "d_001",
                        "kind": "research",
                        "title": "3-month fluoride recall cuts caries 38% better",
                        "source": "JIDA Oct 2026, p.14",
                        "trial_n": 2100,
                    }
                ],
            },
        },
    )
    client.post(
        "/v1/context",
        json={
            "scope": "merchant",
            "context_id": "m_001",
            "version": 1,
            "delivered_at": "2026-04-26T10:00:00Z",
            "payload": {
                "merchant_id": "m_001",
                "category_slug": "dentists",
                "identity": {"name": "Dr. Meera's Dental Clinic", "owner_first_name": "Meera", "locality": "Lajpat Nagar", "city": "Delhi", "languages": ["en", "hi"]},
                "subscription": {"status": "active", "plan": "Pro", "days_remaining": 82},
                "performance": {"views": 2410, "calls": 18, "ctr": 0.021},
                "offers": [{"id": "o_1", "title": "Dental Cleaning @ ₹299", "status": "active"}],
                "conversation_history": [],
                "customer_aggregate": {"high_risk_adult_count": 124},
                "signals": ["high_risk_adult_cohort"],
            },
        },
    )
    client.post(
        "/v1/context",
        json={
            "scope": "trigger",
            "context_id": "trg_001",
            "version": 1,
            "delivered_at": "2026-04-26T10:00:00Z",
            "payload": {
                "id": "trg_001",
                "scope": "merchant",
                "kind": "research_digest",
                "source": "external",
                "merchant_id": "m_001",
                "customer_id": None,
                "payload": {"category": "dentists", "top_item_id": "d_001"},
                "urgency": 2,
                "suppression_key": "research:dentists:2026-W17",
                "expires_at": "2026-05-03T00:00:00Z",
            },
        },
    )


def test_ollama_cloud_client_sends_bearer_auth_and_parses_content(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeHTTPResponse({"message": {"content": '{"body": "ok", "cta": "open_ended"}'}})

    monkeypatch.setattr("app.llm_client.urlrequest.urlopen", fake_urlopen)
    llm = OllamaCloudClient(api_key="test-key", model="gemma4:31b", base_url="https://ollama.com", enabled=True)

    result = llm.chat([{"role": "user", "content": "hi"}])

    assert result == '{"body": "ok", "cta": "open_ended"}'
    assert captured["url"] == "https://ollama.com/api/chat"
    assert captured["auth"] == "Bearer test-key"
    assert captured["body"]["model"] == "gemma4:31b"
    assert captured["body"]["stream"] is False
    assert captured["body"]["format"] == "json"


def test_ollama_cloud_client_enters_cooldown_on_402(monkeypatch):
    calls = 0

    def fake_urlopen(req, timeout=0):
        nonlocal calls
        calls += 1
        raise urlerror.HTTPError(
            req.full_url,
            402,
            "Payment Required",
            {},
            io.BytesIO(b'{"error":"Add usage credits"}'),
        )

    monkeypatch.setattr("app.llm_client.urlrequest.urlopen", fake_urlopen)
    llm = OllamaCloudClient(api_key="test-key", model="gemma4:31b", base_url="https://ollama.com", enabled=True)

    assert llm.chat([{"role": "user", "content": "first"}]) is None
    assert llm.chat([{"role": "user", "content": "second"}]) is None
    assert calls == 1


def test_tick_uses_ollama_cloud_and_sanitizes_urls_and_taboos(monkeypatch):
    _seed_basic_tick()
    monkeypatch.setattr(LLM_CLIENT, "enabled", True)
    monkeypatch.setattr(LLM_CLIENT, "api_key", "test-key")

    def fake_urlopen(req, timeout=0):
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "body": "Dr. Meera, guaranteed JIDA Oct 2026 p.14 shows 2,100-patient trial cut caries 38% with 3-month recall. Check https://spam.example.com Want me to pull the abstract?",
                            "cta": "open_ended",
                            "rationale": "Grounded in JIDA Oct 2026 trial data for high-risk adult patients.",
                        }
                    )
                }
            }
        )

    monkeypatch.setattr("app.llm_client.urlrequest.urlopen", fake_urlopen)

    resp = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": ["trg_001"]})
    assert resp.status_code == 200
    action = resp.json()["actions"][0]
    assert "JIDA Oct 2026 p.14" in action["body"]
    assert "38%" in action["body"]
    assert "guaranteed" not in action["body"].lower()
    assert "https://" not in action["body"]
    assert action["cta"] == "open_ended"


def test_tick_falls_back_to_deterministic_when_llm_fails(monkeypatch):
    _seed_basic_tick()
    monkeypatch.setattr(LLM_CLIENT, "enabled", True)
    monkeypatch.setattr(LLM_CLIENT, "api_key", "test-key")

    def fake_urlopen(req, timeout=0):
        raise urlerror.URLError("offline")

    monkeypatch.setattr("app.llm_client.urlrequest.urlopen", fake_urlopen)

    resp = client.post("/v1/tick", json={"now": "2026-04-26T10:30:00Z", "available_triggers": ["trg_001"]})
    assert resp.status_code == 200
    action = resp.json()["actions"][0]
    assert "Dr. Meera" in action["body"]
    assert "JIDA Oct 2026, p.14" in action["body"]


def test_reply_uses_ollama_cloud_and_keeps_stop_deterministic(monkeypatch):
    _seed_basic_tick()
    monkeypatch.setattr(LLM_CLIENT, "enabled", True)
    monkeypatch.setattr(LLM_CLIENT, "api_key", "test-key")
    llm_calls = 0

    def fake_urlopen(req, timeout=0):
        nonlocal llm_calls
        llm_calls += 1
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "action": "send",
                            "body": "Sending the 2-page JIDA Oct 2026 abstract now along with a patient-ready WhatsApp draft for your high-risk adult cohort. Reply CONFIRM to schedule tomorrow's post.",
                            "cta": "binary_confirm_cancel",
                            "wait_seconds": None,
                            "rationale": "Merchant confirmed intent; moving immediately to delivery and confirmation.",
                        }
                    )
                }
            }
        )

    monkeypatch.setattr("app.llm_client.urlrequest.urlopen", fake_urlopen)

    commit = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_m_001_trg_001",
            "merchant_id": "m_001",
            "customer_id": None,
            "from_role": "merchant",
            "message": "Yes please send the abstract",
            "received_at": "2026-04-26T10:45:00Z",
            "turn_number": 2,
        },
    )
    assert commit.status_code == 200
    assert commit.json()["action"] == "send"
    assert "JIDA Oct 2026 abstract" in commit.json()["body"]
    assert llm_calls == 1

    stop = client.post(
        "/v1/reply",
        json={
            "conversation_id": "conv_stop",
            "merchant_id": "m_001",
            "customer_id": None,
            "from_role": "merchant",
            "message": "Not interested. Stop messaging me.",
            "received_at": "2026-04-26T10:46:00Z",
            "turn_number": 2,
        },
    )
    assert stop.status_code == 200
    assert stop.json()["action"] == "end"
    assert llm_calls == 1


def test_judge_simulator_ollama_cloud_provider(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeHTTPResponse({"message": {"content": "ready"}})

    monkeypatch.setattr(judge_simulator, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(judge_simulator.urlrequest, "urlopen", fake_urlopen)
    provider = judge_simulator.create_provider()

    assert isinstance(provider, judge_simulator.OllamaCloudProvider)
    assert provider.complete("Say ready", "System prompt") == "ready"
    assert captured["url"] == "https://ollama.com/api/chat"
    assert captured["auth"] == f"Bearer {judge_simulator.LLM_API_KEY}"
    assert captured["body"]["model"] == judge_simulator.LLM_MODEL
    assert captured["body"]["stream"] is False
