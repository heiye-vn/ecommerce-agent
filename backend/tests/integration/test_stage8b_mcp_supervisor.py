import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph, mcp_bridge
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.agent.supervisor import detect_supervisor_domains
from app.core.db import create_database_engine, create_session_factory
from app.main import app
from app.mcp_server.client import CommerceMCPClient
from app.mcp_server.server import READONLY_MCP_TOOL_NAMES
from app.models import AgentTask, AgentToolCall
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import seed_stage2_sandbox
from app.services.seed_stage4 import seed_stage4_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox

PASSWORD = "stage8b-mcp-test-pw-123"
MCP_TOKEN = "stage8b-mcp-secret-token"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _Stage8bEmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            if "退" in text or "售后" in text or "订单" in text:
                vectors.append(_topic_vector(2))
            else:
                vectors.append(_topic_vector(0))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


class _Stage8bRerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        ranked = [
            RerankResultItem(index=idx, score=0.95 if ("退" in doc or "售后" in doc) else 0.4)
            for idx, doc in enumerate(documents)
        ]
        ranked.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage8b_seeded_db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("MCP_AUTH_TOKEN", MCP_TOKEN)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _Stage8bEmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _Stage8bRerankStub())

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.upgrade(cfg, "head")

    async def seed_world() -> None:
        engine = create_database_engine(database_url)
        factory = create_session_factory(engine)
        try:
            async with factory.begin() as session:
                await seed_demo_operator(session, PASSWORD)
            async with factory.begin() as session:
                await seed_catalog(session)
            async with factory.begin() as session:
                await seed_stage2_sandbox(session, PASSWORD)
            async with factory.begin() as session:
                await seed_stage4_sandbox(session)
            await seed_stage5b_sandbox(factory, embedding_client=_Stage8bEmbeddingStub())
        finally:
            await engine.dispose()

    try:
        asyncio.run(seed_world())
        yield database_url
    finally:
        command.downgrade(cfg, "base")


