# Concierge Python SDK

Official Python client for [Concierge](https://conciergetickets.net), Discord-native customer support.
It covers the REST API, all 208 tools (the full-control MCP API) and webhook verification.

## Install

```bash
pip install conciergetickets
```

Python 3.9+. The only dependency is `httpx`.


## Account token (full account access)

An account token (`cpat_...`) acts as you on every dashboard route across all servers you manage. It is only used by `client.account`; never for the `/ext` REST API.

```python
client = Concierge(account_token="cpat_...", guild_id="123")  # or CONCIERGE_ACCOUNT_TOKEN
client.account.me()
client.account.guilds()
new = client.account.tokens.create("ci")         # new["token"] is shown once
client.account.tokens.revoke(new["id"])
client.account.request("GET", "/guilds/123/panels")   # any /api/v1 dashboard route
client.account.guild().request("PATCH", "/panels/p1", {"name": "Support"})
```

## Authentication

There are two kinds of key:

| Key | Used by | Where to create it | Env var |
|---|---|---|---|
| API key (`conc_...`) | REST resources (`client.tickets`, ...) | Dashboard → Settings → API Keys | `CONCIERGE_API_KEY` |
| MCP key | `client.tools` | Dashboard → panel → MCP / AI agents | `CONCIERGE_MCP_KEY` |

Both are scoped to one Discord server, so you also pass its ID (`guild_id=` or `CONCIERGE_GUILD_ID`).

```python
from concierge import Concierge

client = Concierge("conc_...", mcp_key="...", guild_id="123456789012345678")
# or, with the env vars set:
client = Concierge()
```

## REST quickstart

```python
page = client.tickets.list(status="OPEN", limit=20, offset=0)   # {"tickets": [...], "total": n}
for t in client.tickets.iter(status="OPEN"):                    # every page; `async for` on AsyncConcierge
    print(t["number"])
results = client.tickets.search("refund")
ticket = client.tickets.get(ticket_id)
client.tickets.update(ticket_id, {"priority": "URGENT", "tags": ["billing"]})

client.agents.list(); client.agents.get(agent_id)
client.customers.list(vip=True); client.customers.get(discord_user_id)
client.tags.list()

article = client.kb.create({"title": "Refunds", "content": "..."})
client.kb.update(article["id"], {"status": "published"})
client.kb.delete(article["id"])

client.transcripts.list(limit=10); client.transcripts.get(ticket_id)
client.analytics.summary(days=30); client.analytics.peak_hours(); client.analytics.export(format="csv")
client.csat.summary()  # {"average", "count", "distribution"}
client.csat.responses(min_rating=4)
```

Responses are plain dicts. `concierge.models` has `TypedDict`s (`Ticket`, `Agent`, `KBArticle`, ...) for type checkers.

## Tools

Every tool has a method with snake_case keyword arguments. They are generated from the tool catalog:

```python
client.tools.reply_to_ticket(ticket_id=tid, content="On it!")
client.tools.set_priority(ticket_id=tid, priority="HIGH")
client.tools.get_stats(from_="2026-01-01")   # `from` is a Python keyword, so it is `from_`

# Any tool by name, arguments exactly as the API takes them:
client.tools.call("close_ticket", {"ticketId": tid, "reason": "solved"})
catalog = client.tools.list()                 # [{name, description, inputSchema}, ...]
```

Results are JSON-decoded when the tool returns JSON text. A tool that reports a failure raises `ToolError`.
Arguments left as `None` are not sent. To send an explicit `null`, use `tools.call()`.
The client handles the MCP session (initialize, session ID, re-initializing once if the session expires).

Regenerate after the catalog changes: copy the new catalog to `spec/tools.json`, then run `python scripts/generate_tools.py`.

## Async

```python
from concierge import AsyncConcierge

async with AsyncConcierge() as client:
    tickets = (await client.tickets.list(status="OPEN"))["tickets"]
    await client.tools.claim_ticket(ticket_id=tickets[0]["id"])
```

## Webhooks

Concierge signs each delivery with `X-Concierge-Signature`, the hex HMAC-SHA256 of the raw body under your webhook secret.
Always verify the **raw** request body, never re-serialised JSON:

```python
from concierge import webhooks, WebhookVerificationError

try:
    event = webhooks.construct_event(raw_body, headers["X-Concierge-Signature"], secret)
except WebhookVerificationError:
    ...  # respond 400

webhooks.verify(raw_body, signature, secret)  # -> bool
```

The signature does not include a timestamp, so both helpers reject events whose body `timestamp` is more than
`tolerance` seconds (default 300) from now. Pass `tolerance=None` to turn that check off.
Events: `ticket_created`, `ticket_closed`, `ticket_assigned`, `ticket_escalated`, `ticket_message`, `csat_received`,
`agent_status_changed`, `test`.

There are receivers for [FastAPI](examples/fastapi_webhook.py), [Flask](examples/flask_webhook.py) and [Django](examples/django_webhook.py).

## Errors

| Exception | When |
|---|---|
| `AuthenticationError` | 401: missing or invalid key |
| `PermissionError` | 403: key belongs to another server |
| `NotFoundError` | 404 |
| `RateLimitError` | 429 after retries (`.retry_after`) |
| `ToolError` | tool returned `isError`, or a JSON-RPC error |
| `APIError` | any other error (base of all the above; `.status`, `.code`, `.body`) |
| `ConciergeError` | base of everything, including missing configuration |

`concierge.PermissionError` deliberately shadows the builtin inside the `concierge` namespace. Import it as `concierge.PermissionError`.

## Retries and configuration

```python
Concierge(
    api_key=None, mcp_key=None, guild_id=None,
    base_url="https://api.conciergetickets.net",  # or CONCIERGE_BASE_URL
    timeout=30.0,        # seconds
    max_retries=2,
    http_client=None,    # your own httpx.Client (proxies, transports)
)
```

429 responses are always retried. 5xx responses and network errors are retried only for idempotent requests
(GET/PATCH/DELETE, `tools.list`), so a create is never applied twice. The delay is exponential (0.5s, 1s, 2s...,
capped at 8s) unless the server sends `Retry-After`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

## License

MIT
