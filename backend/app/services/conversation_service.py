"""
Conversation Service — multi-turn chat, and permanent deletion of chat data.

Chats are kept in SQLite. Personal facts are also learned into the memory
shards (consent required). Deleting data tombstones its training records,
removes both, retrains the affected shards and, once every model passes its
checks, issues a signed deletion certificate.
"""

import asyncio
import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.session import async_session, engine
from app.models.certificate import Certificate
from app.models.conversation import Conversation, Message
from app.models.deletion import DeletionRequest, Tombstone
from app.models.training_record import TrainingRecord
from app.services.certificate_service import certificate_service
from app.services.consent_service import consent_service
from app.services.deletion_service import deletion_service
from app.services.lineage_service import lineage_service
from app.services.memory_service import REFUSAL, memory_service, shard_of
from ml.memory.extractor import extract_facts, looks_like_question
from ml.memory.layer_memory import UNKNOWN_ATTRIBUTES

SYSTEM_PROMPT = (
    "You are a helpful, concise assistant. You only know personal details about the user that "
    "appear in this conversation. Never invent them."
)
HISTORY_LIMIT = 12
REDACTED = "[deleted]"
SCOPES = ("date_range", "conversation")


class StaleReplyError(Exception):
    """Data was deleted while the reply was being written."""


def _utc_bounds(from_date: date, to_date: date) -> tuple[datetime, datetime]:
    """Local calendar days as the naive UTC range used by the database."""
    def to_utc(day: date) -> datetime:
        local = datetime.combine(day, datetime.min.time()).astimezone()
        return local.astimezone(timezone.utc).replace(tzinfo=None)
    return to_utc(from_date), to_utc(to_date + timedelta(days=1))


def _asks_for_unknown_detail(message: str, history: list[dict]) -> bool:
    """'What is my <personal detail>?' with nothing to answer it from: refuse, do not guess."""
    asked = message.lower()
    if not (looks_like_question(message) and re.search(r"\bmy\b", asked)):
        return False
    said = " ".join(m["content"].lower() for m in history if m["role"] == "user")
    return any(re.search(rf"\bmy {a}\b", asked) and a not in said for a in UNKNOWN_ATTRIBUTES)


