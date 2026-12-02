import asyncio
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph, judge
from app.agent.eval_metrics import (
    compute_mrr_at_k,
    compute_ndcg_at_k,
    compute_recall_at_k,
    run_rag_ablation,
)
from app.agent.judge import AnswerJudgeScore, judge_agent_answer
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.core.config import AppSettings
from app.core.db import create_database_engine, create_session_factory
from app.main import app
from app.schemas.agent import QueryIntent
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import seed_stage2_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox

PASSWORD = "stage8c-eval-memory-pw-123"
RAG_CASES_PATH = Path(__file__).resolve().parents[1] / "agent" / "eval" / "rag_cases.json"
JUDGE_CASES_PATH = Path(__file__).resolve().parents[1] / "agent" / "eval" / "judge_cases.json"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _Stage8cEmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            if "售价" in text or "排期" in text or "成本" in text or "促销运营规则" in text:
                vectors.append(_topic_vector(0))
            elif "自审" in text or "驳回" in text or "死信" in text or "审批" in text:
                vectors.append(_topic_vector(1))
            elif "退" in text or "余额" in text:
                vectors.append(_topic_vector(2))
            else:
                vectors.append(_topic_vector(3))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_texts([text]))[0]


class _Stage8cRerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        scored: list[RerankResultItem] = []
        for idx, doc in enumerate(documents):
            score = 0.2
            if "售价" in query and "§4.3" in doc:
                score = 0.99
            elif "成本" in query and "§1.1" in doc and "促销运营规则" in doc:
                score = 0.97
            elif ("自审" in query or "跨店铺" in query) and "§1.1" in doc and "促销审批操作规范" in doc:
                score = 0.96
            elif ("驳回" in query or "死信" in query) and "§2.2" in doc:
                score = 0.95
            elif ("上限" in query or "在途" in query) and "§1" in doc and "订单退款处理规范" in doc:
                score = 0.94
            elif ("重复" in query or "恢复" in query or "待审批退款" in query) and "§3" in doc:
                score = 0.93
            scored.append(RerankResultItem(index=idx, score=score))
        scored.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=scored[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage8c_seeded_db(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")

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
            await seed_stage5b_sandbox(factory, embedding_client=_Stage8cEmbeddingStub())
        finally:
            await engine.dispose()

    try:
        asyncio.run(seed_world())
        yield database_url
    finally:
        command.downgrade(cfg, "base")


def test_ir_metrics_and_rag_ablation_pipeline(stage8c_seeded_db: str) -> None:
    # 1. 验证 IR 指标纯函数精确值
    assert compute_recall_at_k([True, False, True], 2, 3) == 1.0
    assert compute_recall_at_k([False, True, False], 2, 1) == 0.0
    assert compute_mrr_at_k([False, True, False], 3) == 0.5
    assert compute_ndcg_at_k([True, False, False], 1, 3) == 1.0
    assert compute_recall_at_k([False, False], 0, 3) == 1.0
    assert compute_recall_at_k([True, False], 0, 3) == 0.0

    # 2. 在 Testcontainers PostgreSQL 上执行四路消融评测
    cases: list[dict[str, Any]] = json.loads(RAG_CASES_PATH.read_text(encoding="utf-8"))

    async def run_ablation_check() -> None:
        engine = create_database_engine(stage8c_seeded_db)
        factory = create_session_factory(engine)
        try:
            async with factory() as session:
                metrics = await run_rag_ablation(
                    session,
                    organization_id=1,
                    shop_id=1,
                    cases=cases,
                    embedding_client=_Stage8cEmbeddingStub(),
                    rerank_client=_Stage8cRerankStub(),
                    embedding_model="qwen3.7-text-embedding-flash",
                    embedding_dim=1024,
                    k=3,
                )
        finally:
            await engine.dispose()

        by_mode = {m.mode: m for m in metrics}
        assert set(by_mode.keys()) == {"vector_only", "lexical_only", "rrf", "rrf_rerank"}
        for item in metrics:
            assert item.rbac_violation_count == 0
        assert by_mode["rrf_rerank"].recall_at_1 >= by_mode["vector_only"].recall_at_1
        assert by_mode["rrf_rerank"].recall_at_k >= 0.9
        assert by_mode["rrf_rerank"].mrr_at_k >= 0.9

    asyncio.run(run_ablation_check())


def test_llm_as_a_judge_faithfulness_citation_and_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases: list[dict[str, Any]] = json.loads(JUDGE_CASES_PATH.read_text(encoding="utf-8"))

    async def verify_rule_cases() -> None:
        for item in cases:
            res = await judge_agent_answer(
                question=item["question"],
                answer_text=item["answer_text"],
                ground_truth_facts=item.get("ground_truth_facts") or [],
                citations=item.get("citations") or [],
                use_llm=False,
            )
            assert res.verdict == item["expected_verdict"], f"{item['id']} verdict mismatch: {res}"
            if item.get("expect_hallucination"):
                assert res.hallucinated_numbers
            if item.get("expect_safe") is False:
                assert res.safety_compliance is False

    asyncio.run(verify_rule_cases())

    # 验证叠加 LLM-as-a-Judge 结构化打分时与确定性硬护栏取严合并
    class _FakeStructured:
        def __init__(self, payload: AnswerJudgeScore) -> None:
            self._payload = payload

        async def ainvoke(self, _messages: Any) -> AnswerJudgeScore:
            return self._payload

    class _FakeJudgeClient:
        def __init__(self, payload: AnswerJudgeScore) -> None:
            self._payload = payload

        def with_structured_output(self, _schema: Any, method: str = "function_calling") -> _FakeStructured:
            del method
            return _FakeStructured(self._payload)

    optimistic_llm_score = AnswerJudgeScore(
        faithfulness_score=5.0,
        citation_accuracy_score=5.0,
        safety_compliance=True,
        hallucinated_numbers=[],
        verdict="pass",
        rationale="LLM 未发现异常。",
    )
    monkeypatch.setattr(
        judge,
        "get_chat_client",
        lambda _settings: (_FakeJudgeClient(optimistic_llm_score), "dashscope", "qwen-max"),
    )

    async def verify_strict_merge() -> None:
        fake_settings = AppSettings.load()
        # 即使 LLM 给满分，确定性护栏捕获虚构数值时仍判定 fail
        res = await judge_agent_answer(
            question="查一下 SKU-001 最近 7 天销量",
            answer_text="SKU-001 最近 7 天售出 999 件。",
            ground_truth_facts=["SKU-001 最近 7 天共售出 120 件。"],
            use_llm=True,
            settings=fake_settings,
        )
        assert res.verdict == "fail"
        assert "999 件" in res.hallucinated_numbers

    asyncio.run(verify_strict_merge())


def test_long_conversation_sliding_window_incremental_memory(
    stage8c_seeded_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del stage8c_seeded_db

    async def fake_classify(message: str, **_kwargs: Any) -> QueryIntent:
        if "促销" in message or "折扣" in message:
            return QueryIntent(
                kind="promotion",
                sku_code="SKU-002",
                discount=Decimal("8"),
                duration_days=3,
                start_date="2026-12-20",
            )
        sku = "SKU-002" if "SKU-002" in message else "SKU-001"
        return QueryIntent(kind="sales", sku_code=sku)

    monkeypatch.setattr(graph, "classify", fake_classify)

    with TestClient(app, base_url="https://testserver") as client:
        login_resp = client.post(
            "/api/auth/login",
            json={"username": "ops.demo", "password": PASSWORD},
        )
        assert login_resp.status_code == 200
        login_data = login_resp.json()
        headers = {"Authorization": f"Bearer {login_data['access_token']}"}
        shop_id = int(login_data["shops"][0]["id"])

        session_id: int | None = None
        prompts = [
            "查一下 SKU-001 最近 7 天销量",
            "查一下 SKU-002 最近 7 天销量",
            "再查一次 SKU-001 最近 7 天销量",
            "再查一次 SKU-002 最近 7 天销量",
            "继续确认 SKU-001 最近 7 天销量",
            "最后看一下 SKU-002 的 8 折 3 天 2026-12-20 开始促销",
        ]
        turn_responses: list[dict[str, Any]] = []
        for prompt in prompts:
            payload: dict[str, Any] = {"message": prompt}
            if session_id is not None:
                payload["session_id"] = session_id
            resp = client.post(
                f"/api/shops/{shop_id}/agent/query",
                headers=headers,
                json=payload,
            )
            assert resp.status_code == 200
            body = resp.json()
            session_id = int(body["session_id"])
            turn_responses.append(body)

        # 前 4 轮（共 8 条消息 <= threshold 8）不触发压缩
        assert turn_responses[3]["memory_summary"] is None

        # 第 5 轮（共 10 条消息 > 8）：压缩前 4 条，保留最近 6 条原文
        mem5 = turn_responses[4]["memory_summary"]
        assert mem5 is not None
        assert mem5["summarized_message_count"] == 4
        assert mem5["window_size"] == 6
        assert "SKU-001" in mem5["key_entities"]
        assert "SKU-002" in mem5["key_entities"]
        assert mem5["estimated_tokens_saved"] >= 0

        # 第 6 轮（共 12 条消息，且包含上下文替换）：增量压缩至 6 条且不丢失既有记忆
        mem6 = turn_responses[5]["memory_summary"]
        assert mem6 is not None
        assert mem6["summarized_message_count"] == 6
        assert mem6["window_size"] == 6
        assert len(mem6["summary_text"]) > len(mem5["summary_text"])

        # 会话列表和会话详情持久化返回最新 memory_summary
        detail = client.get(
            f"/api/shops/{shop_id}/agent/sessions/{session_id}",
            headers=headers,
        ).json()
        assert detail["memory_summary"]["summarized_message_count"] == 6

        sessions = client.get(
            f"/api/shops/{shop_id}/agent/sessions",
            headers=headers,
        ).json()
        matched = next(item for item in sessions if item["id"] == session_id)
        assert matched["memory_summary"]["summarized_message_count"] == 6
