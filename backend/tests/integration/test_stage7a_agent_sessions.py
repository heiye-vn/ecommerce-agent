import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph, llm_gateway
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.core.db import create_database_engine
from app.main import app
from app.models import AgentMessage, AgentSession, AgentTask
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import APPROVER_USERNAME, SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox

PASSWORD = "stage7a-session-test-pw-123"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _Stage7aEmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            if "售价" in text or "排期" in text or "复核" in text:
                vectors.append(_topic_vector(0))
            else:
                vectors.append(_topic_vector(1))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


class _Stage7aRerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        ranked = [
            RerankResultItem(index=idx, score=0.98 if "§4.3" in doc and "售价" in query else 0.4)
            for idx, doc in enumerate(documents)
        ]
        ranked.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


class _Chunk:
    def __init__(self, content: Any) -> None:
        self.content = content


class _FakeStreamChatClient:
    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks

    async def astream(self, _messages: Any) -> AsyncIterator[_Chunk]:
        for item in self._chunks:
            yield _Chunk(item)

    async def ainvoke(self, _messages: Any) -> _Chunk:
        return _Chunk("fallback-answer")

    def bind_tools(self, _tools: Any) -> "_FakeStreamChatClient":
        return self


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage7a_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("LLM_PROVIDER", "dashscope")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _Stage7aEmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _Stage7aRerankStub())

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
        await seed_stage5b_sandbox(sessions, embedding_client=_Stage7aEmbeddingStub())
    finally:
        await engine.dispose()


def _login(client: TestClient, username: str) -> tuple[dict[str, str], dict[str, Any]]:
    res = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert res.status_code == 200
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            frames.append((event_name, json.loads("\n".join(data_lines))))
    return frames


