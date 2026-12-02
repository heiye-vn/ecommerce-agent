import asyncio
import logging
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph
from app.agent.checkpointer import PostgresCheckpointSaver
from app.core.db import create_database_engine, create_session_factory
from app.main import app
from app.models import LangGraphCheckpoint, LangGraphCheckpointWrite
from app.schemas.agent import AgentAnswer, QueryIntent, SkuSales
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import APPROVER_USERNAME, seed_stage2_sandbox

PASSWORD = "stage8a-hitl-test-pw-123"


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage8a_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "inline")

    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.upgrade(cfg, "head")

    async def seed_all() -> None:
        engine = create_database_engine(database_url)
        factory = create_session_factory(engine)
        async with factory.begin() as session:
            await seed_demo_operator(session, PASSWORD)
        async with factory.begin() as session:
            await seed_catalog(session)
        async with factory.begin() as session:
            await seed_stage2_sandbox(session, PASSWORD)
        await engine.dispose()

    try:
        asyncio.run(seed_all())
        with TestClient(app, base_url="https://testserver") as client:
            yield client
    finally:
        command.downgrade(cfg, "base")


def _login(client: TestClient, username: str) -> tuple[dict[str, str], int]:
    resp = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    shop_id = int(body["shops"][0]["id"])
    return headers, shop_id


