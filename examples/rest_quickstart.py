"""List open tickets and bump one to HIGH. Needs CONCIERGE_API_KEY and CONCIERGE_GUILD_ID."""
from concierge import Concierge

with Concierge() as client:
    for t in client.tickets.list(status="OPEN", limit=10)["tickets"]:
        print(t["number"], t["username"], t.get("status"))
    hits = client.tickets.search("refund", limit=1)
    if hits:
        client.tickets.update(hits[0]["id"], {"priority": "HIGH"})
    print(client.analytics.summary(days=7))
