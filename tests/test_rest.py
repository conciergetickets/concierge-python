import asyncio
import json

import httpx
import pytest
import respx

import concierge
from concierge import AsyncConcierge, Concierge

BASE = "https://api.test"
EXT = f"{BASE}/api/v1/ext/g1"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("concierge._client.time.sleep", lambda s: None)
    return Concierge("conc_x", guild_id="g1", base_url=BASE)


@respx.mock
def test_list_tickets_sends_auth_query_and_user_agent(client):
    page = {"tickets": [{"id": "t1", "number": 1}], "total": 1}
    route = respx.get(f"{EXT}/tickets").mock(return_value=httpx.Response(200, json=page))
    assert client.tickets.list(status="OPEN", user_id="u1", limit=5, offset=10) == page
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer conc_x"
    assert req.headers["user-agent"] == f"concierge-python/{concierge.__version__}"
    assert dict(req.url.params) == {"status": "OPEN", "userId": "u1", "limit": "5", "offset": "10"}


@respx.mock
def test_update_ticket_and_kb_crud(client):
    patch = respx.patch(f"{EXT}/tickets/t1").mock(return_value=httpx.Response(200, json={"id": "t1", "priority": "HIGH"}))
    assert client.tickets.update("t1", {"priority": "HIGH"})["priority"] == "HIGH"
    assert json.loads(patch.calls.last.request.content) == {"priority": "HIGH"}
    respx.post(f"{EXT}/kb").mock(return_value=httpx.Response(201, json={"id": "a1"}))
    respx.delete(f"{EXT}/kb/a1").mock(return_value=httpx.Response(204))
    assert client.kb.create({"title": "T", "content": "C"}) == {"id": "a1"}
    assert client.kb.delete("a1") is None


@respx.mock
def test_other_resources(client):
    respx.get(f"{EXT}/customers", params={"vip": "true"}).mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{EXT}/csat/responses", params={"minRating": "4"}).mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{EXT}/analytics/export").mock(
        return_value=httpx.Response(200, text="a,b\n1,2", headers={"content-type": "text/csv"}))
    assert client.customers.list(vip=True) == []
    assert client.csat.responses(min_rating=4) == []
    assert client.analytics.export(format="csv") == "a,b\n1,2"


@pytest.mark.parametrize("status,cls", [(401, concierge.AuthenticationError), (403, concierge.PermissionError),
                                        (404, concierge.NotFoundError), (400, concierge.APIError)])
@respx.mock
def test_typed_errors(client, status, cls):
    respx.get(f"{EXT}/agents/a").mock(return_value=httpx.Response(status, json={"error": "nope", "code": "X"}))
    with pytest.raises(cls) as e:
        client.agents.get("a")
    assert (e.value.status, e.value.code, e.value.message) == (status, "X", "nope")


@respx.mock
def test_retries_429_honouring_retry_after_then_succeeds(monkeypatch):
    sleeps = []
    monkeypatch.setattr("concierge._client.time.sleep", sleeps.append)
    c = Concierge("k", guild_id="g1", base_url=BASE, max_retries=2)
    respx.get(f"{EXT}/tags").mock(side_effect=[
        httpx.Response(429, headers={"retry-after": "3"}), httpx.Response(503), httpx.Response(200, json=[])])
    assert c.tags.list() == []
    assert sleeps == [3.0, 1.0]


@respx.mock
def test_rate_limit_error_after_retries_exhausted(client):
    respx.get(f"{EXT}/tags").mock(return_value=httpx.Response(429, json={"error": "slow"}, headers={"retry-after": "1"}))
    with pytest.raises(concierge.RateLimitError) as e:
        client.tags.list()
    assert e.value.retry_after == 1.0


@respx.mock
def test_post_not_retried_on_5xx(client):
    route = respx.post(f"{EXT}/kb").mock(return_value=httpx.Response(500, json={"error": "boom"}))
    with pytest.raises(concierge.APIError):
        client.kb.create({"title": "T", "content": "C"})
    assert route.call_count == 1


def test_env_fallbacks(monkeypatch):
    monkeypatch.setenv("CONCIERGE_API_KEY", "envkey")
    monkeypatch.setenv("CONCIERGE_GUILD_ID", "g9")
    monkeypatch.setenv("CONCIERGE_BASE_URL", "https://x.test/")
    c = Concierge()
    assert (c.api_key, c.guild_id, c.base_url) == ("envkey", "g9", "https://x.test")


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("CONCIERGE_API_KEY", raising=False)
    with pytest.raises(concierge.ConciergeError):
        Concierge(guild_id="g").tags.list()


