"""Conversations API — multi-turn chat history."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.services.conversation_service import StaleReplyError, conversation_service

router = APIRouter()


class SendIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    conversation_id: int | None = None


@router.get("")
async def list_conversations(db: AsyncSession = Depends(get_db)):
    return [{"id": c.id, "title": c.title} for c in await conversation_service.list_conversations(db)]


@router.post("/message")
async def send_message(body: SendIn, db: AsyncSession = Depends(get_db)):
    try:
        result = await conversation_service.send(body.message, body.conversation_id, db)
    except StaleReplyError:
        raise HTTPException(409, "Data was deleted while I was replying, so the reply was discarded.")
    if result is None:
        raise HTTPException(404, "That chat no longer exists. Start a new chat.")
    return result


@router.get("/{conversation_id}")
async def get_conversation(conversation_id: int, db: AsyncSession = Depends(get_db)):
    messages = await conversation_service.messages(conversation_id, db)
    if messages is None:
        raise HTTPException(404, "Chat not found")
    return {"id": conversation_id,
            "messages": [{"role": m.role, "content": m.content} for m in messages]}


@router.delete("/{conversation_id}")
async def delete_conversation(conversation_id: int, db: AsyncSession = Depends(get_db)):
    if not await conversation_service.delete_conversation(conversation_id, db):
        raise HTTPException(404, "Chat not found")
    return {"deleted": True}
