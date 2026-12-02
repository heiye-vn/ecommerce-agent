import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph
from app.agent.rag.rerank import RerankOutcome, RerankResultItem
from app.core.db import create_database_engine
from app.main import app
from app.schemas.agent import QueryIntent
from app.services import knowledge as knowledge_service
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import APPROVER_USERNAME, SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage4 import seed_stage4_sandbox
from app.services.seed_stage5a import seed_stage5a_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox
from app.services.seed_stage6 import ADMIN_USERNAME, seed_stage6_sandbox

PASSWORD = "stage9-test-password-123"


def _topic_vector(dim: int) -> list[float]:
    vec = [0.0] * 1024
    vec[dim] = 1.0
    return vec


class _Stage9EmbeddingStub:
    @property
    def model_name(self) -> str:
        return "qwen3.7-text-embedding-flash"

    @property
    def dimensions(self) -> int:
        return 1024

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        return [_topic_vector(0) for _ in texts]

    async def embed_query(self, text: str) -> list[float]:
        return _topic_vector(0)


class _Stage9RerankStub:
    async def rerank(
        self, query: str, documents: list[str] | tuple[str, ...], *, top_n: int
    ) -> RerankOutcome:
        ranked = [RerankResultItem(index=idx, score=0.9) for idx, _doc in enumerate(documents)]
        return RerankOutcome(items=ranked[:top_n], model_name="qwen3.7-text-rerank", degraded=False)


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage9_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-stage9-signing-key-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("SANDBOX_MODE", "true")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "outbox")
    monkeypatch.setattr(knowledge_service, "build_embedding_client", lambda _s: _Stage9EmbeddingStub())
    monkeypatch.setattr(knowledge_service, "build_rerank_client", lambda _s: _Stage9RerankStub())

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
        await seed_stage5b_sandbox(sessions, embedding_client=_Stage9EmbeddingStub())
        async with sessions.begin() as session:
            await seed_stage6_sandbox(session, PASSWORD)
    finally:
        await engine.dispose()


def _login(client: TestClient, username: str) -> dict[str, Any]:
    res = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert res.status_code == 200
    return res.json()


def test_stage9_catalog_detail_profile_edit_and_workspace_search(stage9_client: TestClient) -> None:
    ops = _login(stage9_client, "ops.demo")
    approver = _login(stage9_client, APPROVER_USERNAME)
    primary_shop = next(s for s in ops["shops"] if s["name"] != SECOND_DEMO_SHOP)
    tea_shop = next(s for s in ops["shops"] if s["name"] == SECOND_DEMO_SHOP)

    ops_hdr = {"Authorization": f"Bearer {ops['access_token']}", "Origin": "https://testserver"}
    appr_hdr = {
        "Authorization": f"Bearer {approver['access_token']}",
        "Origin": "https://testserver",
    }

    catalog_res = stage9_client.get(f"/api/shops/{primary_shop['id']}/catalog", headers=ops_hdr)
    assert catalog_res.status_code == 200
    skus = catalog_res.json()
    sku001 = next(item for item in skus if item["sku_code"] == "SKU-001")
    assert sku001["sku_id"] > 0

    detail_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/catalog/{sku001['sku_id']}",
        headers=ops_hdr,
    )
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["sku_code"] == "SKU-001"
    assert isinstance(detail["checks"], list) and len(detail["checks"]) >= 1

    # 非运营角色禁止修改商品基础资料
    forbidden_res = stage9_client.patch(
        f"/api/shops/{primary_shop['id']}/catalog/{sku001['sku_id']}",
        headers=appr_hdr,
        json={
            "product_name": "轻食谷物礼盒 Pro",
            "category": "健康轻食",
            "spec": "600g/盒",
            "status": "active",
        },
    )
    assert forbidden_res.status_code == 403

    # 禁止通过资料维护接口直接篡改价格或库存（extra="forbid"）
    extra_res = stage9_client.patch(
        f"/api/shops/{primary_shop['id']}/catalog/{sku001['sku_id']}",
        headers=ops_hdr,
        json={
            "product_name": "轻食谷物礼盒 Pro",
            "category": "健康轻食",
            "status": "active",
            "current_price": "1.00",
        },
    )
    assert extra_res.status_code == 422

    # 跨店铺访问返回 404
    cross_res = stage9_client.get(
        f"/api/shops/{tea_shop['id']}/catalog/{sku001['sku_id']}",
        headers=ops_hdr,
    )
    assert cross_res.status_code == 404

    # 合法修改资料并记录审计
    patch_res = stage9_client.patch(
        f"/api/shops/{primary_shop['id']}/catalog/{sku001['sku_id']}",
        headers=ops_hdr,
        json={
            "product_name": "轻食谷物礼盒 Pro",
            "category": "健康轻食",
            "spec": "600g/盒",
            "status": "active",
        },
    )
    assert patch_res.status_code == 200
    patched = patch_res.json()
    assert patched["product_name"] == "轻食谷物礼盒 Pro"
    assert patched["spec"] == "600g/盒"

    audit_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/audit-logs?action=catalog.updated",
        headers=ops_hdr,
    )
    assert audit_res.status_code == 200
    assert any(
        log["action"] == "catalog.updated" and log["resource_id"] == sku001["sku_id"]
        for log in audit_res.json()["items"]
    )

    # 全局快捷搜索命中更新后的商品及订单/任务等实体
    search_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/search?q=SKU-001",
        headers=ops_hdr,
    )
    assert search_res.status_code == 200
    search_items = search_res.json()["items"]
    assert any(item["kind"] == "sku" and item["code"] == "SKU-001" for item in search_items)


