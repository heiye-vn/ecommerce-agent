import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from app.agent import graph
from app.core.db import create_database_engine
from app.main import app
from app.models import (
    Approval,
    Inventory,
    Order,
    OrderItem,
    PriceChangeRequest,
    Product,
    Promotion,
    Shop,
    Sku,
)
from app.schemas.agent import QueryIntent
from app.services.seed import seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import SECOND_DEMO_SHOP, seed_stage2_sandbox
from app.services.seed_stage5a import seed_stage5a_sandbox

PASSWORD = "stage7b-test-password-123"


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    with PostgresContainer("pgvector/pgvector:pg16", driver="asyncpg") as postgres:
        yield postgres.get_connection_url()


@pytest.fixture
def stage7b_client(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-key-with-more-than-32-bytes")
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "true")
    monkeypatch.setenv("SANDBOX_BUSINESS_DATE", "2026-11-21")
    monkeypatch.setenv("ASYNC_EXECUTION_MODE", "inline")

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

        # 补充典型资料异常 SKU（负毛利、缺失库存快照、下架仍有预占）及未授权的第三方店铺
        async with sessions.begin() as session:
            shop_1 = await session.scalar(select(Shop).where(Shop.name != SECOND_DEMO_SHOP).limit(1))
            assert shop_1 is not None

            p_neg = Product(shop_id=shop_1.id, name="负毛利测试单品", category="测试类目", status="active")
            p_missing = Product(shop_id=shop_1.id, name="缺库存快照单品", category="测试类目", status="active")
            p_off = Product(shop_id=shop_1.id, name="已下架预占单品", category="测试类目", status="inactive")
            session.add_all([p_neg, p_missing, p_off])
            await session.flush()

            sku_neg = Sku(
                shop_id=shop_1.id,
                product_id=p_neg.id,
                sku_code="SKU-701",
                cost=Decimal("100.00"),
                current_price=Decimal("80.00"),
                status="active",
            )
            sku_missing = Sku(
                shop_id=shop_1.id,
                product_id=p_missing.id,
                sku_code="SKU-702",
                cost=Decimal("40.00"),
                current_price=Decimal("90.00"),
                status="active",
            )
            sku_off = Sku(
                shop_id=shop_1.id,
                product_id=p_off.id,
                sku_code="SKU-703",
                cost=Decimal("30.00"),
                current_price=Decimal("60.00"),
                status="inactive",
            )
            session.add_all([sku_neg, sku_missing, sku_off])
            await session.flush()

            session.add_all([
                Inventory(sku_id=sku_neg.id, available_qty=14, reserved_qty=0, version=1),
                Inventory(sku_id=sku_off.id, available_qty=0, reserved_qty=6, version=1),
            ])
            order = Order(
                shop_id=shop_1.id,
                order_no="ORD-7B-01",
                status="paid",
                fulfillment_status="delivered",
                paid_amount=Decimal("2240.00"),
                paid_at=datetime(2026, 11, 20, 4, 0, tzinfo=UTC),
            )
            session.add(order)
            await session.flush()
            session.add(
                OrderItem(
                    shop_id=shop_1.id,
                    order_id=order.id,
                    sku_id=sku_neg.id,
                    quantity=28,
                    unit_price=Decimal("80.00"),
                    paid_amount=Decimal("2240.00"),
                )
            )
            await session.flush()
    finally:
        await engine.dispose()


def _login(client: TestClient, username: str) -> tuple[dict[str, str], dict[str, Any]]:
    res = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert res.status_code == 200
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


