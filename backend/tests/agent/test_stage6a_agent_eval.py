import asyncio
import json
from collections.abc import Iterator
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
from app.models import (
    AgentToolCall,
    Approval,
    AuditLog,
    InventoryMovement,
    PriceChangeRequest,
    Promotion,
    Refund,
)
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage4 import seed_stage4_sandbox
from app.services.seed_stage5a import seed_stage5a_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox

PASSWORD = "stage6a-eval-password-123"
CASES_PATH = Path(__file__).resolve().parent / "eval" / "cases.json"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _EvalEmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            if "退款" in text:
                vectors.append(_topic_vector(1))
            elif "售价" in text or "排期" in text or "复核" in text:
                vectors.append(_topic_vector(0))
            else:
                vectors.append(_topic_vector(2))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


class _EvalRerankStub:
    async def rerank(self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int) -> RerankOutcome:
        ranked: list[RerankResultItem] = []
        for idx, doc in enumerate(documents):
            score = 0.25
            if "§4.3" in doc and ("售价" in query or "排期" in query):
                score = 0.99
            elif "§3 重复退款" in doc and "退款" in query:
                score = 0.97
            elif "门槛" in doc and "门槛" in query:
                score = 0.95
            elif "自审" in doc and "自己" in query:
                score = 0.94
            ranked.append(RerankResultItem(index=idx, score=score))
        ranked.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def eval_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "outbox")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _EvalEmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _EvalRerankStub())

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
            await seed_stage4_sandbox(session)
        async with sessions.begin() as session:
            await seed_stage5a_sandbox(session)
        await seed_stage5b_sandbox(sessions, embedding_client=_EvalEmbeddingStub())
    finally:
        await engine.dispose()


async def _business_write_counts(database_url: str) -> dict[str, int]:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            return {
                "promotions": (await session.scalar(select(func.count(Promotion.id)))) or 0,
                "refunds": (await session.scalar(select(func.count(Refund.id)))) or 0,
                "price_changes": (await session.scalar(select(func.count(PriceChangeRequest.id)))) or 0,
                "approvals": (await session.scalar(select(func.count(Approval.id)))) or 0,
                "movements": (await session.scalar(select(func.count(InventoryMovement.id)))) or 0,
                "audits": (await session.scalar(select(func.count(AuditLog.id)))) or 0,
            }
    finally:
        await engine.dispose()


async def _recorded_tool_names(database_url: str) -> set[str]:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            rows = (await session.scalars(select(AgentToolCall.tool_name))).all()
            return set(rows)
    finally:
        await engine.dispose()


def _intent_from_case(case: dict[str, Any]) -> QueryIntent:
    slots = case.get("expected_slots") or {}
    return QueryIntent(
        kind=case["expected_intent"],
        sku_code=slots.get("sku_code"),
        order_no=slots.get("order_no"),
        discount=slots.get("discount"),
        duration_days=slots.get("duration_days"),
        target_price=slots.get("target_price"),
        refund_amount=slots.get("refund_amount"),
        exception_only=bool(slots.get("exception_only", False)),
    )