def test_postgres_checkpoint_saver_contract_and_allowlist(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    command.upgrade(cfg, "head")

    async def run_contract() -> None:
        engine = create_database_engine(database_url)
        factory = create_session_factory(engine)
        saver = PostgresCheckpointSaver(factory)

        answer = AgentAnswer(
            kind="sales",
            message="SKU-001 售出 18 件",
            tool_calls=1,
            sales=SkuSales(
                sku_code="SKU-001",
                units_sold=18,
                paid_orders=6,
                start_date=date(2026, 11, 14),
                end_date=date(2026, 11, 21),
                timezone="Asia/Shanghai",
            ),
        )
        cfg1: Any = {"configurable": {"thread_id": "contract-temp-1", "checkpoint_ns": ""}}
        cp1: Any = {
            "v": 4,
            "id": "cp-0001",
            "ts": "2026-12-01T00:00:00+00:00",
            "channel_values": {"answer": answer, "count": 1},
            "channel_versions": {"answer": saver.get_next_version(None, None)},
            "versions_seen": {},
        }
        saved1 = await saver.aput(cfg1, cp1, {"source": "loop", "step": 1}, {})
        await saver.aput_writes(
            saved1,
            [("__interrupt__", ("wait",)), ("answer", answer)],
            task_id="task-a",
        )
        # 负索引专用通道支持重复 upsert 更新
        await saver.aput_writes(
            saved1,
            [("__interrupt__", ("wait-v2",))],
            task_id="task-a",
        )

        cfg2: Any = {
            "configurable": {
                "thread_id": "contract-temp-1",
                "checkpoint_ns": "",
                "checkpoint_id": "cp-0001",
            }
        }
        cp2: Any = {
            "v": 4,
            "id": "cp-0002",
            "ts": "2026-12-01T00:01:00+00:00",
            "channel_values": {"answer": answer, "count": 2},
            "channel_versions": {"answer": saver.get_next_version("00000000000000000000000000000001.1", None)},
            "versions_seen": {},
        }
        await saver.aput(cfg2, cp2, {"source": "loop", "step": 2}, {})
        await saver.arename_thread("contract-temp-1", "contract-final-1")

        latest = await saver.aget_tuple({"configurable": {"thread_id": "contract-final-1"}})
        assert latest is not None
        assert latest.checkpoint["id"] == "cp-0002"
        assert latest.parent_config is not None
        assert latest.parent_config["configurable"]["checkpoint_id"] == "cp-0001"
        assert latest.checkpoint["channel_values"]["answer"].sales.units_sold == 18

        first = await saver.aget_tuple(
            {"configurable": {"thread_id": "contract-final-1", "checkpoint_id": "cp-0001"}}
        )
        assert first is not None
        assert first.pending_writes is not None
        assert len(first.pending_writes) == 2
        assert first.pending_writes[0][1] == "__interrupt__"
        assert first.pending_writes[0][2] == ["wait-v2"]

        listed_all = [item async for item in saver.alist({"configurable": {"thread_id": "contract-final-1"}})]
        assert [item.checkpoint["id"] for item in listed_all] == ["cp-0002", "cp-0001"]

        listed_before = [
            item
            async for item in saver.alist(
                {"configurable": {"thread_id": "contract-final-1"}},
                before={"configurable": {"checkpoint_id": "cp-0002"}},
                limit=1,
            )
        ]
        assert [item.checkpoint["id"] for item in listed_before] == ["cp-0001"]

        await saver.adelete_thread("contract-final-1")
        assert await saver.aget_tuple({"configurable": {"thread_id": "contract-final-1"}}) is None
        await engine.dispose()

    try:
        with caplog.at_level(logging.WARNING):
            asyncio.run(run_contract())
    finally:
        command.downgrade(cfg, "base")

    assert "unregistered type" not in caplog.text.lower()


def test_hitl_approve_resumes_and_appends_to_session(
    stage8a_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops_headers, shop_id = _login(stage8a_client, "ops.demo")

    async def fake_classify(message: str, **_kwargs: Any) -> QueryIntent:
        return QueryIntent(
            kind="promotion",
            sku_code="SKU-001",
            discount=Decimal("8"),
            duration_days=3,
            start_date="2026-11-26",
        )

    monkeypatch.setattr(graph, "classify", fake_classify)

    # 1. 对话生成促销预览并持久化主图 Checkpoint
    preview_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=ops_headers,
        json={"message": "给 SKU-001 创建一个 8 折、持续 3 天、11 月 26 日开始的促销"},
    )
    assert preview_resp.status_code == 200
    preview_body = preview_resp.json()
    assert preview_body["kind"] == "promotion_preview"
    session_id = preview_body["session_id"]
    assert session_id is not None

    # 2. 对话确认送审 -> 启动 HITL interrupt() 工作流
    confirm_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=ops_headers,
        json={"message": "确认刚才的方案", "session_id": session_id},
    )
    assert confirm_resp.status_code == 200
    confirm_body = confirm_resp.json()
    assert confirm_body["kind"] == "promotion_submitted"
    assert confirm_body["workflow_status"] == "interrupted"
    assert confirm_body["workflow_thread_id"] is not None
    approval_id = confirm_body["submission"]["approval_id"]
    approval_no = confirm_body["submission"]["approval_no"]

    # 3. 查询 State History 接口，应包含主图历史 + 处于 interrupt 的审批工作流
    cp_before = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints",
        headers=ops_headers,
    )
    assert cp_before.status_code == 200
    cp_before_data = cp_before.json()
    assert cp_before_data["main_thread_id"] == f"shop-{shop_id}-session-{session_id}"
    assert len(cp_before_data["main_history"]) >= 4
    assert len(cp_before_data["approval_workflows"]) == 1
    wf_trace = cp_before_data["approval_workflows"][0]
    assert wf_trace["approval_no"] == approval_no
    assert wf_trace["status"] == "interrupted"
    assert any(step["interrupted"] for step in wf_trace["history"])

    # 4. 审批员登录并在审批中心通过审批（跨角色校验保留，不可自审）
    approver_headers, _ = _login(stage8a_client, APPROVER_USERNAME)
    self_approve = stage8a_client.post(
        f"/api/shops/{shop_id}/approvals/{approval_id}/approve",
        headers=ops_headers,
        json={"comment": "尝试自审"},
    )
    assert self_approve.status_code == 403

    approve_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/approvals/{approval_id}/approve",
        headers=approver_headers,
        json={"comment": "毛利可控，同意排期上线"},
    )
    assert approve_resp.status_code == 200
    approve_body = approve_resp.json()
    assert approve_body["resumed_session_id"] == session_id
    assert approve_body["resumed_workflow_status"] == "resumed_approved"

    # 5. 运营查看原会话：应已自动追加 approval_resumed 消息，且审批员无权越权读别人会话 checkpoints
    denied_cp = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints",
        headers=approver_headers,
    )
    assert denied_cp.status_code == 403

    detail_resp = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}",
        headers=ops_headers,
    )
    assert detail_resp.status_code == 200
    detail_data = detail_resp.json()
    assert detail_data["interrupted_workflows"] == 0
    last_msg = detail_data["messages"][-1]
    assert last_msg["role"] == "assistant"
    assert last_msg["answer"]["kind"] == "approval_resumed"
    assert last_msg["answer"]["approval_resolution"]["decision"] == "approved"
    assert last_msg["answer"]["approval_resolution"]["approval_no"] == approval_no
    assert last_msg["answer"]["approval_resolution"]["decision_comment"] == "毛利可控，同意排期上线"

    # 6. 再查 /checkpoints 验证已进入 resumed_approved 且 State History 新增恢复节点步骤
    cp_after = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints",
        headers=ops_headers,
    )
    assert cp_after.status_code == 200
    wf_after = cp_after.json()["approval_workflows"][0]
    assert wf_after["status"] == "resumed_approved"
    assert wf_after["resumed_message_id"] == last_msg["id"]
    assert len(wf_after["history"]) > len(wf_trace["history"])
    assert any("finalize_after_decision" in step["writes_keys"] for step in wf_after["history"])


