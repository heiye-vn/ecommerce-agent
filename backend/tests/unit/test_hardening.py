import asyncio
import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from app.agent import graph
from app.core.clock import BusinessClock
from app.core.errors import AppError
from app.models import Approval
from app.schemas.agent import (
    PendingPriceChangePlan,
    PendingPromotionPlan,
    PendingRefundPlan,
    PriceChangeContext,
    PromotionContext,
    RefundContext,
)
from app.services.approval_registry import (
    APPROVABLE_RESOURCE_REGISTRY,
    get_approval_handler,
)
from app.services.jobs import TransientJobError
from app.services.promotion_preview import is_cancel_message, is_confirm_message
from app.workers import consumer


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TransientJobError("timeout"), "transient"),
        (OperationalError("SELECT 1", {}, RuntimeError("lost")), "transient"),
        (InterfaceError("SELECT 1", {}, RuntimeError("closed")), "transient"),
        (TimeoutError("timed out"), "transient"),
        (ConnectionResetError("reset"), "transient"),
        (OSError("network unreachable"), "transient"),
        (
            DBAPIError("SELECT 1", {}, RuntimeError("conn invalidated"), connection_invalidated=True),
            "transient",
        ),
        (DBAPIError("SELECT 1", {}, RuntimeError("syntax"), connection_invalidated=False), "non_retryable"),
        (AppError(404, "NOT_FOUND", "missing"), "non_retryable"),
        (ValueError("bad value"), "non_retryable"),
        (RuntimeError("boom"), "non_retryable"),
    ],
)
def test_classify_job_error(exc: Exception, expected: str) -> None:
    assert consumer.classify_job_error(exc) == expected


@dataclass
class _DummyMessage:
    body: bytes
    message_id: str = "msg-1"
    acked: int = 0
    rejected_requeue: list[bool] | None = None
    nacked_requeue: list[bool] | None = None

    def __post_init__(self) -> None:
        self.rejected_requeue = []
        self.nacked_requeue = []

    async def ack(self) -> None:
        self.acked += 1

    async def reject(self, *, requeue: bool = False) -> None:
        assert self.rejected_requeue is not None
        self.rejected_requeue.append(requeue)

    async def nack(self, *, requeue: bool = True) -> None:
        assert self.nacked_requeue is not None
        self.nacked_requeue.append(requeue)


class _DummyTxContext:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_args: object) -> None:
        return None


class _DummySessionFactory:
    def begin(self) -> _DummyTxContext:
        return _DummyTxContext()


@pytest.mark.asyncio
async def test_handle_incoming_message_routes_non_retryable_and_db_outage_safely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded_dead_letter: list[tuple[int, str, str]] = []

    async def _fake_execute(*_args: object, **_kwargs: object) -> tuple[str, str]:
        raise ValueError("unexpected payload bug")

    async def _fake_dead_letter(
        _session: object,
        *,
        job_id: int,
        error_message: str,
        classification: str = "non_retryable",
    ) -> str:
        recorded_dead_letter.append((job_id, error_message, classification))
        return "dead_lettered"

    monkeypatch.setattr(consumer, "execute_job_in_transaction", _fake_execute)
    monkeypatch.setattr(consumer, "record_job_dead_letter", _fake_dead_letter)

    msg = _DummyMessage(body=json.dumps({"job_id": 42}).encode("utf-8"))
    outcome = await consumer.handle_incoming_message(
        msg,  # type: ignore[arg-type]
        _DummySessionFactory(),  # type: ignore[arg-type]
        BusinessClock(date(2026, 11, 21)),
    )
    assert outcome == "dead_lettered"
    assert msg.rejected_requeue == [False]
    assert msg.acked == 0
    assert recorded_dead_letter == [(42, "ValueError: unexpected payload bug", "non_retryable")]

    # 若记录暂态失败时 DB 彻底失联，应 nack(requeue=True) 而不崩溃
    async def _fake_transient_execute(*_args: object, **_kwargs: object) -> tuple[str, str]:
        raise TimeoutError("db timeout")

    async def _broken_record(*_args: object, **_kwargs: object) -> str:
        raise OperationalError("SELECT 1", {}, RuntimeError("db down"))

    monkeypatch.setattr(consumer, "execute_job_in_transaction", _fake_transient_execute)
    monkeypatch.setattr(consumer, "record_job_transient_failure", _broken_record)

    msg2 = _DummyMessage(body=json.dumps({"job_id": 99}).encode("utf-8"), message_id="msg-2")
    outcome2 = await consumer.handle_incoming_message(
        msg2,  # type: ignore[arg-type]
        _DummySessionFactory(),  # type: ignore[arg-type]
        BusinessClock(date(2026, 11, 21)),
    )
    assert outcome2 == "requeued"
    assert msg2.nacked_requeue == [True]


