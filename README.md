# Twiggy Genie

One Python service for a simulated food delivery app, a Streamable HTTP MCP server and a streaming web chat. Includes the supplied v1 catalogue (120 restaurants, 3,000 dishes, six cities). Local mode requires no key. OpenRouter is optional. No actual purchases.

## Optional OpenRouter mode

Set OPENROUTER_API_KEY as a server environment secret and deploy. Do not commit a populated .env file. On the homepage enable **Use OpenRouter for meal searches**. Try “Aadhe ghante mein kuch teekha chahiye, 300 rupaye tak”. A trace shows OpenRouter · search_restaurants or OpenRouter · clarify when the model supplies a validated function call. Local fallback indicates a missing key, limit, timeout or invalid response. After a refresh opt in again.

The web agent sends only the current meal search text (including any dietary details typed into it) to the external provider. It never appends the saved profile, addresses, cart, tokens or raw catalogue to the model prompt. It uses openrouter/free, whose model availability and quotas vary. One model call per search, at most 12 per minute per process. All changes and confirmations remain in the local policy. The model only interprets searches and selects clarification categories. The public endpoint accepts use_ai=true, so use a dedicated restricted key. No paid model fallback is configured.

The existing evaluation script runs with use_ai=false. The reported results refer to the original local baseline. Provider calls in test_planner.py are mocked. No live model benchmark is claimed.

## Quick start

Use Python 3.12. From this directory run

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. Docker alternative is `docker build -t twiggy . && docker run --rm -p 8000:8000 twiggy`. See .env.example for optional environment settings. Export variables in your shell or set them on the host.

**Test login** — Opening the homepage creates an isolated test session with Bengaluru, veg and ₹500. To test credentials, select Sign in → Sign up with a unique address such as tester42@example.com and a new password of at least eight characters. Sign out and sign back in with those credentials. There is no shared password. Use Edit to set diet, allergens, address, city, optional coordinates and budget. Saving clears the cart. Use simulated addresses only.

**Demo** — Try “paneer under 240”, “make it two”, “yes”, “track order”, “cancel order” within 40 seconds. In a fresh cart try “something spicy under ₹300 in 30 minutes, no peanuts”. Try “swap the paneer for something less spicy” with a single paneer item. “My usual” recalls the last non-cancelled order and rechecks eligibility.

## Deployment

Create a Docker Web Service on Render from the repository root, branch main. Keep Docker defaults, one instance and health check /health. No build command or API key needed. For durable accounts attach a persistent disk at /var/data and set DB_PATH=/var/data/twiggy.db. Use an always-on instance through judging. Free ephemeral hosting can cold-start and lose accounts, sessions, carts and orders on sleep or restart. The catalogue is bundled. Verify the public root in incognito, then run smoke.py against the public origin. Restrict access to the test-token route or remove it before any real commercial use.

## Connect an MCP client

Use the deployed HTTPS origin in place of localhost. This creates a fresh user, even for identical profiles.

```sh
BASE=http://127.0.0.1:8000
curl -fsS "$BASE/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

In MCP Inspector select Streamable HTTP, URL `$BASE/mcp` (substitute the origin), and header `Authorization: Bearer <token>`. Use the returned token without quotes. Tokens expire in seven days. Run `python smoke.py "$BASE"` for a verified official Python SDK client that obtains its own token and exercises all eight tools. Inspector and external assistants have not been manually tested.

| Tool | Example input |
|---|---|
| search_restaurants | {"cuisine":"South Indian","veg":true,"min_rating":4,"max_price":350,"max_eta":45} |
| get_menu | {"restaurant_id":"R001"} |
| add_to_cart | {"dish_id":"D0001","quantity":1} |
| view_cart | {} |
| preview_order | {} |
| place_order | {"confirmation_id":"USE_PREVIEW_ID_AFTER_YES"} |
| track_order | {"order_id":"USE_ORDER_ID"} |
| cancel_order | {"order_id":"USE_ORDER_ID"} |

Read structuredContent.ok and error. Menu and search filter by authenticated profile. Search also supports query, city, min_spice, max_spice, diet and allergens. Additional filters only narrow eligibility. add_to_cart actions include add, set, remove, clear and swap (replace_id identifies the old item). Prices are INR without added fees. One restaurant per cart. Budget is a hard cap when specified. Above ₹2,000 the first place_order returns ok=false and a fresh confirmation_id. Ask again before using it. Never retry automatically.

REST clients can POST the same JSON arguments to /api/tools/{name} with the bearer header. Additional routes include POST /api/signup and /api/login with email and password, GET and PUT /api/profile, POST /api/chat with {"text":"paneer"}, and GET /api/events for latest-order SSE. GET /health shows catalogue counts.

## Tests and results

Run the service first. In a second activated terminal run

```sh
python -m unittest -v
python smoke.py
python evaluate.py
```

Both HTTP scripts accept an optional origin argument. evaluate.py creates 40 isolated users and overwrites results.json. Local rules-only baseline on the supplied 40 intents yielded **35/40 (87.5%)**, **0 detected constraint violations**, **3.125 mean agent calls**, **236.75 ms mean wall time** and **$0 model cost**. Hosting is excluded. Timing includes streamed replies, verification reads and scripted approvals where applicable. Calls exclude token creation and evaluator reads.

The evaluator uses the public chat route, checks cart IDs against the seed, and sends yes for matched preview tasks. It checks diet, declared allergens, budget and premature placement calls. Clarifications and safe refusals are scored separately. This is a limited rule-based rubric, with repeated intent templates. It cannot certify arbitrary language or hidden tests. The SDK smoke test covers the remote transport separately.

Misses were #5 (Pune paneer biryani unavailable, ₹400 budget for ten), #15 and #29 (no local chicken biryani), #20 and #34 (no eligible dessert at ₹150). The agent declined these and received no task credit. After observing #5, I added a per-portion budget explanation and a high-value reminder for unavailable bulk requests. That still fails the requested high-value flow, which is tested independently with six D0001 portions at ₹2,058. For #6 the supplied restaurant name does not match R007. The agent declines the mismatch. The SDK test separately checks that descriptions never appear in search.

## Feature status and AI usage

Implemented authentication, profile, filtered commerce, simulated lifecycle, eight typed tools, code-level checkout checks, streaming chat and trace, live cart, latest-order SSE and reorder. Browser speech input and read-aloud depend on browser permissions and support. Voice may use the browser provider’s service. Limited Hinglish keywords include teekha, khana, haan and nahi. No group links or weather features.

Local mode uses deterministic rules and catalogue matching. It can miss paraphrases, compound requests, negations and ambiguous references. Set persistent restrictions in the profile. Chat constraints apply to individual searches and may need repeating after edits. Allergen coverage is limited to the seven labels in the supplied data. No cross-contact guarantee. See ARCHITECTURE.md for further limitations.

**AI usage log** — OpenAI ChatGPT/Codex generated the initial application, dialogue rules, UI, tests, evaluation harness and documentation from the competition brief and official dataset, ran local checks and revised the implementation after failures. The optional OpenRouter planner and tests were also generated with AI assistance. The submitted implementation requires human review and deployment.
