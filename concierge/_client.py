import asyncio
import json
import os
import time
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional, Tuple, Union

import httpx

from ._generated_tools import ToolMethods
from ._version import __version__
from .errors import APIError, ConciergeError, ToolError, error_for
from .models import Agent, Customer, CsatSummary, CSATResponse, TicketList, KBArticle, KBArticleCreate, KBArticleUpdate, Ticket, TicketTag, TicketUpdate, Transcript

DEFAULT_BASE_URL = "https://api.conciergetickets.net"
USER_AGENT = f"concierge-python/{__version__}"
MCP_PROTOCOL_VERSION = "2024-11-05"
_IDEMPOTENT = {"GET", "HEAD", "PUT", "PATCH", "DELETE"}


def _clean(params: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in params.items() if v is not None}


def _retry_delay(attempt: int, response: Optional[httpx.Response]) -> float:
    if response is not None:
        try:
            return max(0.0, float(response.headers.get("retry-after", "")))
        except ValueError:
            pass
    return min(8.0, 0.5 * 2 ** attempt)


def _should_retry(method: str, response: Optional[httpx.Response], idempotent: Optional[bool]) -> bool:
    # 429 is always safe to retry; 5xx/network errors only when repeating cannot double-apply a write.
    if response is not None and response.status_code == 429:
        return True
    safe = method in _IDEMPOTENT if idempotent is None else idempotent
    return safe and (response is None or response.status_code >= 500)


def _body(response: httpx.Response) -> Any:
    if "json" in response.headers.get("content-type", ""):
        try:
            return response.json()
        except ValueError:
            pass
    return response.text


def _raise_for(response: httpx.Response) -> None:
    if response.status_code >= 400:
        ra = response.headers.get("retry-after")
        raise error_for(response.status_code, _body(response), float(ra) if ra and ra.replace(".", "", 1).isdigit() else None)


def _rpc_message(response: httpx.Response, rpc_id: int) -> Dict[str, Any]:
    """Return the JSON-RPC response from a JSON or SSE body."""
    if "text/event-stream" in response.headers.get("content-type", ""):
        for line in response.text.splitlines():
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("id") == rpc_id:
                    return msg
        raise APIError("no JSON-RPC response in event stream", status=response.status_code, body=response.text)
    return response.json()


def _rpc_result(msg: Dict[str, Any]) -> Any:
    if "error" in msg:
        err = msg["error"] or {}
        raise ToolError(str(err.get("message", "JSON-RPC error")), code=str(err.get("code")), body=msg)
    return msg.get("result")


def _tool_result(result: Any) -> Any:
    """Unwrap a tools/call result: text content, JSON-decoded when possible."""
    content = (result or {}).get("content") or []
    text = "\n".join(c.get("text", "") for c in content if c.get("type") == "text")
    if result and result.get("isError"):
        raise ToolError(text or "tool returned an error", body=result)
    if not text:
        return result
    try:
        return json.loads(text)
    except ValueError:
        return text


def _session_expired(response: httpx.Response) -> bool:
    return response.status_code in (400, 404) and "session" in response.text.lower()


