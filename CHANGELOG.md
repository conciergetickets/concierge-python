# Changelog

## 0.1.0 (2026-12-08)

- Initial release: sync `Concierge` and `AsyncConcierge` clients.
- REST resources: tickets, agents, customers, tags, kb, transcripts, analytics, csat.
- `client.tools`: 208 generated tool methods plus `call()` / `list()` over MCP Streamable HTTP.
- `concierge.webhooks.verify()` / `construct_event()` with replay tolerance.
- Retries (429 + 5xx with backoff, honours `Retry-After`), typed errors, env var configuration.