def test_stage9_promotion_preview_draft_submit_cancel_and_badges(
    stage9_client: TestClient,
) -> None:
    ops = _login(stage9_client, "ops.demo")
    approver = _login(stage9_client, APPROVER_USERNAME)
    primary_shop = next(s for s in ops["shops"] if s["name"] != SECOND_DEMO_SHOP)
    ops_hdr = {"Authorization": f"Bearer {ops['access_token']}", "Origin": "https://testserver"}

    # 实时预检：正常 8 折可提交，超低 1 折提示低于成本
    ok_check = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/preview-check",
        headers=ops_hdr,
        json={"sku_code": "SKU-001", "discount": "8", "start_date": "2026-11-26", "duration_days": 3},
    )
    assert ok_check.status_code == 200
    assert ok_check.json()["eligible"] is True
    assert ok_check.json()["below_cost"] is False

    low_check = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/preview-check",
        headers=ops_hdr,
        json={"sku_code": "SKU-001", "discount": "1", "start_date": "2026-11-26", "duration_days": 3},
    )
    assert low_check.status_code == 200
    assert low_check.json()["below_cost"] is True
    assert len(low_check.json()["risk_warnings"]) >= 1

    # 保存草案 -> 提交审批 -> 核对角标统计
    draft_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/draft",
        headers=ops_hdr,
        json={
            "name": "冬季谷物早鸟草案",
            "sku_code": "SKU-001",
            "discount": "8",
            "start_date": "2026-11-27",
            "duration_days": 3,
        },
    )
    assert draft_res.status_code == 200
    draft = draft_res.json()
    assert draft["status"] == "draft"

    submit_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/{draft['id']}/submit",
        headers={**ops_hdr, "Idempotency-Key": "stage9-draft-submit-01"},
        json={
            "name": "冬季谷物早鸟正式单",
            "sku_code": "SKU-001",
            "discount": "8",
            "start_date": "2026-11-27",
            "duration_days": 3,
        },
    )
    assert submit_res.status_code == 200
    submitted = submit_res.json()
    assert submitted["status"] == "pending_approval"
    assert submitted["approval_id"] > 0

    # 保存第二条草案并作废
    draft2_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/draft",
        headers=ops_hdr,
        json={
            "name": "待作废促销草案",
            "sku_code": "SKU-002",
            "discount": "8.5",
            "start_date": "2026-11-28",
            "duration_days": 2,
        },
    )
    assert draft2_res.status_code == 200
    draft2_id = draft2_res.json()["id"]

    cancel_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions/{draft2_id}/cancel",
        headers=ops_hdr,
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    # 审批员重新登录应看到待审角标 >= 1，且沙箱低库存通知 >= 1
    approver_relogin = _login(stage9_client, approver["user"]["username"])
    shop_access = next(s for s in approver_relogin["shops"] if s["id"] == primary_shop["id"])
    assert shop_access["pending_approvals"] >= 1
    assert shop_access["unread_notifications"] >= 1


