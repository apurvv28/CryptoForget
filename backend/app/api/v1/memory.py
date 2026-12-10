"""Memory API — chat that learns, and forgetting by date."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.consent_service import consent_service
from app.services.conversation_service import conversation_service
from app.services.memory_service import memory_service

router = APIRouter()


class ModelIn(BaseModel):
    model: str


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=400, pattern=r"\S")


class ForgetIn(BaseModel):
    from_date: date
    to_date: date


def _call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# Plain `def` handlers run in a worker thread, so model work does not block the event loop

@router.get("")
def get_status():
    return memory_service.status()


@router.put("/model")
def set_model(body: ModelIn):
    _call(memory_service.set_model, body.model)
    return memory_service.status()


@router.post("/chat")
async def chat(body: MessageIn, db: AsyncSession = Depends(get_db)):
    consent = await consent_service.get_current_consent(db)
    return await run_in_threadpool(memory_service.chat, body.message, consent.training_consent)


@router.get("/deletions/{request_id}")
async def deletion_status(request_id: str, db: AsyncSession = Depends(get_db)):
    """Progress of a forget request, and its certificate once verified."""
    status = await conversation_service.deletion_status(request_id, db)
    if status is None:
        raise HTTPException(status_code=404, detail="Unknown deletion request")
    return status


@router.post("/forget")
async def forget(body: ForgetIn, db: AsyncSession = Depends(get_db)):
    """Permanently deletes chats and learned memory for a date range."""
    try:
        return await conversation_service.forget_range(body.from_date, body.to_date, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
