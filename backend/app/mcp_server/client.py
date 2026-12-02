import json
from typing import Any

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent


class CommerceMCPClient:
    """面向 CommerceAgent MCP Streamable HTTP Server 的标准协议客户端。"""

    def __init__(
        self,
        *,
        server_url: str,
        auth_token: str | None = None,
        asgi_app: Any | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.server_url = server_url.rstrip("/")
        self.auth_token = auth_token
        self.asgi_app = asgi_app
        self.timeout_seconds = timeout_seconds

    def _build_http_client(self) -> httpx.AsyncClient:
        headers: dict[str, str] = {}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        if self.asgi_app is not None:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.asgi_app),
                base_url="http://testserver",
                headers=headers,
                follow_redirects=True,
                timeout=self.timeout_seconds,
            )
        return httpx.AsyncClient(
            headers=headers,
            follow_redirects=True,
            timeout=self.timeout_seconds,
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        async with self._build_http_client() as hc:
            async with streamable_http_client(self.server_url, http_client=hc) as (
                read_stream,
                write_stream,
                _,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    res = await session.list_tools()
                    return [
                        {
                            "name": tool.name,
                            "description": tool.description or "",
                            "input_schema": tool.inputSchema,
                        }
                        for tool in res.tools
                    ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with self._build_http_client() as hc:
            async with streamable_http_client(self.server_url, http_client=hc) as (
                read_stream,
                write_stream,
                _,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    res = await session.call_tool(name, arguments)
                    if res.isError:
                        err_text = "MCP tool execution failed"
                        for block in res.content:
                            if isinstance(block, TextContent) and block.text:
                                err_text = block.text
                                break
                        raise RuntimeError(err_text)
                    if isinstance(res.structuredContent, dict):
                        if "result" in res.structuredContent and isinstance(
                            res.structuredContent["result"], dict
                        ):
                            return res.structuredContent["result"]
                        return res.structuredContent
                    for block in res.content:
                        if isinstance(block, TextContent) and block.text:
                            parsed = json.loads(block.text)
                            if isinstance(parsed, dict):
                                return parsed
                            return {"value": parsed}
                    return {}
