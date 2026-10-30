from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.capabilities.models import CapabilityOperation
from workbench.capabilities.service import list_capabilities, set_enabled
from workbench.common import StrictModel

router = APIRouter(tags=["capabilities"])
SessionDep = Annotated[Session, Depends(session, scope="function")]


@router.post("/capability-operations/{identity}/reconcile")
async def reconcile(identity: str, request: Request):
    from workbench.capabilities.reconciliation import reconcile

    return await reconcile(
        request.app.state.database,
        request.app.state.artifacts,
        request.app.state.settings,
        identity,
    )


class CapabilityUpdate(StrictModel):
    enabled: bool
    expected_revision: int = Field(ge=0)
    provider_version: str | None = Field(default=None, min_length=1, max_length=30)


@router.get("/capabilities")
def catalog(db: SessionDep):
    return list_capabilities(db)


@router.patch("/capabilities/{identity}")
def configure(identity: str, data: CapabilityUpdate, db: SessionDep):
    return set_enabled(db, identity, data.enabled, data.expected_revision, data.provider_version)


@router.get("/capability-operations")
def operations(db: SessionDep, run_id: str):
    from workbench.guidance.navigation import navigation_for_operation
    from workbench.guidance.navigation_provenance import message_ids_for_operations

    saved = list(
        db.scalars(
            select(CapabilityOperation)
            .where(CapabilityOperation.issue_run_id == run_id)
            .order_by(CapabilityOperation.created_at)
        )
    )
    messages = message_ids_for_operations(db, run_id, saved)

    return [
        {
            "id": o.id,
            "run_id": o.issue_run_id,
            "step_id": o.step_id,
            "attempt_id": o.attempt_id,
            "message_id": messages.get(o.id),
            "capability_id": o.capability_id,
            "snapshot": o.snapshot,
            "arguments": o.arguments,
            "status": o.status,
            "result": o.result,
            **navigation_for_operation(db, o),
            "created_at": o.created_at,
            "finished_at": o.finished_at,
        }
        for o in saved
    ]


@router.get("/capability-operations/{identity}/navigation/{card_id}")
def navigation(identity: str, card_id: str, db: SessionDep):
    from workbench.guidance.navigation import resolve

    return resolve(db, identity, card_id)
