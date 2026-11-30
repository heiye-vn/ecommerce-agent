import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.core.clock import BusinessClock
from app.core.db import create_database_engine
from app.main import app
from app.models import Job, OutboxEvent
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.jobs import execute_job_in_transaction
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import APPROVER_USERNAME, SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox
from app.services.seed_stage6 import ADMIN_USERNAME, seed_stage6_sandbox
from app.workers.consumer import handle_incoming_message
from app.workers.scheduler import scan_due_promotions

PASSWORD = "stage6b-test-password-123"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _Stage6EmbeddingStub:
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


class _Stage6RerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        ranked = [
            RerankResultItem(index=idx, score=0.98 if "§4.3" in doc and "售价" in query else 0.3)
            for idx, doc in enumerate(documents)
        ]
        ranked.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


class _FakeIncomingMessage:
    def __init__(self, body: bytes, message_id: str) -> None:
        self.body = body
        self.message_id = message_id
        self.acked = False
        self.rejected = False
        self.nacked = False

    async def ack(self) -> None:
        self.acked = True

    async def reject(self, *, requeue: bool = False) -> None:
        self.rejected = True

    async def nack(self, *, requeue: bool = False) -> None:
        self.nacked = True


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage6b_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("SANDBOX_MODE", "true")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "outbox")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _Stage6EmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _Stage6RerankStub())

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
        await seed_stage5b_sandbox(sessions, embedding_client=_Stage6EmbeddingStub())
        async with sessions.begin() as session:
            await seed_stage6_sandbox(session, PASSWORD)
    finally:
        await engine.dispose()


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, Any]:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()


async def _drain_pending_outbox_with_consumer(database_url: str) -> list[str]:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    clock = BusinessClock()
    outcomes: list[str] = []
    try:
        while True:
            async with sessions.begin() as session:
                events = list(
                    (
                        await session.scalars(
                            select(OutboxEvent)
                            .where(OutboxEvent.status == "pending")
                            .order_by(OutboxEvent.id.asc())
                        )
                    ).all()
                )
                if not events:
                    break
                for event in events:
                    event.status = "published"
                    event.published_at = datetime.now(UTC)
            for event in events:
                msg = _FakeIncomingMessage(
                    json.dumps(event.payload, ensure_ascii=False).encode("utf-8"),
                    event.event_id,
                )
                outcome = await handle_incoming_message(
                    msg,  # type: ignore[arg-type]
                    sessions,
                    clock,
                    backoff_base_seconds=0,
                )
                outcomes.append(outcome)
        return outcomes
    finally:
        await engine.dispose()


