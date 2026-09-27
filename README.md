# magicpin Vera Deterministic Bot

FastAPI implementation for the magicpin Vera AI Challenge. The production bot is deterministic: it does not call an LLM at runtime, does not require external network access, and keeps state in memory for the challenge session.

## Architecture

```text
context
  -> state store
  -> signal/strategy engine
  -> quality gates
  -> category adapter
  -> deterministic composer
  -> suppression
  -> action

reply
  -> intent/state classification
  -> conversation state
  -> send/wait/end
```

Key modules:

- `app/main.py`: FastAPI routes and endpoint wiring.
- `app/models.py`: Pydantic request/response contracts.
- `app/store.py`: in-memory versioned context store, conversation turns, suppression keys.
- `app/signal_engine.py`: trigger filtering, expiry checks, deterministic ordering, context lookup.
- `app/strategies.py`: trigger-to-strategy mapping, grounded fact selection, quality gates, priority scoring.
- `app/category_style.py`: salutation, category taboo cleanup, active offer helpers.
- `app/formatters.py`: deterministic formatting for dates, times, identifiers, percentages, lists, booleans, and currency.
- `app/composer.py`: deterministic message templates and reply state handling.

## Endpoint Summary

`GET /v1/healthz`

Returns lightweight process health:

- `status`
- `uptime_seconds`
- `contexts_loaded`

`GET /v1/metadata`

Returns team/model/approach metadata. `TEAM_NAME` can be supplied through an environment variable. `CONTACT_EMAIL` must be supplied as an environment variable at deployment; the app does not invent contact information.

`POST /v1/context`

Stores a versioned context object for one of:

- `category`
- `merchant`
- `customer`
- `trigger`

Version behavior:

- first version is accepted
- higher version replaces older context
- same or lower version is rejected as `stale_version` and leaves stored state unchanged
- invalid scope is rejected with HTTP 400
- malformed request bodies are rejected by Pydantic validation

`POST /v1/tick`

Accepts `now` and `available_triggers`, then returns up to 20 deterministic actions. The engine:

- skips unknown trigger IDs
- skips triggers with missing merchant/category/customer context
- trusts `available_triggers` as the judge-provided active set
- skips already-used suppression keys
- deduplicates repeated trigger IDs
- sorts deterministically by priority, expiry, and trigger ID

`POST /v1/reply`

Handles replies using deterministic text classification:

- repeated WhatsApp auto-replies: wait, wait, then end on the third repeat per conversation
- stop/hostile/unsubscribe variants: end
- commitment/intent: send the next action-mode response
- tax/GST/off-topic requests: safely redirect to Vera-supported work
- empty or unknown-context replies: return valid JSON without crashing

## Decision Flow

The bot maps known trigger kinds to deterministic strategies, extracts only grounded facts from the trigger, merchant, customer, and category contexts, applies quality/suppression gates, then renders a concise category-aware message with one CTA.

No LLM is used in the production bot because the challenge rewards grounded, repeatable behavior under a strict API contract. Deterministic templates make hidden-test behavior easier to validate and avoid fabricated prices, claims, dates, offers, or customer facts.

## Suppression

Suppression keys are stored after an action is emitted. Future ticks with the same suppression key are skipped. Additional quality gates suppress weak or premature cases such as far-away festivals, unanchored curious asks, and dormant Vera follow-ups without useful supporting facts.

## Category Adaptation

Category style is deterministic:

- dentists: clinical and concise, with `Dr.` salutation when supported
- salons: warm and practical
- restaurants: operator-to-operator and action-oriented
- gyms: coaching tone, focused on member action without shame
- pharmacies: precise, trustworthy, operational

Configured taboo phrases are removed from final message bodies.

## Local Run

```powershell
cd <project-root>
pip install -r requirements.txt
$env:CONTACT_EMAIL="<contact-email>"
python -m uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Health check:

```powershell
Invoke-RestMethod http://localhost:8080/v1/healthz
```

Run tests:

```powershell
pip install -r requirements-dev.txt
pytest -q
```

## Docker

Build:

```powershell
docker build -t magicpin-vera-bot .
```

Run:

```powershell
$env:CONTACT_EMAIL="<contact-email>"
docker run --rm -p 8080:8080 -e CONTACT_EMAIL magicpin-vera-bot
```

Health check:

```powershell
Invoke-RestMethod http://localhost:8080/v1/healthz
```

## Assumptions And Limitations

- State is in memory and resets when the process restarts.
- The bot does not persist conversations, contexts, or suppression keys outside the running process.
- Unknown trigger kinds are suppressed safely.
- Missing required context is skipped rather than fabricated.
- `available_triggers` is treated as the judge-provided active set; `expires_at` is parsed safely for ordering but is not used to suppress by itself.
- `CONTACT_EMAIL` is intentionally supplied by the deployment environment; no personal contact information is invented.
