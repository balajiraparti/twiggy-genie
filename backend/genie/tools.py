"""Use the official MCP client in-process. Bearer never leaves this ASGI application."""

from contextlib import AsyncExitStack
from time import perf_counter
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.concurrency import run_in_threadpool

from ..mcp_server import TOOLS, resource


class ToolFailure(Exception):
    def __init__(self, data):
        self.data = data
        super().__init__(data["code"])


class Commerce:
    def __init__(self, app, token, turn):
        self.turn = turn
        self.app = app
        self.token = token
        self.stack = AsyncExitStack()
        self.session = None
        self.calls = 0
        self.writes = 0

    async def start(self):
        http = await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app),
                headers={"Authorization": "Bearer " + self.token},
                trust_env=False,
                timeout=25,
            )
        )
        read, write, _ = await self.stack.enter_async_context(
            streamable_http_client(resource(), http_client=http)
        )
        self.session = await self.stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        self.names = {t.name for t in (await self.session.list_tools()).tools}

    async def call(self, name, **args):
        if name not in TOOLS or self.calls >= 8:
            raise ToolFailure({"code": "TOOL_LIMIT"})
        if self.session is None:
            await self.start()
        if name not in self.names:
            raise ToolFailure({"code": "INSUFFICIENT_SCOPE"})
        self.calls += 1
        key = None
        if not TOOLS[name].scope.endswith(":read"):
            if self.writes:
                raise ToolFailure({"code": "ONE_CHANGE_PER_TURN"})
            self.writes += 1
            key = args["request_id"] = "genie_" + uuid4().hex
        await run_in_threadpool(self.turn.before_tool, key)
        start = perf_counter()
        self.turn.event("tool_started", tool=name)
        result = await self.session.call_tool(name, arguments=args)
        data = result.structuredContent or {"code": "TOOL_ERROR"}
        self.turn.event(
            "tool_finished",
            tool=name,
            outcome=data.get("code", "ok"),
            duration_ms=int(1000 * (perf_counter() - start)),
        )
        if result.isError or not result.structuredContent:
            raise ToolFailure(data)
        return data
