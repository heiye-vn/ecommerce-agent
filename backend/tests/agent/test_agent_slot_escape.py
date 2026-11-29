import asyncio
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.core.db import create_database_engine
from app.main import app
from app.models import AgentSession
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage5a import seed_stage5a_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox

PASSWORD = "hardening-agent-password-123"


class _EscapeEmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * 1024
            vec[1 if "退款" in text else 0] = 1.0
            vectors.append(vec)
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


class _EscapeRerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        ranked = [
            RerankResultItem(index=idx, score=0.95 if "退款" in doc and "退款" in query else 0.3)
            for idx, doc in enumerate(documents)
        ]
        ranked.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def agent_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "outbox")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _EscapeEmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _EscapeRerankStub())

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.upgrade(config, "head")
    try:
        asyncio.run(_seed_world(database_url))
        with TestClient(app, base_url="https://testserver") as client:
            yield client
    finally:
        command.downgrade(config, "base")


async def _seed_world(database_url: str) -> None:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions.begin() as session:
            await seed_demo_operator(session, PASSWORD)
        async with sessions.begin() as session:
            await seed_catalog(session)
        async with sessions.begin() as session:
            await seed_stage2_sandbox(session, PASSWORD)
        async with sessions.begin() as session:
            await seed_stage5a_sandbox(session)
        await seed_stage5b_sandbox(sessions, embedding_client=_EscapeEmbeddingStub())
    finally:
        await engine.dispose()


def _login(client: TestClient, username: str) -> dict:
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return response.json()


async def _load_context_json(database_url: str, session_id: int) -> dict | None:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            return await session.scalar(
                select(AgentSession.context_json).where(AgentSession.id == session_id)
            )
    finally:
        await engine.dispose()


def test_agent_slot_escape_cancel_and_promotion_price_block(
    agent_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stub_classify(message: str) -> QueryIntent:
        if "规则" in message:
            return QueryIntent(kind="knowledge_qa")
        if "确认" in message:
            return QueryIntent(kind="confirm_plan")
        if "促销" in message:
            return QueryIntent(
                kind="promotion",
                sku_code="SKU-001" if "SKU-001" in message else None,
                discount=Decimal("8"),
                duration_days=3,
            )
        if "调价" in message or "调到" in message:
            return QueryIntent(
                kind="price_change",
                sku_code="SKU-011" if "SKU-011" in message else ("SKU-001" if "SKU-001" in message else None),
                target_price=Decimal("69.00") if "69" in message else None,
                price_change_reason="促销冲突测试" if "69" in message else None,
            )
        return QueryIntent(kind="unsupported")

    monkeypatch.setattr(graph, "classify", stub_classify)

    ops = _login(agent_client, "ops.demo")
    shop_id = next(s["id"] for s in ops["shops"] if s["name"] != SECOND_DEMO_SHOP)
    headers = {"Authorization": f"Bearer {ops['access_token']}"}

    # 1. 促销追问开始日期途中问规则 -> 成功跳出槽位并命中文库引用
    p1 = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "给 SKU-001 做 8 折、持续 3 天的促销"},
    )
    assert p1.status_code == 200
    assert p1.json()["kind"] == "promotion_clarify"
    session_id = p1.json()["session_id"]

    qa = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "退款规则是什么？", "session_id": session_id},
    )
    assert qa.status_code == 200
    qa_body = qa.json()
    assert qa_body["kind"] == "knowledge_qa"
    assert any(c["doc_no"] == "DOC-003" for c in qa_body["knowledge"]["citations"])

    # 2. 调价追问中显式说“取消” -> 清空 context_json，下轮说“确认”不会误提交
    c1 = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "给 SKU-001 发起常规调价", "session_id": session_id},
    )
    assert c1.status_code == 200
    assert c1.json()["kind"] == "price_change_clarify"
    assert asyncio.run(_load_context_json(database_url, session_id)) is not None

    cancelled = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "取消", "session_id": session_id},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["kind"] == "clarify"
    assert "已取消" in cancelled.json()["message"]
    assert asyncio.run(_load_context_json(database_url, session_id)) is None

    after_cancel_confirm = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "确认并提交", "session_id": session_id},
    )
    assert after_cancel_confirm.status_code == 200
    assert after_cancel_confirm.json()["kind"] == "clarify"
    assert "还没有待确认的完整方案" in after_cancel_confirm.json()["message"]

    # 3. 对存在 active 促销 PRM-20261119-01 的 SKU-011 预览调价 -> 返回 price_change_blocked
    blocked = agent_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=headers,
        json={"message": "把 SKU-011 调到 69 元，原因尝试调价"},
    )
    assert blocked.status_code == 200
    blocked_body = blocked.json()
    assert blocked_body["kind"] == "price_change_blocked"
    assert "PRM-20261119-01" in blocked_body["message"]
    assert blocked_body["price_change"]["eligible"] is False