@pytest.mark.asyncio
async def test_consume_queue_isolates_unexpected_error_and_respects_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    msg1 = _DummyMessage(body=b"{}", message_id="poison-1")
    msg2 = _DummyMessage(body=b"{}", message_id="ok-2")

    class _FakeIter:
        def __init__(self, items: list[_DummyMessage]) -> None:
            self._items = items

        async def __aenter__(self) -> "_FakeIter":
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        def __aiter__(self) -> "_FakeIter":
            self._idx = 0
            return self

        async def __anext__(self) -> _DummyMessage:
            if self._idx >= len(self._items):
                raise StopAsyncIteration
            item = self._items[self._idx]
            self._idx += 1
            return item

    class _FakeQueue:
        name = "test.queue"

        def __init__(self, items: list[_DummyMessage]) -> None:
            self._items = items

        def iterator(self) -> _FakeIter:
            return _FakeIter(self._items)

    handled: list[str] = []

    async def _flaky_handler(msg: _DummyMessage, *_args: object, **_kwargs: object) -> str:
        if msg.message_id == "poison-1":
            raise RuntimeError("unhandled transport failure")
        handled.append(msg.message_id)
        return "succeeded"

    monkeypatch.setattr(consumer, "handle_incoming_message", _flaky_handler)
    await consumer.consume_queue(
        _FakeQueue([msg1, msg2]),  # type: ignore[arg-type]
        _DummySessionFactory(),  # type: ignore[arg-type]
        BusinessClock(date(2026, 11, 21)),
    )
    assert msg1.rejected_requeue == [False]
    assert handled == ["ok-2"]

    async def _cancel_handler(*_args: object, **_kwargs: object) -> str:
        raise asyncio.CancelledError

    monkeypatch.setattr(consumer, "handle_incoming_message", _cancel_handler)
    with pytest.raises(asyncio.CancelledError):
        await consumer.consume_queue(
            _FakeQueue([msg1]),  # type: ignore[arg-type]
            _DummySessionFactory(),  # type: ignore[arg-type]
            BusinessClock(date(2026, 11, 21)),
        )


