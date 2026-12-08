"""Use the tools API. Needs CONCIERGE_MCP_KEY and CONCIERGE_GUILD_ID."""
import asyncio

from concierge import AsyncConcierge, Concierge

with Concierge() as client:
    print(len(client.tools.list()), "tools available")
    open_tickets = client.tools.list_tickets(status="OPEN", limit=5)
    print(open_tickets)
    # Any tool by name, arguments as the API expects them (camelCase):
    print(client.tools.call("get_stats", {"from": "2026-01-01"}))


async def main() -> None:
    async with AsyncConcierge() as client:
        print(await client.tools.list_tags())

asyncio.run(main())
