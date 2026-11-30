from typing import Annotated

from fastapi import APIRouter, Depends, Path

from app.api.auth import (
    AppConfig,
    Clock,
    Database,
    SandboxAdmin,
    SessionFactory,
    reject_cross_origin,
)
from app.schemas.sandbox import (
    SandboxClockUpdateRequest,
    SandboxFaultCreateRequest,
    SandboxFaultRuleItem,
    SandboxSeedResponse,
    SandboxStatusResponse,
)
from app.services import sandbox as sandbox_service

router = APIRouter(prefix="/api/sandbox", tags=["sandbox"])


@router.get("/status")
async def get_sandbox_status(
    admin: SandboxAdmin,
    session: Database,
    settings: AppConfig,
    clock: Clock,
) -> SandboxStatusResponse:
    return await sandbox_service.get_sandbox_status(
        session, org_admin=admin, settings=settings, clock=clock
    )


@router.post("/seed", dependencies=[Depends(reject_cross_origin)])
async def seed_sandbox_data(
    admin: SandboxAdmin,
    session_factory: SessionFactory,
    settings: AppConfig,
    clock: Clock,
) -> SandboxSeedResponse:
    return await sandbox_service.trigger_sandbox_seed(
        session_factory, org_admin=admin, settings=settings, clock=clock
    )


@router.post("/clock", dependencies=[Depends(reject_cross_origin)])
async def update_sandbox_clock(
    payload: SandboxClockUpdateRequest,
    admin: SandboxAdmin,
    session: Database,
    settings: AppConfig,
    clock: Clock,
) -> SandboxStatusResponse:
    return await sandbox_service.update_sandbox_clock(
        session,
        org_admin=admin,
        payload=payload,
        settings=settings,
        clock=clock,
    )


@router.post("/faults", dependencies=[Depends(reject_cross_origin)])
async def create_sandbox_fault(
    payload: SandboxFaultCreateRequest,
    admin: SandboxAdmin,
    session: Database,
) -> SandboxFaultRuleItem:
    return await sandbox_service.create_fault_rule(session, org_admin=admin, payload=payload)


@router.delete("/faults/{rule_id}", dependencies=[Depends(reject_cross_origin)])
async def disable_sandbox_fault(
    admin: SandboxAdmin,
    session: Database,
    rule_id: Annotated[int, Path(gt=0, le=2_147_483_647)],
) -> SandboxFaultRuleItem:
    return await sandbox_service.disable_fault_rule(session, org_admin=admin, rule_id=rule_id)