class ConversationService:
    def __init__(self) -> None:
        self._write = asyncio.Lock()  # saving a reply and deleting data never overlap
        self._deletions = 0
        self._finalizing = asyncio.Lock()
        self._watchers: set[asyncio.Task] = set()

    async def list_conversations(self, db: AsyncSession) -> list[Conversation]:
        user = await consent_service.get_or_create_default_user(db)
        rows = await db.execute(select(Conversation).where(Conversation.user_id == user.id)
                                .order_by(Conversation.id.desc()))
        return list(rows.scalars().all())

    async def messages(self, conversation_id: int, db: AsyncSession) -> list[Message] | None:
        user = await consent_service.get_or_create_default_user(db)
        conv = await db.get(Conversation, conversation_id)
        if conv is None or conv.user_id != user.id:
            return None
        rows = await db.execute(select(Message).where(Message.conversation_id == conversation_id)
                                .order_by(Message.id))
        return list(rows.scalars().all())

    async def send(self, message: str, conversation_id: int | None, db: AsyncSession) -> dict | None:
        started = self._deletions  # taken before reading any history
        sent_at = datetime.now(timezone.utc)
        user_id = (await consent_service.get_or_create_default_user(db)).id
        history: list[dict] = []
        if conversation_id is not None:
            saved = await self.messages(conversation_id, db)
            if saved is None:
                return None
            history = [{"role": m.role, "content": m.content} for m in saved[-HISTORY_LIMIT:]]
        consent = (await consent_service.get_current_consent(db)).training_consent
        facts = extract_facts(message)
        note = ""
        if facts:
            note = "Saved to memory." if consent else "Not learned: training consent is off (Settings)."

        reply, model = None, "memory"
        if not facts and looks_like_question(message):
            reply = await run_in_threadpool(memory_service.recall, message)
        if reply is None and not facts and _asks_for_unknown_detail(message, history):
            reply = REFUSAL
        if reply is None:
            prompt = [{"role": "system", "content": SYSTEM_PROMPT}, *history,
                      {"role": "user", "content": message}]
            reply, model = await run_in_threadpool(memory_service.generate, prompt)

        async with self._write:
            if self._deletions != started:
                raise StaleReplyError
            if conversation_id is None:
                conv = Conversation(user_id=user_id, title=message[:40])
                db.add(conv)
                await db.flush()
                conversation_id = conv.id
            user_msg = Message(conversation_id=conversation_id, role="user", content=message,
                               created_at=sent_at, model_version=model[:50])
            db.add(user_msg)
            await db.flush()
            db.add(Message(conversation_id=conversation_id, role="assistant", content=reply,
                           model_version=model[:50]))
            await db.commit()
            await db.refresh(user_msg)
            record = await lineage_service.register_message_lineage(
                message=user_msg, user_id=user_id, db=db)
            if facts and consent:
                day = sent_at.astimezone().date()
                # Lineage: SISA shard and slice (day). The memory store lists every fact per record.
                record.shard_id, record.slice_id = shard_of(facts[0]), day.toordinal()
                await db.commit()
                await run_in_threadpool(memory_service.add_facts, facts, day.isoformat(),
                                        user_msg.id, record.record_id)
        return {"reply": reply, "conversation_id": conversation_id, "model": model, "note": note}

    async def forget_range(self, from_date: date, to_date: date, db: AsyncSession) -> dict:
        if from_date > to_date:
            raise ValueError("The 'from' date must not be after the 'to' date.")
        start, end = _utc_bounds(from_date, to_date)
        label = str(from_date) if from_date == to_date else f"{from_date} to {to_date}"
        async with self._write:
            self._deletions += 1
            rows = await self._user_messages(db)
            doomed = {m.id for m in rows if start <= m.created_at < end}
            facts = [e for e in memory_service.entries()
                     if str(from_date) <= e["date"] <= str(to_date)]
            done = await self._delete(
                "date_range", rows, doomed, facts, db,
                lambda rid, records: memory_service.forget(from_date, to_date, rid, records))
        if done is None:
            return {"deleted": 0, "messages_deleted": 0, "facts_deleted": 0,
                    "deletion_request_id": None, "message": f"There is no saved data for {label}."}
        request_id, count, memory = done
        learned = memory["deleted"]
        affected_shards = [n + 1 for n in memory.get("affected_shards", [])]
        detail = memory["message"] if learned else "No learned memory was affected."
        return {"deleted": count + learned, "messages_deleted": count, "facts_deleted": learned,
                "deletion_request_id": request_id, "affected_shards": affected_shards,
                "message": f"Permanently deleted {count} chat message(s) from {label}. {detail}"}

    async def delete_conversation(self, conversation_id: int, db: AsyncSession) -> bool:
        async with self._write:
            if await self.messages(conversation_id, db) is None:
                return False
            self._deletions += 1
            rows = await self._user_messages(db)
            doomed = {m.id for m in rows if m.conversation_id == conversation_id}
            facts = [e for e in memory_service.entries() if e.get("message_id") in doomed]
            await self._delete(
                "conversation", rows, doomed, facts, db,
                lambda rid, records: memory_service.forget_messages(doomed, rid, records))
        return True

    async def _delete(self, scope: str, rows: list[Message], doomed: set[int], facts: list[dict],
                      db: AsyncSession, forget) -> tuple[str, int, dict] | None:
        """Tombstone first, then delete the sources, then let retraining and checks run."""
        if not doomed and not facts:
            return None
        first: dict[int, int] = {}
        for m in rows:
            if m.id in doomed:
                first.setdefault(m.conversation_id, m.id)
        # A later reply in the same chat was written with the deleted message in its context
        doomed = doomed | {m.id for m in rows if m.role == "assistant"
                           and m.id > first.get(m.conversation_id, m.id)}

        user_id = (await consent_service.get_or_create_default_user(db)).id
        found = (await db.execute(select(TrainingRecord).where(
            TrainingRecord.message_id.in_(doomed)))).scalars().all()
        records = {r.record_id: r.text_digest for r in found}
        for fact in facts:  # facts without a chat message (seeded data) are records too
            records.setdefault(fact.get("record_id") or fact["id"], fact["id"])
        records = {rid: memory_service.keyed_hash(digest) for rid, digest in records.items()}

        request_id = f"del_{uuid.uuid4().hex[:12]}"
        epoch = await deletion_service.get_or_create_epoch(db)
        epoch.epoch += 1
        now = datetime.now(timezone.utc)
        request = DeletionRequest(
            id=request_id, user_id=user_id, idempotency_key=request_id, scope=scope,
            status="TOMBSTONED", requested_at=now, tombstoned_at=now,
            exclusion_epoch=epoch.epoch, affected_records_count=len(records))
        db.add(request)
        for record_id, digest in records.items():
            db.add(Tombstone(deletion_request_id=request_id, record_id=record_id,
                             text_digest=digest, exclusion_epoch=epoch.epoch, tombstoned_at=now))
        await db.commit()
        exclusion_epoch = request.exclusion_epoch

        memory = await run_in_threadpool(forget, request_id, set(records))
        count = await self._erase(rows, doomed, first, memory, db)

        async def remaining(column, values) -> int:
            return len((await db.execute(select(column).where(column.in_(values)))).all())

        purged = not (await remaining(Message.id, doomed)
                      or await remaining(TrainingRecord.record_id, list(records)))
        tombstoned = await remaining(Tombstone.record_id, list(records)) >= len(records)
        request = await db.get(DeletionRequest, request_id)
        request.status = "UNLEARNING_RUNNING"
        request.affected_shards_json = json.dumps([n + 1 for n in memory["affected_shards"]])
        if memory.get("earliest_slice"):
            request.earliest_affected_slice = date.fromisoformat(memory["earliest_slice"]).toordinal()
        request.store_checks_json = json.dumps({
            "source_data_purged": purged, "tombstones_active": tombstoned,
            "evidence": {"exclusion_epoch": exclusion_epoch, "messages_deleted": count,
                         "records": [{"record_id": r, "keyed_hash": h}
                                     for r, h in sorted(records.items())]}})
        await db.commit()
        self.watch()
        return request_id, count, memory

    def watch(self) -> None:
        """Issues certificates once retraining ends, even if nobody is looking."""
        async def run() -> None:
            while True:
                await asyncio.sleep(2)
                async with async_session() as db:
                    if not await self.finalize(db):
                        return
        if not self._watchers:
            task = asyncio.create_task(run())
            self._watchers.add(task)
            task.add_done_callback(self._watchers.discard)

    async def finalize(self, db: AsyncSession) -> bool:
        """Completes verified requests. Returns True while some are still being retrained."""
        async with self._finalizing:
            waiting = (await db.execute(select(DeletionRequest).where(
                DeletionRequest.status == "UNLEARNING_RUNNING",
                DeletionRequest.scope.in_(SCOPES)))).scalars().all()
            unfinished = False
            for request in waiting:
                result = memory_service.result(request.id)
                if result is None:
                    unfinished |= memory_service.status()["job"]["status"] != "failed"
                    continue
                checks = json.loads(request.store_checks_json)
                checks["models_verified"] = checks["deployment_verified"] = result["passed"]
                checks["evidence"].update({k: v for k, v in result.items() if k != "passed"})
                request.store_checks_json = json.dumps(checks)
                request.completed_at = datetime.now(timezone.utc)
                request.unlearning_time_ms = (result["seconds"] * 1000
                                              if result["retrained_slices"] else None)
                if result["passed"] and checks["source_data_purged"] and checks["tombstones_active"]:
                    request.status = "COMPLETED"
                    await certificate_service.issue_certificate(
                        request.id, db, base_url=settings.FRONTEND_URL)  # commits
                else:
                    request.status = "VERIFICATION_FAILED"
                    request.error_message = "Deletion checks failed; no certificate was issued."
                    await db.commit()
            return unfinished

    async def deletion_status(self, request_id: str, db: AsyncSession) -> dict | None:
        await self.finalize(db)
        request = await db.get(DeletionRequest, request_id)
        if request is None:
            return None
        cert = (await db.execute(select(Certificate).where(
            Certificate.deletion_request_id == request_id))).scalar_one_or_none()
        affected_shards = json.loads(request.affected_shards_json) if request.affected_shards_json else []
        return {"deletion_request_id": request.id, "status": request.status,
                "certificate_id": cert.id if cert else None,
                "affected_shards": affected_shards,
                "error": request.error_message, "result": memory_service.result(request_id)}

    async def _user_messages(self, db: AsyncSession) -> list[Message]:
        user = await consent_service.get_or_create_default_user(db)
        rows = await db.execute(select(Message).join(Conversation)
                                .where(Conversation.user_id == user.id).order_by(Message.id))
        return list(rows.scalars().all())

    async def _erase(self, rows: list[Message], doomed: set[int], first: dict[int, int],
                     memory: dict, db: AsyncSession) -> int:
        """Deletes messages, the replies derived from them, and other mentions of deleted values."""
        kept_values = {e["value"].lower() for e in memory["kept"]}
        values = {f["value"] for f in memory["removed"] if f["value"].lower() not in kept_values}
        pattern = re.compile(
            "|".join(rf"(?<!\w){re.escape(v)}(?!\w)" for v in sorted(values, key=len, reverse=True)),
            re.IGNORECASE) if values else None

        conversations = {}
        for conv_id in {m.conversation_id for m in rows}:
            conversations[conv_id] = await db.get(Conversation, conv_id)
        remaining: dict[int, list[str]] = {}
        for m in rows:
            if m.id not in doomed:
                if pattern and pattern.search(m.content):
                    m.content = pattern.sub(REDACTED, m.content)
                    await db.execute(update(TrainingRecord).where(TrainingRecord.message_id == m.id)
                                     .values(text_digest=hashlib.sha256(m.content.encode()).hexdigest()))
                remaining.setdefault(m.conversation_id, []).append(m.content)

        for conv_id, conv in conversations.items():
            left = remaining.get(conv_id)
            if left and conv_id in first:
                conv.title = left[0][:40]  # the old title may quote deleted text
            elif left and pattern:
                conv.title = pattern.sub(REDACTED, conv.title)
        await db.flush()
        if doomed:
            await db.execute(delete(TrainingRecord).where(TrainingRecord.message_id.in_(doomed)))
            await db.execute(delete(Message).where(Message.id.in_(doomed)))
        empty = set(conversations) - set(remaining)
        if empty:
            await db.execute(delete(Conversation).where(Conversation.id.in_(empty)))
        await db.commit()
        db.expunge_all()
        if engine.dialect.name == "sqlite":
            async with engine.connect() as conn:
                conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
                await conn.execute(text("VACUUM"))
        return len(doomed)


conversation_service = ConversationService()