class _Base:
    def __init__(self, api_key: Optional[str] = None, *, mcp_key: Optional[str] = None,
                 account_token: Optional[str] = None, guild_id: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: float = 30.0, max_retries: int = 2):
        self.api_key = api_key or os.environ.get("CONCIERGE_API_KEY")
        self.mcp_key = mcp_key or os.environ.get("CONCIERGE_MCP_KEY")
        self.account_token = account_token or os.environ.get("CONCIERGE_ACCOUNT_TOKEN")
        self.guild_id = guild_id or os.environ.get("CONCIERGE_GUILD_ID")
        self.base_url = (base_url or os.environ.get("CONCIERGE_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.tickets = Tickets(self)
        self.agents = Agents(self)
        self.customers = Customers(self)
        self.tags = Tags(self)
        self.kb = KnowledgeBase(self)
        self.transcripts = Transcripts(self)
        self.analytics = Analytics(self)
        self.csat = Csat(self)
        self.account = Account(self)

    def _guild(self) -> str:
        if not self.guild_id:
            raise ConciergeError("guild_id is required (pass guild_id= or set CONCIERGE_GUILD_ID)")
        return self.guild_id

    def _rest_args(self, path: str) -> Tuple[str, Dict[str, str]]:
        if not self.api_key:
            raise ConciergeError("api_key is required (pass api_key= or set CONCIERGE_API_KEY)")
        return (f"{self.base_url}/api/v1/ext/{self._guild()}{path}",
                {"Authorization": f"Bearer {self.api_key}", "User-Agent": USER_AGENT, "Accept": "application/json"})

    def _dashboard_args(self, path: str) -> Tuple[str, Dict[str, str]]:
        if not self.account_token:
            raise ConciergeError("account_token is required for account calls (pass account_token= or set CONCIERGE_ACCOUNT_TOKEN)")
        return (f"{self.base_url}/api/v1/{path.lstrip('/')}",
                {"Authorization": f"Bearer {self.account_token}", "User-Agent": USER_AGENT, "Accept": "application/json"})

    def _mcp_args(self, session: Optional[str]) -> Tuple[str, Dict[str, str]]:
        if not self.mcp_key:
            raise ConciergeError("mcp_key is required for tools (pass mcp_key= or set CONCIERGE_MCP_KEY)")
        headers = {"Authorization": f"Bearer {self.mcp_key}", "User-Agent": USER_AGENT,
                   "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if session:
            headers["mcp-session-id"] = session
        return f"{self.base_url}/api/v1/guilds/{self._guild()}/mcp", headers


class Concierge(_Base):
    """Synchronous client. REST resources use api_key; client.tools uses mcp_key."""

    def __init__(self, api_key: Optional[str] = None, *, http_client: Optional[httpx.Client] = None, **kwargs: Any):
        super().__init__(api_key, **kwargs)
        self._http = http_client or httpx.Client(timeout=self.timeout)
        self.tools = Tools(self)

    def _send(self, method: str, url: str, headers: Dict[str, str], idempotent: Optional[bool] = None,
              **kwargs: Any) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            try:
                response: Optional[httpx.Response] = self._http.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries or not _should_retry(method, None, idempotent):
                    raise APIError(f"request failed: {exc}") from exc
                response = None
            if response is not None and (attempt >= self.max_retries or not _should_retry(method, response, idempotent)):
                return response
            time.sleep(_retry_delay(attempt, response))
        raise AssertionError("unreachable")

    def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, json: Any = None,
                       dashboard: bool = False) -> Any:
        url, headers = (self._dashboard_args if dashboard else self._rest_args)(path)
        response = self._send(method, url, headers, params=_clean(params or {}), json=json)
        _raise_for(response)
        return None if response.status_code == 204 else _body(response)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Concierge":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class AsyncConcierge(_Base):
    """Asyncio client; same surface as Concierge, every method is awaitable."""

    def __init__(self, api_key: Optional[str] = None, *, http_client: Optional[httpx.AsyncClient] = None, **kwargs: Any):
        super().__init__(api_key, **kwargs)
        self._http = http_client or httpx.AsyncClient(timeout=self.timeout)
        self.tools = AsyncTools(self)

    async def _send(self, method: str, url: str, headers: Dict[str, str], idempotent: Optional[bool] = None,
                    **kwargs: Any) -> httpx.Response:
        for attempt in range(self.max_retries + 1):
            try:
                response: Optional[httpx.Response] = await self._http.request(method, url, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                if attempt >= self.max_retries or not _should_retry(method, None, idempotent):
                    raise APIError(f"request failed: {exc}") from exc
                response = None
            if response is not None and (attempt >= self.max_retries or not _should_retry(method, response, idempotent)):
                return response
            await asyncio.sleep(_retry_delay(attempt, response))
        raise AssertionError("unreachable")

    async def _request(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, json: Any = None,
                       dashboard: bool = False) -> Any:
        url, headers = (self._dashboard_args if dashboard else self._rest_args)(path)
        response = await self._send(method, url, headers, params=_clean(params or {}), json=json)
        _raise_for(response)
        return None if response.status_code == 204 else _body(response)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncConcierge":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


# ---- Tools (MCP over Streamable HTTP) ----

class Tools(ToolMethods):
    """client.tools.<name>(**kwargs), client.tools.call(name, args), client.tools.list()."""

    def __init__(self, client: Concierge):
        self._c = client
        self._session: Optional[str] = None
        self._id = 0

    def _post(self, method: str, params: Any, notify: bool = False, idempotent: bool = False) -> httpx.Response:
        url, headers = self._c._mcp_args(self._session)
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self._id += 1
            payload["id"] = self._id
        return self._c._send("POST", url, headers, idempotent=idempotent, json=payload)

    def _initialize(self) -> None:
        self._session = None
        r = self._post("initialize", {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {},
                                      "clientInfo": {"name": "concierge-python", "version": __version__}}, idempotent=True)
        _raise_for(r)
        _rpc_result(_rpc_message(r, self._id))
        self._session = r.headers.get("mcp-session-id")
        _raise_for(self._post("notifications/initialized", {}, notify=True, idempotent=True))

    def _rpc(self, method: str, params: Any, idempotent: bool = False) -> Any:
        if self._session is None:
            self._initialize()
        r = self._post(method, params, idempotent=idempotent)
        if _session_expired(r):
            self._initialize()
            r = self._post(method, params, idempotent=idempotent)
        _raise_for(r)
        return _rpc_result(_rpc_message(r, self._id))

    def call(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        return _tool_result(self._rpc("tools/call", {"name": name, "arguments": arguments or {}}))

    def list(self) -> List[Dict[str, Any]]:
        tools: List[Dict[str, Any]] = []
        cursor = None
        while True:
            res = self._rpc("tools/list", {"cursor": cursor} if cursor else {}, idempotent=True) or {}
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools


class AsyncTools(ToolMethods):
    """Async variant of Tools: every method returns an awaitable."""

    def __init__(self, client: AsyncConcierge):
        self._c = client
        self._session: Optional[str] = None
        self._id = 0
        self._lock = asyncio.Lock()

    async def _post(self, method: str, params: Any, notify: bool = False, idempotent: bool = False) -> Tuple[httpx.Response, int]:
        url, headers = self._c._mcp_args(self._session)
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        self._id += 1
        if not notify:
            payload["id"] = self._id
        rid = self._id  # captured before awaiting so concurrent calls match their own response
        return await self._c._send("POST", url, headers, idempotent=idempotent, json=payload), rid

    async def _initialize(self) -> None:
        self._session = None
        r, rid = await self._post("initialize", {"protocolVersion": MCP_PROTOCOL_VERSION, "capabilities": {},
                                                 "clientInfo": {"name": "concierge-python", "version": __version__}}, idempotent=True)
        _raise_for(r)
        _rpc_result(_rpc_message(r, rid))
        self._session = r.headers.get("mcp-session-id")
        _raise_for((await self._post("notifications/initialized", {}, notify=True, idempotent=True))[0])

    async def _rpc(self, method: str, params: Any, idempotent: bool = False) -> Any:
        async with self._lock:
            if self._session is None:
                await self._initialize()
        r, rid = await self._post(method, params, idempotent=idempotent)
        if _session_expired(r):
            async with self._lock:
                await self._initialize()
            r, rid = await self._post(method, params, idempotent=idempotent)
        _raise_for(r)
        return _rpc_result(_rpc_message(r, rid))

    async def call(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:  # type: ignore[override]
        return _tool_result(await self._rpc("tools/call", {"name": name, "arguments": arguments or {}}))

    async def list(self) -> List[Dict[str, Any]]:
        tools: List[Dict[str, Any]] = []
        cursor = None
        while True:
            res = await self._rpc("tools/list", {"cursor": cursor} if cursor else {}, idempotent=True) or {}
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                return tools


# ---- REST resources (shared by both clients: on AsyncConcierge each method returns an awaitable) ----

class _Resource:
    def __init__(self, client: _Base):
        self._c = client

    def _req(self, method: str, path: str, params: Optional[Dict[str, Any]] = None, json: Any = None) -> Any:
        return self._c._request(method, path, params, json)  # type: ignore[attr-defined]


class Tickets(_Resource):
    def list(self, *, status: Optional[str] = None, agent_id: Optional[str] = None, user_id: Optional[str] = None,
             limit: Optional[int] = None, offset: Optional[int] = None) -> TicketList:
        """One page: {"tickets": [...], "total": n}."""
        return self._req("GET", "/tickets", {"status": status, "agentId": agent_id, "userId": user_id,
                                             "limit": limit, "offset": offset})

    def iter(self, *, status: Optional[str] = None, agent_id: Optional[str] = None, user_id: Optional[str] = None,
             page_size: int = 100) -> Union[Iterator[Ticket], AsyncIterator[Ticket]]:
        """Every matching ticket, paging by offset. Use `async for` on AsyncConcierge."""
        filters = {"status": status, "agent_id": agent_id, "user_id": user_id, "limit": page_size}
        if isinstance(self._c, AsyncConcierge):
            return self._aiter(filters)
        return self._iter(filters)

    def _iter(self, filters: Dict[str, Any]) -> Iterator[Ticket]:
        offset = 0
        while True:
            page = self.list(offset=offset, **filters)
            yield from page["tickets"]
            offset += len(page["tickets"])
            if not page["tickets"] or offset >= page["total"]:
                return

    async def _aiter(self, filters: Dict[str, Any]) -> AsyncIterator[Ticket]:
        offset = 0
        while True:
            page = await self.list(offset=offset, **filters)  # type: ignore[misc]
            for t in page["tickets"]:
                yield t
            offset += len(page["tickets"])
            if not page["tickets"] or offset >= page["total"]:
                return

    def search(self, q: str, *, limit: Optional[int] = None) -> List[Ticket]:
        return self._req("GET", "/tickets/search", {"q": q, "limit": limit})

    def get(self, ticket_id: str) -> Ticket:
        return self._req("GET", f"/tickets/{ticket_id}")

    def update(self, ticket_id: str, data: TicketUpdate) -> Ticket:
        return self._req("PATCH", f"/tickets/{ticket_id}", json=data)


class Agents(_Resource):
    def list(self) -> List[Agent]:
        return self._req("GET", "/agents")

    def get(self, agent_id: str) -> Agent:
        return self._req("GET", f"/agents/{agent_id}")


class Customers(_Resource):
    def list(self, *, q: Optional[str] = None, vip: Optional[bool] = None, limit: Optional[int] = None) -> List[Customer]:
        return self._req("GET", "/customers", {"q": q, "vip": None if vip is None else str(vip).lower(), "limit": limit})

    def get(self, user_id: str) -> Customer:
        return self._req("GET", f"/customers/{user_id}")


class Tags(_Resource):
    def list(self) -> List[TicketTag]:
        return self._req("GET", "/tags")


class KnowledgeBase(_Resource):
    def list(self) -> List[KBArticle]:
        return self._req("GET", "/kb")

    def create(self, data: KBArticleCreate) -> KBArticle:
        return self._req("POST", "/kb", json=data)

    def update(self, article_id: str, data: KBArticleUpdate) -> KBArticle:
        return self._req("PATCH", f"/kb/{article_id}", json=data)

    def delete(self, article_id: str) -> Any:
        return self._req("DELETE", f"/kb/{article_id}")


class Transcripts(_Resource):
    def list(self, *, limit: Optional[int] = None) -> List[Transcript]:
        return self._req("GET", "/transcripts", {"limit": limit})

    def get(self, ticket_id: str) -> Transcript:
        return self._req("GET", f"/transcripts/{ticket_id}")


class Analytics(_Resource):
    def summary(self, *, days: Optional[int] = None) -> Dict[str, Any]:
        return self._req("GET", "/analytics", {"days": days})

    def peak_hours(self, *, days: Optional[int] = None) -> Any:
        return self._req("GET", "/analytics/peak-hours", {"days": days})

    def export(self, *, days: Optional[int] = None, format: Optional[str] = None) -> Any:
        """Returns parsed JSON, or the raw text for format="csv"."""
        return self._req("GET", "/analytics/export", {"days": days, "format": format})


class Csat(_Resource):
    def summary(self) -> CsatSummary:
        return self._req("GET", "/csat")

    def responses(self, *, limit: Optional[int] = None, min_rating: Optional[int] = None) -> List[CSATResponse]:
        return self._req("GET", "/csat/responses", {"limit": limit, "minRating": min_rating})


class _Dashboard(_Resource):
    def request(self, method: str, path: str, json: Any = None, params: Optional[Dict[str, Any]] = None) -> Any:
        """Any dashboard route with the account token; path is relative to /api/v1 (e.g. "/guilds/123/panels")."""
        return self._c._request(method.upper(), path, params, json, dashboard=True)  # type: ignore[attr-defined]


class _GuildScope(_Dashboard):
    def __init__(self, client: _Base, guild_id: str):
        super().__init__(client)
        self._gid = guild_id

    def request(self, method: str, path: str, json: Any = None, params: Optional[Dict[str, Any]] = None) -> Any:
        """Path relative to /api/v1/guilds/{guild_id} (e.g. "/panels")."""
        return super().request(method, f"/guilds/{self._gid}/{path.lstrip('/')}", json, params)


class AccountTokens(_Dashboard):
    def list(self) -> List[Dict[str, Any]]:
        return self.request("GET", "/auth/tokens")

    def create(self, name: str) -> Dict[str, Any]:
        """Returns {id, name, token, prefix, createdAt}; the token is shown only once."""
        return self.request("POST", "/auth/tokens", {"name": name})

    def revoke(self, token_id: str) -> None:
        return self.request("DELETE", f"/auth/tokens/{token_id}")


class Account(_Dashboard):
    """Account token (cpat_) access: acts as the dashboard user on every dashboard route."""

    def __init__(self, client: _Base):
        super().__init__(client)
        self.tokens = AccountTokens(client)

    def me(self) -> Dict[str, Any]:
        return self.request("GET", "/auth/me")

    def guilds(self) -> List[Dict[str, Any]]:
        return self.request("GET", "/auth/guilds")

    def guild(self, guild_id: Optional[str] = None) -> _GuildScope:
        """Guild-scoped requests; defaults to the client's guild_id."""
        return _GuildScope(self._c, guild_id or self._c._guild())
