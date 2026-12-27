# Architecture

```mermaid
flowchart TD
  Browser -->|NDJSON chat| Policy[Dialogue policy]
  Policy -->|optional meal text| Router[OpenRouter free]
  Router -->|validated search or clarification| Policy
  Policy -->|in-process call_tool| Tools[FastMCP registry]
  Assistant -->|Bearer /mcp| HTTP[Streamable HTTP]
  HTTP --> Tools
  Browser -->|REST cart| Tools
  Tools --> Commerce[Commerce rules]
  Commerce --> Catalogue[Read-only JSON indexes]
  Commerce --> SQLite[(SQLite)]
  Browser -->|signup and profile| API[FastAPI]
  API --> SQLite
  SQLite --> Simulator[Elapsed-time simulator]
  Simulator -->|SSE| Browser
```

## State and trust

- main.py authenticates before dispatch. The bearer token maps to an internal user ID. Tool arguments never identify the owner. FastMCP generates input and output schemas from annotations and Pydantic. Browser requests invoke the registered tools in process. Remote clients use the official stateless HTTP transport.
- users(id, email UNIQUE, pw, state) stores a random ID, optional login, salted scrypt hash and one JSON aggregate per user. sessions(hash PRIMARY KEY, uid, expires) stores SHA-256 hashes of random bearer tokens. Test users have no password. The browser uses sessionStorage. Sign-out discards the local session but does not revoke a stolen token.
- The aggregate holds profile, dish-to-quantity cart, preview, pending chat approval and order snapshots keyed by order ID. A short BEGIN IMMEDIATE transaction serializes each state operation. Checkout validation, order creation and cart clearing commit together. A multi-tool conversation is not one transaction. Concurrent tabs can invalidate each other's previews.
- Restaurant and dish IDs retain the supplied keys. Descriptions are discarded on load. Only typed catalogue fields pass through the registry. The browser renders user and tool text via textContent.

## Decisions

Genie parses intent, quantity, price, dietary and ETA filters. A missing target or vague request triggers a question. Eligible matches rank by dish rating, speed and price. The agent previews edits. Only a separate exact affirmative with pending state enters place_order. Its streaming output consists of tool events and progressively emitted response text.

Commerce validates all cart lines and totals before persisting edits and before checkout. Vegetarian excludes eggs, Jain requires vegetarian plus jain_friendly, eggetarian excludes nonveg. No profile restriction can be disabled by an MCP argument. The simulator uses is_open from the dataset. ETA is max prep time plus ceiling of Haversine kilometres at 20 km/h, using explicit coordinates or city centre. Street text is not geocoded.

A random five-minute preview belongs to one user's cart snapshot. Re-preview, successful cart edits, profile changes and checkout invalidate it. Above ₹2,000 the first approval rotates the ID without extending expiry. This state machine blocks direct, stale and replayed placement even when an external client bypasses chat. An external client must itself obtain human assent. A bearer token and preview ID cannot prove that a person said yes.

Elapsed time advances PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED at 20-second intervals. Cancellation closes at preparation. Tracking and SSE compute status on demand without a background worker.

## Trade-offs

One process and SQLite simplify deployment. Whole-user JSON and serialized writes limit concurrency and reporting. Production changes would include normalized PostgreSQL tables, rate limits on public signup and evaluation, session revocation, retention limits, origin controls, persistent approval audit and stronger natural-language interpretation behind the same policy boundary. No payment, real dispatch or external model is involved.

## Optional model boundary

The model provides a single structured function call. planner.py rejects unknown tools and extra keys. Genie merges search parameters with locally parsed constraints, then invokes FastMCP. A model reply cannot supply a confirmation, mutate state directly, or control the response text. Unsupported responses and provider errors fall back to local parsing. The interpreter can still misunderstand free-form constraints. Profile checks remain authoritative.
