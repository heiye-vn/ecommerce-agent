from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query

from app.api.auth import AuthorizedShop, Database
from app.schemas.audit import (
    AgentTraceListResponse,
    AuditListResponse,
    FlatCallDetailResponse,
    FlatCallListResponse,
)
from app.services import audit as audit_service

router = APIRouter(prefix="/api/shops/{shop_id}", tags=["audit"])


@router.get("/audit-logs")
async def get_shop_audit_logs(
    shop: AuthorizedShop,
    session: Database,
    action: Annotated[str | None, Query(max_length=64)] = None,
    keyword: Annotated[str | None, Query(max_length=120)] = None,
    trace_id: Annotated[str | None, Query(max_length=64)] = None,
    business_date: Annotated[date | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditListResponse:
    return await audit_service.list_shop_audit_logs(
        session,
        shop_id=shop.id,
        action=action,
        keyword=keyword,
        trace_id=trace_id,
        business_date=business_date,
        limit=limit,
    )


@router.get("/agent/traces")
async def get_shop_agent_traces(
    shop: AuthorizedShop,
    session: Database,
    task_type: Annotated[str | None, Query(max_length=40)] = None,
    status: Annotated[str | None, Query(max_length=32)] = None,
    trace_id: Annotated[str | None, Query(max_length=64)] = None,
    keyword: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> AgentTraceListResponse:
    return await audit_service.list_shop_agent_traces(
        session,
        shop_id=shop.id,
        task_type=task_type,
        status=status,
        trace_id=trace_id,
        keyword=keyword,
        limit=limit,
    )


@router.get("/agent/calls")
async def get_shop_flat_calls(
    shop: AuthorizedShop,
    session: Database,
    call_type: Annotated[Literal["model", "tool"] | None, Query()] = None,
    status: Annotated[str | None, Query(max_length=32)] = None,
    trace_id: Annotated[str | None, Query(max_length=64)] = None,
    keyword: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 80,
) -> FlatCallListResponse:
    return await audit_service.list_shop_flat_calls(
        session,
        shop_id=shop.id,
        call_type=call_type,
        status=status,
        trace_id=trace_id,
        keyword=keyword,
        limit=limit,
    )


@router.get("/agent/calls/{call_id}")
async def get_shop_flat_call_detail(
    shop: AuthorizedShop,
    session: Database,
    call_id: Annotated[str, Path(min_length=3, max_length=64)],
) -> FlatCallDetailResponse:
    return await audit_service.get_shop_flat_call_detail(
        session,
        shop_id=shop.id,
        call_id=call_id,
    )