async def _run_scheduler_and_jobs(database_url: str) -> int:
    engine = create_database_engine(database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    clock = BusinessClock()
    try:
        enqueued = await scan_due_promotions(sessions, clock)
        async with sessions() as session:
            pending_ids = list(
                (
                    await session.scalars(
                        select(Job.id).where(Job.status == "pending").order_by(Job.id.asc())
                    )
                ).all()
            )
        for jid in pending_ids:
            async with sessions.begin() as session:
                await execute_job_in_transaction(session, job_id=jid, clock=clock)
        return enqueued
    finally:
        await engine.dispose()


def test_stage6b_admin_boundaries_and_member_permissions(stage6b_client: TestClient) -> None:
    admin = _login(stage6b_client, ADMIN_USERNAME)
    assert admin["is_org_admin"] is True
    assert admin["sandbox_mode"] is True
    assert admin["business_date"] == "2026-11-21"

    ops = _login(stage6b_client, "ops.demo")
    assert ops["is_org_admin"] is False
    approver = _login(stage6b_client, APPROVER_USERNAME)
    assert approver["is_org_admin"] is False

    # 非管理员调用沙箱或成员权限接口一律 403
    for token in (ops["access_token"], approver["access_token"]):
        hdr = {"Authorization": f"Bearer {token}"}
        assert stage6b_client.get("/api/sandbox/status", headers=hdr).status_code == 403
        assert (
            stage6b_client.post(
                "/api/sandbox/clock",
                headers=hdr,
                json={"action": "advance", "advance_days": 1},
            ).status_code
            == 403
        )
        assert stage6b_client.get("/api/org/members", headers=hdr).status_code == 403
        assert (
            stage6b_client.post(
                "/api/org/members",
                headers=hdr,
                json={
                    "username": "evil.user",
                    "name": "越权用户",
                    "password": "password1234",
                    "role": "operator",
                    "scope_type": "org",
                    "shop_ids": [],
                },
            ).status_code
            == 403
        )

    admin_hdr = {"Authorization": f"Bearer {admin['access_token']}"}
    shops_res = stage6b_client.get("/api/org/shops", headers=admin_hdr)
    assert shops_res.status_code == 200
    shops_data = shops_res.json()
    assert len(shops_data["items"]) == 2
    primary_shop = next(s for s in shops_data["items"] if s["name"] != SECOND_DEMO_SHOP)

    # 新增成员、调整店铺范围、停用并验证最后一名管理员受保护
    created_res = stage6b_client.post(
        "/api/org/members",
        headers=admin_hdr,
        json={
            "username": "ops.li",
            "name": "李客服",
            "password": "member-password-123",
            "role": "operator",
            "scope_type": "shops",
            "shop_ids": [primary_shop["id"]],
        },
    )
    assert created_res.status_code == 200
    created_member = created_res.json()
    assert created_member["primary_role"] == "operator"
    assert created_member["shop_ids"] == [primary_shop["id"]]

    updated_res = stage6b_client.patch(
        f"/api/org/members/{created_member['user_id']}",
        headers=admin_hdr,
        json={"status": "disabled"},
    )
    assert updated_res.status_code == 200
    assert updated_res.json()["status"] == "disabled"

    # 停用最后一名组织管理员必须被 409 拒绝
    protect_res = stage6b_client.patch(
        f"/api/org/members/{admin['user']['id']}",
        headers=admin_hdr,
        json={"status": "disabled"},
    )
    assert protect_res.status_code == 409
    assert protect_res.json()["code"] == "LAST_ORG_ADMIN_PROTECTED"


def test_stage6b_dynamic_clock_fault_injection_and_trace_observability(
    stage6b_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stub_classify(message: str) -> QueryIntent:
        if "确认" in message:
            return QueryIntent(kind="confirm_plan")
        return QueryIntent(
            kind="promotion",
            sku_code="SKU-001",
            discount=8,
            duration_days=3,
            start_date="11 月 22 日",
        )

    monkeypatch.setattr(graph, "classify", stub_classify)

    admin = _login(stage6b_client, ADMIN_USERNAME)
    ops = _login(stage6b_client, "ops.demo")
    approver = _login(stage6b_client, APPROVER_USERNAME)
    shop_id = next(s["id"] for s in ops["shops"] if s["name"] != SECOND_DEMO_SHOP)

    admin_hdr = {"Authorization": f"Bearer {admin['access_token']}"}
    trace_id = "tr-stage6b-e2e001"
    ops_hdr = {"Authorization": f"Bearer {ops['access_token']}", "X-Trace-Id": trace_id}
    app_hdr = {"Authorization": f"Bearer {approver['access_token']}", "X-Trace-Id": trace_id}

    # 1. 带 trace_id 发起 Agent 预览 -> 确认提交 -> 审批通过 -> 注入 Worker 暂态故障 3 次进 DLQ -> 重试恢复
    preview_res = stage6b_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=ops_hdr,
        json={"message": "给 SKU-001 做 8 折、持续 3 天的促销，11 月 22 日开始"},
    )
    assert preview_res.status_code == 200
    assert preview_res.headers["x-trace-id"] == trace_id
    session_id = preview_res.json()["session_id"]

    confirm_res = stage6b_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=ops_hdr,
        json={"message": "确认刚才的方案", "session_id": session_id},
    )
    assert confirm_res.status_code == 200
    submission = confirm_res.json()["submission"]
    promo_id = submission["promotion_id"]
    approval_id = submission["approval_id"]

    # 先创建一条针对 promotion 资源的 worker_transient_error（连续命中 3 次）
    fault_res = stage6b_client.post(
        "/api/sandbox/faults",
        headers=admin_hdr,
        json={
            "scenario": "worker_transient_error",
            "shop_id": shop_id,
            "target_resource_type": "promotion",
            "remaining_hits": 3,
        },
    )
    assert fault_res.status_code == 200

    approve_res = stage6b_client.post(
        f"/api/shops/{shop_id}/approvals/{approval_id}/approve",
        headers=app_hdr,
        json={"comment": "阶段 6B 全链路验证通过"},
    )
    assert approve_res.status_code == 200

    # Outbox + Consumer 连续 3 次命中暂态故障 -> 进入 dead_lettered
    outcomes = asyncio.run(_drain_pending_outbox_with_consumer(database_url))
    assert outcomes == ["retrying", "retrying", "dead_lettered"]

    jobs_res = stage6b_client.get(f"/api/shops/{shop_id}/jobs?tab=needs_attention", headers=ops_hdr)
    assert jobs_res.status_code == 200
    dlq_job = jobs_res.json()[0]
    assert dlq_job["status"] == "dead_lettered"

    # 人工重试并再次消费 -> 排期成功
    retry_res = stage6b_client.post(
        f"/api/shops/{shop_id}/jobs/{dlq_job['id']}/retry",
        headers=ops_hdr,
    )
    assert retry_res.status_code == 200
    recovery_outcomes = asyncio.run(_drain_pending_outbox_with_consumer(database_url))
    assert recovery_outcomes == ["scheduled"]

    promo_detail = stage6b_client.get(f"/api/shops/{shop_id}/promotions/{promo_id}", headers=ops_hdr)
    assert promo_detail.status_code == 200
    assert promo_detail.json()["status"] == "scheduled"

    # 2. 验证同一 trace_id 串联了 Agent 调用轨迹与业务审计日志
    agent_traces = stage6b_client.get(
        f"/api/shops/{shop_id}/agent/traces?trace_id={trace_id}",
        headers=ops_hdr,
    )
    assert agent_traces.status_code == 200
    assert len(agent_traces.json()["items"]) == 2

    audit_logs = stage6b_client.get(
        f"/api/shops/{shop_id}/audit-logs?trace_id={trace_id}",
        headers=ops_hdr,
    )
    assert audit_logs.status_code == 200
    audit_actions = {item["action"] for item in audit_logs.json()["items"]}
    assert "promotion.submitted" in audit_actions
    assert "approval.approved" in audit_actions
    assert "promotion.scheduled" in audit_actions

    # 3. 推进沙箱动态业务日期至 2026-11-22 -> Scheduler 自动激活促销 -> 推进至 2026-11-25 自动结束 -> 重置基准日
    c1 = stage6b_client.post(
        "/api/sandbox/clock",
        headers=admin_hdr,
        json={"action": "advance", "advance_days": 1},
    )
    assert c1.status_code == 200
    assert c1.json()["business_date"] == "2026-11-22"
    assert asyncio.run(_run_scheduler_and_jobs(database_url)) == 1
    active_promo = stage6b_client.get(
        f"/api/shops/{shop_id}/promotions/{promo_id}", headers=ops_hdr
    ).json()
    assert active_promo["status"] == "active"

    c2 = stage6b_client.post(
        "/api/sandbox/clock",
        headers=admin_hdr,
        json={"action": "set", "business_date": "2026-11-25"},
    )
    assert c2.status_code == 200
    assert asyncio.run(_run_scheduler_and_jobs(database_url)) == 1
    completed_promo = stage6b_client.get(
        f"/api/shops/{shop_id}/promotions/{promo_id}", headers=ops_hdr
    ).json()
    assert completed_promo["status"] == "completed"

    c_reset = stage6b_client.post(
        "/api/sandbox/clock",
        headers=admin_hdr,
        json={"action": "reset"},
    )
    assert c_reset.status_code == 200
    assert c_reset.json()["business_date"] == "2026-11-21"

    # 4. 注入 rerank_timeout（1 次）触发知识库精排降级，第 2 次自动恢复
    rerank_fault = stage6b_client.post(
        "/api/sandbox/faults",
        headers=admin_hdr,
        json={"scenario": "rerank_timeout", "shop_id": shop_id, "remaining_hits": 1},
    )
    assert rerank_fault.status_code == 200

    q1 = stage6b_client.post(
        f"/api/shops/{shop_id}/knowledge/search",
        headers=ops_hdr,
        json={"query": "售价变了还能排期吗？"},
    )
    assert q1.status_code == 200
    assert q1.json()["rerank_degraded"] is True

    q2 = stage6b_client.post(
        f"/api/shops/{shop_id}/knowledge/search",
        headers=ops_hdr,
        json={"query": "售价变了还能排期吗？"},
    )
    assert q2.status_code == 200
    assert q2.json()["rerank_degraded"] is False