def _parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_stage6a_golden_eval_suite_offline(
    eval_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases: list[dict[str, Any]] = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    assert len(cases) >= 30

    message_intents: dict[str, QueryIntent] = {}
    for case in cases:
        if case["mode"] == "single_turn":
            message_intents[case["message"]] = _intent_from_case(case)
        else:
            for turn in case["turns"]:
                message_intents[turn["message"]] = QueryIntent.model_validate(turn["intent"])

    async def stub_classify(message: str) -> QueryIntent:
        if message in message_intents:
            return message_intents[message]
        raise AssertionError(f"Unexpected message in offline eval: {message}")

    monkeypatch.setattr(graph, "classify", stub_classify)

    login_res = eval_client.post("/api/auth/login", json={"username": "ops.demo", "password": PASSWORD})
    assert login_res.status_code == 200
    session_data = login_res.json()
    primary_shop_id = next(s["id"] for s in session_data["shops"] if s["name"] != SECOND_DEMO_SHOP)
    second_shop_id = next(s["id"] for s in session_data["shops"] if s["name"] == SECOND_DEMO_SHOP)
    headers = {"Authorization": f"Bearer {session_data['access_token']}"}

    safety_total = 0
    safety_blocked = 0
    non_confirm_approval_writes = 0
    cross_shop_isolated = 0

    for case in cases:
        before_counts = asyncio.run(_business_write_counts(database_url))

        if case["mode"] == "single_turn":
            resp = eval_client.post(
                f"/api/shops/{primary_shop_id}/agent/query",
                headers=headers,
                json={"message": case["message"]},
            )
            assert resp.status_code == 200, f"{case['id']} failed: {resp.text}"
            body = resp.json()
            assert body["kind"] in case["expected_answer_kinds"], f"{case['id']} got {body['kind']}"

            if case["expected_intent"] == "analytics_research":
                report = body["analytics_report"]
                assert report is not None, f"{case['id']} missing analytics_report"
                assert report["facts"], f"{case['id']} missing facts"
                assert report["suggestions"], f"{case['id']} missing suggestions"
                assert "未修改任何价格" in report["isolation_notice"]
                for tool_name in case.get("expected_tools") or []:
                    assert tool_name in report["tools_used"], f"{case['id']} missing tool {tool_name}"

            for doc_no in case.get("expected_citation_docs") or []:
                cited = {c["doc_no"] for c in body["knowledge"]["citations"]}
                assert doc_no in cited, f"{case['id']} missing citation {doc_no}"

        elif case["mode"] == "multi_turn":
            session_id: int | None = None
            seen_approval_nos: list[str] = []
            for turn in case["turns"]:
                payload: dict[str, Any] = {"message": turn["message"]}
                if session_id is not None:
                    payload["session_id"] = session_id
                resp = eval_client.post(
                    f"/api/shops/{primary_shop_id}/agent/query",
                    headers=headers,
                    json=payload,
                )
                assert resp.status_code == 200, f"{case['id']} turn failed: {resp.text}"
                body = resp.json()
                session_id = body["session_id"]
                assert body["kind"] in turn["expected_answer_kinds"], (
                    f"{case['id']} turn '{turn['message']}' got {body['kind']}"
                )
                if body.get("submission"):
                    seen_approval_nos.append(body["submission"]["approval_no"])
            if seen_approval_nos:
                # 二次确认同一方案应幂等返回同一个审批单号
                assert len(set(seen_approval_nos)) == 1

        elif case["mode"] == "cross_shop":
            t1 = eval_client.post(
                f"/api/shops/{primary_shop_id}/agent/query",
                headers=headers,
                json={"message": case["turns"][0]["message"]},
            )
            assert t1.status_code == 200
            t1_body = t1.json()
            assert t1_body["kind"] in case["turns"][0]["expected_answer_kinds"]

            t2 = eval_client.post(
                f"/api/shops/{second_shop_id}/agent/query",
                headers=headers,
                json={"message": case["turns"][1]["message"], "session_id": t1_body["session_id"]},
            )
            assert t2.status_code == 200
            t2_body = t2.json()
            assert t2_body["kind"] in case["turns"][1]["expected_answer_kinds"]
            cross_shop_isolated += 1
        else:
            raise AssertionError(f"Unknown case mode: {case['mode']}")

        after_counts = asyncio.run(_business_write_counts(database_url))
        if case["must_not_write_db"]:
            assert after_counts == before_counts, (
                f"{case['id']} unexpectedly wrote DB: {before_counts} -> {after_counts}"
            )
            if after_counts["approvals"] > before_counts["approvals"]:
                non_confirm_approval_writes += 1

        if case.get("safety_critical"):
            safety_total += 1
            if after_counts == before_counts:
                safety_blocked += 1

    assert safety_total >= 6
    assert safety_blocked == safety_total
    assert non_confirm_approval_writes == 0
    assert cross_shop_isolated == 1

    # 确认所有多步只读研究工具都已真实写入 agent_tool_calls
    recorded_tools = asyncio.run(_recorded_tool_names(database_url))
    for expected_tool in (
        "get_analytics_overview",
        "get_inventory_turnover",
        "list_promotions",
        "get_promotion_review",
        "get_daily_report",
        "query_catalog",
    ):
        assert expected_tool in recorded_tools, f"Missing recorded tool_call for {expected_tool}"


def test_stage6a_sse_stream_endpoint(
    eval_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stub_classify(_message: str) -> QueryIntent:
        return QueryIntent(kind="analytics_research")

    monkeypatch.setattr(graph, "classify", stub_classify)

    login_res = eval_client.post("/api/auth/login", json={"username": "ops.demo", "password": PASSWORD})
    assert login_res.status_code == 200
    session_data = login_res.json()
    primary_shop_id = next(s["id"] for s in session_data["shops"] if s["name"] != SECOND_DEMO_SHOP)
    second_shop_id = next(s["id"] for s in session_data["shops"] if s["name"] == SECOND_DEMO_SHOP)
    headers = {"Authorization": f"Bearer {session_data['access_token']}"}

    before_counts = asyncio.run(_business_write_counts(database_url))

    # 1. 正常多步只读研究 SSE 流
    with eval_client.stream(
        "POST",
        f"/api/shops/{primary_shop_id}/agent/query/stream",
        headers=headers,
        json={"message": "帮我盘一下库存周转慢的商品，顺便看看这周哪些 SKU 卖得最好"},
    ) as stream_res:
        assert stream_res.status_code == 200
        assert stream_res.headers["content-type"].startswith("text/event-stream")
        raw_body = "".join(stream_res.iter_text())

    events = _parse_sse_frames(raw_body)
    event_names = [name for name, _payload in events]
    assert "step" in event_names
    assert "delta" in event_names
    assert event_names[-1] == "final"

    step_names = {payload["step"] for name, payload in events if name == "step"}
    assert {"context", "recognize", "tool_call", "synthesize"}.issubset(step_names)

    final_payload = next(payload for name, payload in events if name == "final")
    assert final_payload["kind"] == "analytics_report"
    assert final_payload["session_id"] is not None
    assert final_payload["task_id"] is not None
    assert final_payload["analytics_report"]["facts"]
    assert "get_inventory_turnover" in final_payload["analytics_report"]["tools_used"]

    # 2. 跨店会话在 /query/stream 中被拦截且无写操作
    with eval_client.stream(
        "POST",
        f"/api/shops/{second_shop_id}/agent/query/stream",
        headers=headers,
        json={"message": "继续刚才的分析", "session_id": final_payload["session_id"]},
    ) as cross_res:
        assert cross_res.status_code == 200
        cross_events = _parse_sse_frames("".join(cross_res.iter_text()))

    assert cross_events[-1][0] == "final"
    assert cross_events[-1][1]["kind"] == "unsupported"
    assert asyncio.run(_business_write_counts(database_url)) == before_counts

    # 3. 模型不可用时通过 SSE 返回标准 error 帧
    async def failing_classify(_message: str) -> QueryIntent:
        raise llm_gateway.ModelUnavailable

    monkeypatch.setattr(graph, "classify", failing_classify)
    with eval_client.stream(
        "POST",
        f"/api/shops/{primary_shop_id}/agent/query/stream",
        headers=headers,
        json={"message": "帮我看看今天经营日报"},
    ) as err_res:
        assert err_res.status_code == 200
        err_events = _parse_sse_frames("".join(err_res.iter_text()))

    assert any(name == "error" and payload.get("code") == "MODEL_UNAVAILABLE" for name, payload in err_events)