def test_stage9_inventory_days_low_stock_notification_orders_analytics_jobs_calls_and_permissions(
    stage9_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stub_classify(_message: str) -> QueryIntent:
        return QueryIntent(
            kind="sales",
            sku_code="SKU-001",
        )

    monkeypatch.setattr(graph, "classify", stub_classify)

    ops = _login(stage9_client, "ops.demo")
    admin = _login(stage9_client, ADMIN_USERNAME)
    primary_shop = next(s for s in ops["shops"] if s["name"] != SECOND_DEMO_SHOP)
    ops_hdr = {"Authorization": f"Bearer {ops['access_token']}", "Origin": "https://testserver"}
    admin_hdr = {"Authorization": f"Bearer {admin['access_token']}", "Origin": "https://testserver"}

    # 1) 库存流水时间窗口 + 扣减在售 SKU 至低于预警线自动写入 inventory 通知
    moves_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/inventory/movements?days=7",
        headers=ops_hdr,
    )
    assert moves_res.status_code == 200

    inv_res = stage9_client.get(f"/api/shops/{primary_shop['id']}/inventory", headers=ops_hdr)
    assert inv_res.status_code == 200
    sku001_snap = next(item for item in inv_res.json()["items"] if item["sku_code"] == "SKU-001")
    deduct_qty = max(1, (sku001_snap["available_qty"] or 300) - 20)
    mutate_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/inventory/SKU-001/movements",
        headers={**ops_hdr, "Idempotency-Key": "stage9-low-stock-trigger-01"},
        json={
            "movement_type": "reserve",
            "quantity": deduct_qty,
            "reference_id": "REF-STAGE9-LOW",
            "note": "Stage9 压测低库存告警通知",
        },
    )
    assert mutate_res.status_code == 200
    assert mutate_res.json()["snapshot"]["low_stock"] is True

    notif_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/notifications",
        headers=ops_hdr,
    )
    assert notif_res.status_code == 200
    assert any(
        n["category"] == "inventory" and "SKU-001" in n["title"]
        for n in notif_res.json()["items"]
    )

    # 2) 订单列表 aftersales_status + 订单详情 events 时间线
    orders_res = stage9_client.get(f"/api/shops/{primary_shop['id']}/orders", headers=ops_hdr)
    assert orders_res.status_code == 200
    orders = orders_res.json()
    assert len(orders) >= 1
    assert "aftersales_status" in orders[0]

    order_detail_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/orders/{orders[0]['id']}",
        headers=ops_hdr,
    )
    assert order_detail_res.status_code == 200
    assert len(order_detail_res.json()["events"]) >= 1

    # 3) 库存周转日均可用库存
    turnover_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/analytics/inventory-turnover?days=7",
        headers=ops_hdr,
    )
    assert turnover_res.status_code == 200
    turnover = turnover_res.json()
    assert "total_avg_daily_available_qty" in turnover
    assert "avg_daily_available_qty" in turnover["items"][0]

    # 4) Agent 调用 + 平铺单次调用列表与详情
    agent_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/agent/query",
        headers=ops_hdr,
        json={"message": "SKU-001 最近 7 天卖了多少件"},
    )
    assert agent_res.status_code == 200

    flat_calls_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/agent/calls",
        headers=ops_hdr,
    )
    assert flat_calls_res.status_code == 200
    flat_calls = flat_calls_res.json()["items"]
    assert len(flat_calls) >= 1
    call_detail_res = stage9_client.get(
        f"/api/shops/{primary_shop['id']}/agent/calls/{flat_calls[0]['call_id']}",
        headers=ops_hdr,
    )
    assert call_detail_res.status_code == 200
    call_detail = call_detail_res.json()
    assert len(call_detail["impact_steps"]) >= 1
    assert bool(call_detail["advice"])

    # 5) 批准一条审批以生成调度任务，验证 current_stage、状态差异/工具调用/人工处理意见 POST /notes
    approver = _login(stage9_client, APPROVER_USERNAME)
    appr_hdr = {"Authorization": f"Bearer {approver['access_token']}", "Origin": "https://testserver"}
    promo_sku = next(
        item["sku_code"]
        for item in inv_res.json()["items"]
        if item["status"] == "active"
        and (item["available_qty"] or 0) >= 100
        and item["sku_code"] != "SKU-001"
    )
    promo_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/promotions",
        headers={**ops_hdr, "Idempotency-Key": "stage9-job-create-01"},
        json={
            "name": "任务验证满减活动",
            "sku_code": promo_sku,
            "discount": "8.5",
            "start_date": "2026-12-05",
            "duration_days": 2,
        },
    )
    assert promo_res.status_code == 200
    approval_id = promo_res.json()["approval_id"]
    approve_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/approvals/{approval_id}/approve",
        headers=appr_hdr,
        json={"comment": "批准生成调度任务"},
    )
    assert approve_res.status_code == 200

    jobs_res = stage9_client.get(f"/api/shops/{primary_shop['id']}/jobs", headers=ops_hdr)
    assert jobs_res.status_code == 200
    jobs = jobs_res.json()
    assert len(jobs) >= 1
    job_id = jobs[0]["id"]
    assert bool(jobs[0]["current_stage"])
    note_res = stage9_client.post(
        f"/api/shops/{primary_shop['id']}/jobs/{job_id}/notes",
        headers=ops_hdr,
        json={"note": "运营已核查该调度记录并留存 Stage9 追踪意见"},
    )
    assert note_res.status_code == 200
    job_detail = note_res.json()
    assert len(job_detail["manual_notes"]) >= 1
    assert "manual_notes" in job_detail
    assert "state_diff" in job_detail
    assert "tool_calls" in job_detail

    # 6) 权限组织/店铺编码与成员更新前后对比反馈
    org_shops_res = stage9_client.get("/api/org/shops", headers=admin_hdr)
    assert org_shops_res.status_code == 200
    org_shops = org_shops_res.json()
    assert org_shops["organization_code"].startswith("ORG-")
    assert org_shops["items"][0]["shop_code"].startswith("SHOP-")

    members_res = stage9_client.get("/api/org/members", headers=admin_hdr)
    assert members_res.status_code == 200
    target_member = next(m for m in members_res.json()["items"] if m["username"] == "ops.demo")
    update_member_res = stage9_client.patch(
        f"/api/org/members/{target_member['user_id']}",
        headers=admin_hdr,
        json={"name": "沙箱主运营"},
    )
    assert update_member_res.status_code == 200
    updated_member = update_member_res.json()
    assert updated_member["last_audit_id"] is not None
    assert updated_member["last_change_before"] is not None
    assert updated_member["last_change_after"] is not None