def test_cancel_and_confirm_phrases_and_route_entry_escapes() -> None:
    assert is_cancel_message("取消")
    assert is_cancel_message("算了，先不做了")
    assert is_cancel_message("换个问题")
    assert is_cancel_message("取消刚才的调价方案")
    assert not is_cancel_message("11 月 22 日开始")
    assert is_confirm_message("确认并提交调价审批")

    promo_ctx = PromotionContext(shop_id=1, sku_code="SKU-001", discount=Decimal("8"), duration_days=3)
    refund_ctx = RefundContext(shop_id=1, order_id=10, order_no="ORD-20261111-01")
    price_ctx = PriceChangeContext(shop_id=1, sku_id=1, sku_code="SKU-001")

    # 1. 促销追问中：日期走 follow-up，问规则/取消/换话题跳出
    assert graph.route_entry({"message": "11 月 22 日开始", "prior_context": promo_ctx}) == "follow_up_promotion"
    assert graph.route_entry({"message": "11 月 22 日上午 10 点", "prior_context": promo_ctx}) == "follow_up_promotion"
    assert graph.route_entry({"message": "退款规则是什么？", "prior_context": promo_ctx}) == "recognize"
    assert graph.route_entry({"message": "有哪些异常订单？", "prior_context": promo_ctx}) == "recognize"
    assert graph.route_entry({"message": "取消", "prior_context": promo_ctx}) == "cancel_active_flow"

    # 2. 退款追问中：金额/原因走 follow-up，跨领域或问句跳出
    assert (
        graph.route_entry({"message": "退 89 元，原因破损", "prior_refund_context": refund_ctx})
        == "follow_up_refund"
    )
    assert graph.route_entry({"message": "促销规则是什么？", "prior_refund_context": refund_ctx}) == "recognize"
    assert graph.route_entry({"message": "算了", "prior_refund_context": refund_ctx}) == "cancel_active_flow"

    # 3. 调价追问中：目标价走 follow-up，问句/规则咨询或取消跳出
    assert (
        graph.route_entry({"message": "调到 189 元，原因冬季调整常规售价", "prior_price_change_context": price_ctx})
        == "follow_up_price_change"
    )
    assert (
        graph.route_entry(
            {"message": "审批通过后如果售价变了怎么办？", "prior_price_change_context": price_ctx}
        )
        == "recognize"
    )
    assert graph.route_entry({"message": "换个问题", "prior_price_change_context": price_ctx}) == "cancel_active_flow"

    # 4. 存在 pending_*_plan 时可取消或确认
    pending_promo = PendingPromotionPlan(
        plan_key="abc123456",
        shop_id=1,
        sku_code="SKU-001",
        discount=Decimal("8"),
        start_date=date(2026, 11, 22),
        duration_days=3,
    )
    pending_refund = PendingRefundPlan(
        plan_key="def123456",
        shop_id=1,
        order_id=10,
        order_no="ORD-20261111-01",
        amount=Decimal("50.00"),
        reason="部分售后",
    )
    pending_price = PendingPriceChangePlan(
        plan_key="ghi123456",
        shop_id=1,
        sku_id=1,
        sku_code="SKU-001",
        new_price=Decimal("189.00"),
        reason="冬季调价",
    )
    assert graph.route_entry({"message": "取消", "pending_plan": pending_promo}) == "cancel_active_flow"
    assert graph.route_entry({"message": "不要了", "pending_refund_plan": pending_refund}) == "cancel_active_flow"
    assert (
        graph.route_entry(
            {"message": "确认并提交调价审批", "pending_price_change_plan": pending_price}
        )
        == "confirm_active_plan"
    )


def test_approval_registry_completeness_and_snapshot_meta() -> None:
    assert set(APPROVABLE_RESOURCE_REGISTRY) == {"promotion", "refund", "price_change"}

    promo_handler = get_approval_handler("promotion")
    refund_handler = get_approval_handler("refund")
    price_handler = get_approval_handler("price_change")
    assert promo_handler is not None and refund_handler is not None and price_handler is not None

    promo_approval = Approval(
        id=1,
        organization_id=1,
        shop_id=1,
        approval_no="APR-1",
        action_type="promotion",
        resource_type="promotion",
        resource_id=11,
        resource_version=1,
        payload_snapshot={"promotion_no": "PRM-1", "promotion_name": "8折活动", "promotion_price": "159.20"},
        status="pending",
        requester_id=1,
    )
    promo_meta = promo_handler.extract_snapshot_meta(promo_approval)
    assert promo_meta.resource_no == "PRM-1"
    assert promo_meta.resource_name == "8折活动"
    assert promo_meta.snapshot_amount == "159.20"

    refund_approval = Approval(
        id=2,
        organization_id=1,
        shop_id=1,
        approval_no="APR-2",
        action_type="refund",
        resource_type="refund",
        resource_id=12,
        resource_version=1,
        payload_snapshot={"refund_no": "RFD-1", "order_no": "ORD-1", "reason": "破损", "amount": "50.00"},
        status="pending",
        requester_id=1,
    )
    refund_meta = refund_handler.extract_snapshot_meta(refund_approval)
    assert refund_meta.resource_no == "RFD-1"
    assert refund_meta.resource_name == "ORD-1 · 破损"
    assert refund_meta.snapshot_amount == "50.00"

    price_approval = Approval(
        id=3,
        organization_id=1,
        shop_id=1,
        approval_no="APR-3",
        action_type="price_change",
        resource_type="price_change",
        resource_id=13,
        resource_version=1,
        payload_snapshot={
            "request_no": "PRC-1",
            "sku_code": "SKU-001",
            "product_name": "谷物礼盒",
            "new_price": "189.00",
        },
        status="pending",
        requester_id=1,
    )
    price_meta = price_handler.extract_snapshot_meta(price_approval)
    assert price_meta.resource_no == "PRC-1"
    assert price_meta.resource_name == "SKU-001 · 谷物礼盒"
    assert price_meta.snapshot_amount == "189.00"
