import asyncio
import inspect
import json

import httpx
import pytest
import respx

import concierge
from concierge import AsyncConcierge, Concierge

MCP = "https://api.test/api/v1/guilds/g1/mcp"
TOOLS = json.load(open(__import__("pathlib").Path(__file__).parent.parent / "spec" / "tools.json"))


def fake_server(results, expire_first_call=False):
    """Return a respx side_effect emulating the MCP endpoint; records received messages."""
    state = {"sessions": 0, "seen": [], "expired": not expire_first_call}

    def handler(request):
        msg = json.loads(request.content)
        state["seen"].append((msg, request.headers.get("mcp-session-id")))
        if msg["method"] == "initialize":
            state["sessions"] += 1
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": msg["id"], "result": {}},
                                  headers={"mcp-session-id": f"s{state['sessions']}"})
        if "id" not in msg:
            return httpx.Response(202)
        if not state["expired"]:
            state["expired"] = True
            return httpx.Response(404, json={"error": "Session not found"})
        result = results(msg)
        sse = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': result})}\n\n"
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    return handler, state


def text(obj):
    return {"content": [{"type": "text", "text": json.dumps(obj) if not isinstance(obj, str) else obj}]}


@pytest.fixture
def client():
    return Concierge(mcp_key="mcp_k", guild_id="g1", base_url="https://api.test")


@respx.mock
def test_generated_method_maps_snake_args_and_parses_json(client):
    handler, state = fake_server(lambda m: text({"ok": True, "args": m["params"]}))
    respx.post(MCP).mock(side_effect=handler)
    out = client.tools.add_tag(ticket_id="t1", tag="vip")
    assert out == {"ok": True, "args": {"name": "add_tag", "arguments": {"ticketId": "t1", "tag": "vip"}}}
    methods = [m for m, _ in state["seen"]]
    assert [m["method"] for m in methods] == ["initialize", "notifications/initialized", "tools/call"]
    assert state["seen"][2][1] == "s1"
    client.tools.call("get_stats", {"from": "2026-01-01"})
    assert state["sessions"] == 1  # session reused


@respx.mock
def test_session_expiry_reinitializes_once(client):
    handler, state = fake_server(lambda m: text("plain text"), expire_first_call=True)
    respx.post(MCP).mock(side_effect=handler)
    assert client.tools.call("list_tags") == "plain text"
    assert state["sessions"] == 2


@respx.mock
def test_tool_error_and_list(client):
    def results(m):
        if m["method"] == "tools/list":
            return {"tools": [{"name": "a"}]} if "cursor" in m["params"] else {"tools": [{"name": "z"}], "nextCursor": "c"}
        return {"content": [{"type": "text", "text": "bad ticket"}], "isError": True}
    handler, _ = fake_server(results)
    respx.post(MCP).mock(side_effect=handler)
    assert [t["name"] for t in client.tools.list()] == ["z", "a"]
    with pytest.raises(concierge.ToolError, match="bad ticket"):
        client.tools.close_ticket(ticket_id="t1")


@respx.mock
def test_auth_error_on_initialize(client):
    respx.post(MCP).mock(return_value=httpx.Response(401, json={"error": "bad key"}))
    with pytest.raises(concierge.AuthenticationError):
        client.tools.list_tags()


def test_every_tool_has_a_method_with_matching_params():
    from concierge._generated_tools import TOOL_NAMES, ToolMethods
    assert len(TOOL_NAMES) == len(TOOLS) == 208
    for t in TOOLS:
        sig = inspect.signature(getattr(ToolMethods, t["name"]))
        assert len(sig.parameters) - 1 == len(t["inputSchema"].get("properties", {})), t["name"]


@respx.mock
def test_from_keyword_renamed():
    c = Concierge(mcp_key="k", guild_id="g1", base_url="https://api.test")
    handler, state = fake_server(lambda m: text({}))
    respx.post(MCP).mock(side_effect=handler)
    c.tools.get_stats(from_="2026-01-01")
    assert state["seen"][-1][0]["params"]["arguments"] == {"from": "2026-01-01"}


@respx.mock
def test_async_tools():
    handler, _ = fake_server(lambda m: text({"n": m["params"]["arguments"]["ticketId"]}))
    respx.post(MCP).mock(side_effect=handler)

    async def run():
        async with AsyncConcierge(mcp_key="k", guild_id="g1", base_url="https://api.test") as c:
            return await asyncio.gather(c.tools.get_ticket(ticket_id="1"), c.tools.get_ticket(ticket_id="2"))

    assert asyncio.run(run()) == [{"n": "1"}, {"n": "2"}]