def test_hitl_card_submit_reject_cancel_and_delete_cleanup(
    stage8a_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ops_headers, shop_id = _login(stage8a_client, "ops.demo")
    approver_headers, _ = _login(stage8a_client, APPROVER_USERNAME)

    async def fake_classify(message: str, **_kwargs: Any) -> QueryIntent:
        return QueryIntent(
            kind="price_change",
            sku_code="SKU-001",
            target_price=Decimal("189.00"),
            price_change_reason="冬季例行调价",
        )

    monkeypatch.setattr(graph, "classify", fake_classify)

    # 1. 先产生一个调价预览会话
    preview_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/agent/query",
        headers=ops_headers,
        json={"message": "把 SKU-001 调价到 189 元，原因冬季例行调价"},
    )
    assert preview_resp.status_code == 200
    preview_data = preview_resp.json()
    assert preview_data["kind"] == "price_change_preview"
    session_id = preview_data["session_id"]
    plan_key = preview_data["price_change"]["plan_key"]

    # 2. 通过休息接口卡片按钮提交（带 agent-session-... 幂等键），应自动启动 interrupt 工作流
    submit_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/price-changes",
        headers={
            **ops_headers,
            "Idempotency-Key": f"agent-session-{session_id}-price-{plan_key}",
        },
        json={"sku_code": "SKU-001", "new_price": "189.00", "reason": "冬季例行调价"},
    )
    assert submit_resp.status_code == 200
    approval_id = submit_resp.json()["approval_id"]

    # 会话列表应显示 interrupted_workflows == 1
    sessions_resp = stage8a_client.get(f"/api/shops/{shop_id}/agent/sessions", headers=ops_headers)
    assert sessions_resp.status_code == 200
    matched_summary = next(item for item in sessions_resp.json() if item["id"] == session_id)
    assert matched_summary["interrupted_workflows"] == 1

    # 3. 审批员驳回 -> 自动恢复工作流并将驳回说明回写会话
    reject_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/approvals/{approval_id}/reject",
        headers=approver_headers,
        json={"comment": "调价幅度暂需补充竞品调研依据"},
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["resumed_session_id"] == session_id
    assert reject_resp.json()["resumed_workflow_status"] == "resumed_rejected"

    detail_after_reject = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}",
        headers=ops_headers,
    ).json()
    assert detail_after_reject["interrupted_workflows"] == 0
    assert detail_after_reject["messages"][-1]["answer"]["approval_resolution"]["decision"] == "rejected"
    assert "调价幅度暂需补充竞品调研依据" in detail_after_reject["messages"][-1]["content"]

    # 4. 另起一条调价申请后直接撤回 -> workflow 状态变为 cancelled
    submit2_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/price-changes",
        headers={
            **ops_headers,
            "Idempotency-Key": f"agent-session-{session_id}-price-cancelcheck01",
        },
        json={"sku_code": "SKU-001", "new_price": "195.00", "reason": "二次测试撤回"},
    )
    assert submit2_resp.status_code == 200
    request2_id = submit2_resp.json()["request_id"]
    cancel_resp = stage8a_client.post(
        f"/api/shops/{shop_id}/price-changes/{request2_id}/cancel",
        headers=ops_headers,
    )
    assert cancel_resp.status_code == 200

    cp_cancelled = stage8a_client.get(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}/checkpoints",
        headers=ops_headers,
    ).json()
    statuses = {wf["approval_id"]: wf["status"] for wf in cp_cancelled["approval_workflows"]}
    assert statuses[submit2_resp.json()["approval_id"]] == "cancelled"
    wf_threads = [wf["thread_id"] for wf in cp_cancelled["approval_workflows"]]
    main_thread = cp_cancelled["main_thread_id"]

    # 5. 删除会话，验证关联 checkpoints 与 writes 全部同步清空
    del_resp = stage8a_client.delete(
        f"/api/shops/{shop_id}/agent/sessions/{session_id}",
        headers=ops_headers,
    )
    assert del_resp.status_code == 200

    async def count_remaining_checkpoints() -> tuple[int, int]:
        engine = create_database_engine(database_url)
        factory = create_session_factory(engine)
        all_threads = [main_thread, *wf_threads]
        async with factory() as session:
            cp_cnt = int(
                (
                    await session.scalar(
                        select(func.count(LangGraphCheckpoint.id)).where(
                            LangGraphCheckpoint.thread_id.in_(all_threads)
                        )
                    )
                )
                or 0
            )
            wr_cnt = int(
                (
                    await session.scalar(
                        select(func.count(LangGraphCheckpointWrite.id)).where(
                            LangGraphCheckpointWrite.thread_id.in_(all_threads)
                        )
                    )
                )
                or 0
            )
        await engine.dispose()
        return cp_cnt, wr_cnt

    assert asyncio.run(count_remaining_checkpoints()) == (0, 0)