@respx.mock
def test_async_client():
    respx.get(f"{EXT}/tickets/search").mock(return_value=httpx.Response(200, json=[{"id": "t"}]))

    async def run():
        async with AsyncConcierge("k", guild_id="g1", base_url=BASE) as c:
            return await c.tickets.search("refund")

    assert asyncio.run(run()) == [{"id": "t"}]


def _pages(request):
    offset = int(request.url.params["offset"])
    data = [{"id": str(i)} for i in range(5)][offset:offset + int(request.url.params["limit"])]
    return httpx.Response(200, json={"tickets": data, "total": 5})


@respx.mock
def test_iter_pages_by_offset(client):
    route = respx.get(f"{EXT}/tickets").mock(side_effect=_pages)
    assert [t["id"] for t in client.tickets.iter(status="OPEN", page_size=2)] == ["0", "1", "2", "3", "4"]
    assert [c.request.url.params["offset"] for c in route.calls] == ["0", "2", "4"]


@respx.mock
def test_async_iter():
    respx.get(f"{EXT}/tickets").mock(side_effect=_pages)

    async def run():
        async with AsyncConcierge("k", guild_id="g1", base_url=BASE) as c:
            return [t["id"] async for t in c.tickets.iter(page_size=3)]

    assert asyncio.run(run()) == ["0", "1", "2", "3", "4"]


@respx.mock
def test_csat_summary(client):
    body = {"average": 4.5, "count": 2, "distribution": {"4": 1, "5": 1}}
    route = respx.get(f"{EXT}/csat").mock(return_value=httpx.Response(200, json=body))
    assert client.csat.summary() == body
    assert not route.calls.last.request.url.params


@respx.mock
def test_account_token_dashboard_routes(monkeypatch):
    monkeypatch.delenv("CONCIERGE_GUILD_ID", raising=False)
    monkeypatch.setenv("CONCIERGE_ACCOUNT_TOKEN", "cpat_x")
    c = Concierge(base_url=BASE)
    me = respx.get(f"{BASE}/api/v1/auth/me").mock(return_value=httpx.Response(200, json={"id": "u"}))
    create = respx.post(f"{BASE}/api/v1/auth/tokens").mock(return_value=httpx.Response(201, json={"id": "k1", "token": "cpat_new"}))
    respx.delete(f"{BASE}/api/v1/auth/tokens/k1").mock(return_value=httpx.Response(204))
    panels = respx.get(f"{BASE}/api/v1/guilds/9/panels").mock(return_value=httpx.Response(200, json=[]))
    patch = respx.patch(f"{BASE}/api/v1/guilds/9/panels/p1").mock(return_value=httpx.Response(200, json={}))
    assert c.account.me() == {"id": "u"}
    assert me.calls.last.request.headers["authorization"] == "Bearer cpat_x"
    assert c.account.tokens.create("ci")["token"] == "cpat_new"
    assert json.loads(create.calls.last.request.content) == {"name": "ci"}
    assert c.account.tokens.revoke("k1") is None
    assert c.account.request("get", "/guilds/9/panels", params={"a": 1}) == []
    assert dict(panels.calls.last.request.url.params) == {"a": "1"}
    c.account.guild("9").request("PATCH", "/panels/p1", {"x": 1})
    assert json.loads(patch.calls.last.request.content) == {"x": 1}
    with pytest.raises(concierge.ConciergeError, match="guild_id"):
        c.account.guild()


def test_account_token_required(monkeypatch):
    monkeypatch.delenv("CONCIERGE_ACCOUNT_TOKEN", raising=False)
    with pytest.raises(concierge.ConciergeError, match="account_token"):
        Concierge("conc_x", guild_id="g1", base_url=BASE).account.me()


@respx.mock
def test_async_account_me(monkeypatch):
    respx.get(f"{BASE}/api/v1/auth/me").mock(return_value=httpx.Response(200, json={"id": "u"}))
    async def go():
        async with AsyncConcierge(account_token="cpat_x", base_url=BASE) as c:
            return await c.account.me()
    assert asyncio.run(go()) == {"id": "u"}