def test_agent_session_crud_snapshot_and_isolation(
    stage7a_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops_headers, ops_login = _login(stage7a_client, "ops.demo")
    shop_1 = ops_login["shops"][0]["id"]
    shop_2 = next(s["id"] for s in ops_login["shops"] if s["name"] == SECOND_DEMO_SHOP)

    async def fake_classify(message: str) -> QueryIntent:
        if "销量" in message:
            return QueryIntent(kind="sales", sku_code="SKU-001")
        if "8 折" in message:
            return QueryIntent(kind="promotion", sku_code="SKU-001", discount=8, duration_days=3)
        return QueryIntent(kind="unsupported")

    monkeypatch.setattr(graph, "classify", fake_classify)

    # 1. 创建会话 1 并走两轮对话（含促销缺参追问，验证 awaiting_follow_up 与完整卡片快照）
    r1 = stage7a_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=ops_headers,
        json={"message": "查一下 SKU-001 最近 7 天销量"},
    )
    assert r1.status_code == 200
    s1_id = r1.json()["session_id"]

    r2 = stage7a_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=ops_headers,
        json={"message": "给 SKU-001 做 8 折、持续 3 天的促销", "session_id": s1_id},
    )
    assert r2.status_code == 200
    assert r2.json()["kind"] == "promotion_clarify"

    # 2. 创建会话 2
    r3 = stage7a_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=ops_headers,
        json={"message": "查一下 SKU-001 最近 7 天销量"},
    )
    assert r3.status_code == 200
    s2_id = r3.json()["session_id"]
    assert s2_id != s1_id

    # 3. 验证列表按 updated_at DESC 排序，且包含消息数与待补参状态
    list_res = stage7a_client.get(f"/api/shops/{shop_1}/agent/sessions", headers=ops_headers)
    assert list_res.status_code == 200
    sessions = list_res.json()
    assert [item["id"] for item in sessions[:2]] == [s2_id, s1_id]
    s1_summary = next(item for item in sessions if item["id"] == s1_id)
    assert s1_summary["message_count"] == 4
    assert s1_summary["awaiting_follow_up"] == "promotion"
    assert s1_summary["last_kind"] == "promotion_clarify"

    # 4. 详情接口恢复完整消息流与结构化快照
    detail_res = stage7a_client.get(f"/api/shops/{shop_1}/agent/sessions/{s1_id}", headers=ops_headers)
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert len(detail["messages"]) == 4
    assert detail["messages"][1]["role"] == "assistant"
    assert detail["messages"][1]["answer"]["sales"]["units_sold"] == 120
    assert detail["messages"][3]["answer"]["kind"] == "promotion_clarify"

    # 5. 重命名会话（含空白校验）
    bad_rename = stage7a_client.patch(
        f"/api/shops/{shop_1}/agent/sessions/{s1_id}",
        headers=ops_headers,
        json={"title": "   "},
    )
    assert bad_rename.status_code == 422

    rename_res = stage7a_client.patch(
        f"/api/shops/{shop_1}/agent/sessions/{s1_id}",
        headers=ops_headers,
        json={"title": "SKU-001 促销复盘与排期"},
    )
    assert rename_res.status_code == 200
    assert rename_res.json()["title"] == "SKU-001 促销复盘与排期"

    # 6. 跨店铺访问返回 403；其他用户访问同样返回 403
    cross_shop = stage7a_client.get(f"/api/shops/{shop_2}/agent/sessions/{s1_id}", headers=ops_headers)
    assert cross_shop.status_code == 403

    approver_headers, _ = _login(stage7a_client, APPROVER_USERNAME)
    cross_user = stage7a_client.get(f"/api/shops/{shop_1}/agent/sessions/{s1_id}", headers=approver_headers)
    assert cross_user.status_code == 403

    # 7. 删除会话后返回 404 并级联清理消息和任务
    del_res = stage7a_client.delete(f"/api/shops/{shop_1}/agent/sessions/{s1_id}", headers=ops_headers)
    assert del_res.status_code == 200
    assert del_res.json() == {"deleted": True, "session_id": s1_id}

    after_get = stage7a_client.get(f"/api/shops/{shop_1}/agent/sessions/{s1_id}", headers=ops_headers)
    assert after_get.status_code == 404

    async def _check_cascade() -> tuple[int, int, int]:
        engine = create_database_engine(database_url)
        sm = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sm() as db:
                s_cnt = (await db.scalar(select(func.count(AgentSession.id)).where(AgentSession.id == s1_id))) or 0
                m_cnt = (
                    await db.scalar(select(func.count(AgentMessage.id)).where(AgentMessage.session_id == s1_id))
                ) or 0
                t_cnt = (await db.scalar(select(func.count(AgentTask.id)).where(AgentTask.session_id == s1_id))) or 0
                return int(s_cnt), int(m_cnt), int(t_cnt)
        finally:
            await engine.dispose()

    assert asyncio.run(_check_cascade()) == (0, 0, 0)


def test_agent_real_token_streaming_without_duplication(
    stage7a_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops_headers, ops_login = _login(stage7a_client, "ops.demo")
    shop_1 = ops_login["shops"][0]["id"]

    async def fake_classify(message: str) -> QueryIntent:
        if "售价" in message:
            return QueryIntent(kind="knowledge_qa")
        return QueryIntent(kind="analytics_research")

    monkeypatch.setattr(graph, "classify", fake_classify)
    monkeypatch.setattr(
        llm_gateway,
        "_get_or_create_client",
        lambda _channel: _FakeStreamChatClient(["第一段：", [{"type": "text", "text": "**结论成立**"}], "。"]),
    )

    with stage7a_client.stream(
        "POST",
        f"/api/shops/{shop_1}/agent/query/stream",
        headers=ops_headers,
        json={"message": "审批通过后如果 SKU 售价变了，还能按原方案排期吗？"},
    ) as resp:
        assert resp.status_code == 200
        frames = _parse_sse("".join(resp.iter_text()))

    deltas = [payload["text"] for name, payload in frames if name == "delta"]
    finals = [payload for name, payload in frames if name == "final"]
    assert deltas == ["第一段：", "**结论成立**", "。"]
    assert len(finals) == 1
    assert finals[0]["message"] == "第一段：**结论成立**。"
    assert finals[0]["kind"] == "knowledge_qa"
