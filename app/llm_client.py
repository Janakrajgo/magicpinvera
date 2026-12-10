from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest


OLLAMA_CLOUD_BASE_URL = os.getenv("OLLAMA_CLOUD_URL", "https://ollama.com").rstrip("/")
OLLAMA_CLOUD_API_KEY = os.getenv("OLLAMA_API_KEY", "")
OLLAMA_CLOUD_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:31b")
OLLAMA_ENABLED = os.getenv("USE_LLM", "true").lower() not in {"0", "false", "no"}
OLLAMA_TIMEOUT_SECONDS = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "8.0"))
COOLDOWN_SECONDS = 60.0


@dataclass
class OllamaCloudClient:
    api_key: str = OLLAMA_CLOUD_API_KEY
    model: str = OLLAMA_CLOUD_MODEL
    base_url: str = OLLAMA_CLOUD_BASE_URL
    timeout_seconds: float = OLLAMA_TIMEOUT_SECONDS
    enabled: bool = OLLAMA_ENABLED
    _cooldown_until: float = 0.0
    _last_error: str | None = None

    def is_available(self) -> bool:
        return bool(self.enabled and self.api_key and time.monotonic() >= self._cooldown_until)

    def reset_state(self) -> None:
        self._cooldown_until = 0.0
        self._last_error = None

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        json_mode: bool = True,
        timeout_seconds: float | None = None,
    ) -> str | None:
        if not self.is_available():
            return None

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature},
        }
        if json_mode:
            payload["format"] = "json"

        req = urlrequest.Request(
            f"{self.base_url.rstrip('/')}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        timeout = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        try:
            with urlrequest.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            data = json.loads(raw)
        except urlerror.HTTPError as exc:
            self._last_error = f"HTTP {exc.code}"
            if exc.code in {401, 402, 403}:
                # Avoid repeatedly stalling a multi-action tick on account/auth errors.
                self._cooldown_until = time.monotonic() + COOLDOWN_SECONDS
            return None
        except (urlerror.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            self._last_error = str(exc)
            self._cooldown_until = time.monotonic() + 10.0
            return None

        message = data.get("message")
        if isinstance(message, dict) and message.get("content"):
            self._last_error = None
            return str(message["content"])
        if data.get("response"):
            self._last_error = None
            return str(data["response"])
        return None


LLM_CLIENT = OllamaCloudClient()