def _login_operator(client: TestClient) -> tuple[dict[str, str], int]:
    resp = client.post("/api/auth/login", json={"username": "ops.demo", "password": PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, int(body["shops"][0]["id"])


def test_mcp_server_auth_discovery_and_readonly_tools(stage8b_seeded_db: str) -> None:
    del stage8b_seeded_db

    async def run_mcp_protocol() -> None:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                follow_redirects=True,
            ) as hc:
                login_resp = await hc.post(
                    "/api/auth/login",
                    json={"username": "ops.demo", "password": PASSWORD},
                )
                assert login_resp.status_code == 200
                shop_id = int(login_resp.json()["shops"][0]["id"])

                # 1. 无 Token 或错误 Token 访问 /mcp 必须被拒绝
                unauth = await hc.post(
                    "/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
                )
                assert unauth.status_code == 401
                assert unauth.json()["code"] == "MCP_UNAUTHORIZED"

                wrong_auth = await hc.post(
                    "/mcp/",
                    headers={"Authorization": "Bearer wrong-token"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                )
                assert wrong_auth.status_code == 401

            # 2. 通过标准 MCP Streamable HTTP Client 连接验证 tools/list 与 tools/call
            mcp_client = CommerceMCPClient(
                server_url="http://testserver/mcp",
                auth_token=MCP_TOKEN,
                asgi_app=app,
            )
            tools = await mcp_client.list_tools()
            names = [t["name"] for t in tools]
            assert set(names) == set(READONLY_MCP_TOOL_NAMES)
            for forbidden in (
                "approve",
                "reject",
                "submit_promotion",
                "submit_refund",
                "submit_price_change",
            ):
                assert all(forbidden not in name for name in names)

            sales_res = await mcp_client.call_tool(
                "query_sales",
                {"shop_id": shop_id, "sku_code": "SKU-001", "as_of": "2026-11-21"},
            )
            assert sales_res["found"] is True
            assert sales_res["sales"]["sku_code"] == "SKU-001"
            assert sales_res["sales"]["units_sold"] >= 0

            health_res = await mcp_client.call_tool(
                "get_catalog_health",
                {"shop_id": shop_id, "as_of": "2026-11-21", "days": 7, "safety_days": 14},
            )
            assert health_res["total_skus"] >= 1
            assert "replenishment_items" in health_res

            order_res = await mcp_client.call_tool(
                "query_order",
                {"shop_id": shop_id, "exception_only": True},
            )
            assert len(order_res["answer"]["order_result"]["items"]) >= 1

            kb_res = await mcp_client.call_tool(
                "search_knowledge",
                {
                    "organization_id": 1,
                    "shop_id": shop_id,
                    "actor_roles": ["operator"],
                    "query": "异常订单退款规则",
                    "top_n": 3,
                },
            )
            assert len(kb_res["citations"]) >= 1

    asyncio.run(run_mcp_protocol())


def test_supervisor_multi_subgraph_and_mcp_transport_end_to_end(
    stage8b_seeded_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. 验证多域路由识别与写操作护栏
    assert detect_supervisor_domains(
        "帮我盘一下库存周转慢的商品，同时看看有哪些异常订单并结合售后规则说明退款条件"
    ) == ["analytics", "aftersales", "knowledge"]
    assert detect_supervisor_domains("帮我看下有哪些异常订单需要处理") == ["aftersales"]
    assert detect_supervisor_domains("给 SKU-001 创建一个 8 折、持续 3 天的促销") == []
    assert detect_supervisor_domains("确认刚才的方案") == []

    # 2. 在启动 TestClient 前设置 AGENT_TOOL_TRANSPORT=mcp 并通过 ASGITransport 闭环验证工具审计
    monkeypatch.setenv("AGENT_TOOL_TRANSPORT", "mcp")
    monkeypatch.setattr(
        mcp_bridge,
        "build_mcp_client",
        lambda settings: CommerceMCPClient(
            server_url="http://testserver/mcp",
            auth_token=settings.mcp_auth_token,
            asgi_app=app,
        ),
    )

    async def fake_classify(message: str, **_kwargs: Any) -> QueryIntent:
        if "周转" in message and "异常订单" in message:
            return QueryIntent(kind="analytics_research")
        if "最近 7 天销量" in message:
            return QueryIntent(kind="sales", sku_code="SKU-001")
        return QueryIntent(kind="order_query", exception_only=True)

    monkeypatch.setattr(graph, "classify", fake_classify)

    with TestClient(app, base_url="https://testserver") as client:
        headers, shop_id = _login_operator(client)

        composite_prompt = "帮我盘一下库存周转慢的商品，同时看看有哪些异常订单并结合售后规则说明退款条件"
        resp = client.post(
            f"/api/shops/{shop_id}/agent/query",
            headers=headers,
            json={"message": composite_prompt},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["kind"] == "analytics_report"
        report = body["analytics_report"]
        assert report["orchestration_mode"] == "supervisor"
        assert report["delegated_agents"] == ["经营分析专家", "售后风控专家", "规则知识库专家"]
        assert len(body["order_result"]["items"]) >= 1
        assert len(body["knowledge"]["citations"]) >= 1
        assert body["tool_calls"] >= 3
        task_id = body["task_id"]

        # 3. 验证流式 SSE 端点同样发射 delegate + subgraph + tool_call + final 事件
        stream_resp = client.post(
            f"/api/shops/{shop_id}/agent/query/stream",
            headers=headers,
            json={"message": composite_prompt, "session_id": body["session_id"]},
        )
        assert stream_resp.status_code == 200
        events: list[tuple[str, dict[str, Any]]] = []
        current_event = "message"
        for line in stream_resp.text.splitlines():
            if line.startswith("event: "):
                current_event = line[7:].strip()
            elif line.startswith("data: "):
                events.append((current_event, json.loads(line[6:])))

        step_types = [p.get("step") for name, p in events if name == "step"]
        assert "delegate" in step_types
        assert "subgraph" in step_types
        final_payload = next(p for name, p in events if name == "final")
        assert final_payload["analytics_report"]["orchestration_mode"] == "supervisor"

        # 4. 回归验证：单领域请求仍走单一模式（不触发 Supervisor）
        single_resp = client.post(
            f"/api/shops/{shop_id}/agent/query",
            headers=headers,
            json={"message": "查一下 SKU-001 最近 7 天销量"},
        )
        assert single_resp.status_code == 200
        assert single_resp.json()["kind"] == "sales"

    # 检查审计工具调用记录了 transport=mcp
    async def check_audit_transport() -> list[dict[str, Any]]:
        engine = create_database_engine(stage8b_seeded_db)
        factory = create_session_factory(engine)
        try:
            async with factory() as session:
                task = await session.scalar(select(AgentTask).where(AgentTask.id == task_id))
                assert task is not None
                assert task.task_type == "supervisor_research"
                calls = list(
                    await session.scalars(
                        select(AgentToolCall).where(AgentToolCall.task_id == task_id)
                    )
                )
                return [dict(c.response_summary or {}) for c in calls]
        finally:
            await engine.dispose()

    summaries = asyncio.run(check_audit_transport())
    assert len(summaries) >= 3
    assert all(item.get("transport") == "mcp" for item in summaries)