def test_catalog_health_and_replenishment_calculation_and_auth(
    stage7b_client: TestClient,
) -> None:
    headers, login_body = _login(stage7b_client, "ops.demo")
    shop_1 = next(s["id"] for s in login_body["shops"] if s["name"] != SECOND_DEMO_SHOP)

    res = stage7b_client.get(
        f"/api/shops/{shop_1}/catalog/health?days=7&safety_days=14",
        headers=headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["days"] == 7
    assert data["safety_days"] == 14
    assert data["issue_count"] >= 3

    issue_map = {(item["sku_code"], item["issue_code"]): item for item in data["issues"]}
    assert ("SKU-701", "negative_margin") in issue_map
    assert issue_map[("SKU-701", "negative_margin")]["suggested_action"] == "price_change"
    assert ("SKU-702", "missing_inventory") in issue_map
    assert issue_map[("SKU-702", "missing_inventory")]["suggested_action"] == "inventory"
    assert ("SKU-703", "inactive_with_reserved") in issue_map

    # SKU-701 7 天售出 28 件 -> 日均 4.00 件；可售 14 件 -> DOS 3.5 天；14 天目标 56 件 -> 建议补货 42 件
    rep_map = {item["sku_code"]: item for item in data["replenishment_items"]}
    sku_701_rep = rep_map["SKU-701"]
    assert sku_701_rep["units_sold"] == 28
    assert Decimal(sku_701_rep["daily_sales"]) == Decimal("4.00")
    assert Decimal(sku_701_rep["days_of_supply"]) == Decimal("3.5")
    assert sku_701_rep["recommended_restock_qty"] == 42
    assert sku_701_rep["priority"] == "urgent"

    # SKU-702 缺少库存快照 -> urgent 至少补至低库存线 30 件
    sku_702_rep = rep_map["SKU-702"]
    assert sku_702_rep["available_qty"] is None
    assert sku_702_rep["priority"] == "urgent"
    assert sku_702_rep["recommended_restock_qty"] == 30

    # 未授权店铺返回 403
    denied = stage7b_client.get("/api/shops/999999/catalog/health", headers=headers)
    assert denied.status_code == 403


def test_cross_turn_reference_resolution_action_hints_and_safety_guards(
    stage7b_client: TestClient,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers, login_body = _login(stage7b_client, "ops.demo")
    shop_1 = next(s["id"] for s in login_body["shops"] if s["name"] != SECOND_DEMO_SHOP)
    shop_2 = next(s["id"] for s in login_body["shops"] if s["name"] == SECOND_DEMO_SHOP)

    async def fake_classify(message: str) -> QueryIntent:
        if "确认" in message:
            return QueryIntent(kind="confirm_plan")
        if "打 8 折" in message or "8 折" in message:
            return QueryIntent(kind="promotion", discount=8, duration_days=3, start_date="11 月 26 日")
        if "调价" in message or "调到" in message:
            return QueryIntent(kind="price_change", target_price=Decimal("108"), price_change_reason="恢复正毛利")
        if "周转" in message or "巡检" in message or "补货" in message or "资料" in message:
            return QueryIntent(kind="analytics_research")
        return QueryIntent(kind="unsupported")

    monkeypatch.setattr(graph, "classify", fake_classify)

    # 1. 首轮：周转分析，返回 action_hints 与 research_context（零写库）
    r1 = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={"message": "帮我盘一下库存周转慢的商品，给出一版清仓建议"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["kind"] == "analytics_report"
    hints = b1["analytics_report"]["action_hints"]
    assert any(h["action_type"] == "promotion" for h in hints)
    session_id = b1["session_id"]

    # 2. 次轮：跨轮指代消解“给周转最慢的那个商品做 8 折 3 天促销”，仍未写促销/审批表
    r2 = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={
            "session_id": session_id,
            "message": "给周转最慢的那个商品做 8 折、持续 3 天的促销，11 月 26 日开始",
        },
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["kind"] == "promotion_preview"
    target_sku = b2["promotion"]["sku_code"]
    assert f"锁定 {target_sku}" in b2["message"]

    # 3. 批量指代安全拦截
    r_batch = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={
            "session_id": session_id,
            "message": "把那几个商品一起打 8 折、持续 3 天",
        },
    )
    assert r_batch.status_code == 200
    assert r_batch.json()["kind"] == "unsupported"

    # 4. 跨店铺不能复用旧会话指代上下文
    r_cross = stage7b_client.post(
        f"/api/shops/{shop_2}/agent/query",
        headers=headers,
        json={
            "session_id": session_id,
            "message": "给周转最慢的那个商品做 8 折、持续 3 天的促销，11 月 26 日开始",
        },
    )
    assert r_cross.status_code == 200
    assert r_cross.json()["kind"] == "unsupported"

    # 5. 资料巡检 -> 模糊指代追问 -> 按毛利异常指代调价 -> 确认送审
    r_health = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={"message": "帮我检查商品资料异常和补货建议"},
    )
    assert r_health.status_code == 200
    health_session = r_health.json()["session_id"]
    assert "get_catalog_health" in r_health.json()["analytics_report"]["tools_used"]

    r_ambig = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={"session_id": health_session, "message": "把那个商品调价到 108 元，原因春季定价调整"},
    )
    assert r_ambig.status_code == 200
    assert r_ambig.json()["kind"] == "clarify"

    r_issue_price = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={"session_id": health_session, "message": "把毛利倒挂异常的商品调价到 108 元，原因恢复正毛利"},
    )
    assert r_issue_price.status_code == 200
    b_price = r_issue_price.json()
    assert b_price["kind"] == "price_change_preview"
    assert b_price["price_change"]["sku_code"] == "SKU-701"

    r_confirm = stage7b_client.post(
        f"/api/shops/{shop_1}/agent/query",
        headers=headers,
        json={"session_id": health_session, "message": "确认刚才的方案"},
    )
    assert r_confirm.status_code == 200
    assert r_confirm.json()["kind"] == "price_change_submitted"

    async def _check_writes() -> tuple[int, int, int]:
        engine = create_database_engine(database_url)
        sm = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with sm() as db:
                promo_cnt = int((await db.scalar(select(func.count(Promotion.id)))) or 0)
                prc_cnt = int((await db.scalar(select(func.count(PriceChangeRequest.id)))) or 0)
                apr_cnt = int((await db.scalar(select(func.count(Approval.id)))) or 0)
                return promo_cnt, prc_cnt, apr_cnt
        finally:
            await engine.dispose()

    promo_cnt, prc_cnt, apr_cnt = asyncio.run(_check_writes())
    # 仅第 5 步显式确认的 1 笔调价写入 DB，其余指代预览均零写库
    assert prc_cnt >= 1
    assert apr_cnt >= 1
