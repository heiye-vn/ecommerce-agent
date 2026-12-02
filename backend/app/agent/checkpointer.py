import json
import random
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_id,
    get_checkpoint_metadata,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.tools import ToolCallRecord
from app.models.agent import LangGraphCheckpoint, LangGraphCheckpointWrite
from app.models.org import Role
from app.schemas.agent import (
    AgentAnswer,
    AnalyticsResearchReport,
    ApprovalResolutionSummary,
    ConversationMemorySummary,
    KnowledgeCitationItem,
    KnowledgeQaResult,
    OrderDiagnosticItem,
    OrderQueryResult,
    PendingPriceChangePlan,
    PendingPromotionPlan,
    PendingRefundPlan,
    PriceChangeContext,
    PriceChangePreview,
    PromotionContext,
    PromotionPreview,
    QueryIntent,
    RefundContext,
    RefundPreview,
    ResearchActionHint,
    ResearchContext,
    ResearchToolTraceItem,
    SkuSales,
)
from app.schemas.price_changes import PriceChangeSubmitResponse
from app.schemas.promotions import PromotionSubmitResponse
from app.schemas.refunds import RefundSubmitResponse

_ALLOWED_MSGPACK_TYPES: tuple[type[Any], ...] = (
    AgentAnswer,
    AnalyticsResearchReport,
    ApprovalResolutionSummary,
    ConversationMemorySummary,
    KnowledgeCitationItem,
    KnowledgeQaResult,
    OrderDiagnosticItem,
    OrderQueryResult,
    PendingPriceChangePlan,
    PendingPromotionPlan,
    PendingRefundPlan,
    PriceChangeContext,
    PriceChangePreview,
    PriceChangeSubmitResponse,
    PromotionContext,
    PromotionPreview,
    PromotionSubmitResponse,
    QueryIntent,
    RefundContext,
    RefundPreview,
    RefundSubmitResponse,
    ResearchActionHint,
    ResearchContext,
    ResearchToolTraceItem,
    Role,
    SkuSales,
    ToolCallRecord,
)


def build_checkpoint_serializer() -> JsonPlusSerializer:
    allowlist = [(cls.__module__, cls.__name__) for cls in _ALLOWED_MSGPACK_TYPES]
    return JsonPlusSerializer(allowed_msgpack_modules=allowlist)


def _to_json_safe(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    try:
        serialized = json.dumps(data, ensure_ascii=False, default=str)
        parsed = json.loads(serialized)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _matches_filter(metadata_json: dict[str, Any] | None, filter_dict: dict[str, Any] | None) -> bool:
    if not filter_dict:
        return True
    if not metadata_json:
        return False
    for key, expected in filter_dict.items():
        if metadata_json.get(key) != expected:
            return False
    return True


class PostgresCheckpointSaver(BaseCheckpointSaver[str]):
    """基于现有 SQLAlchemy + asyncpg 会话工厂的 LangGraph 异步 PostgreSQL Checkpointer。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        super().__init__(serde=build_checkpoint_serializer())
        self._session_factory = session_factory

    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(str(current).split(".")[0])
        next_v = current_v + 1
        next_h = random.random()
        return f"{next_v:032}.{next_h:016}"

    def _row_to_tuple(
        self,
        row: LangGraphCheckpoint,
        writes: list[LangGraphCheckpointWrite],
    ) -> CheckpointTuple:
        config: RunnableConfig = {
            "configurable": {
                "thread_id": row.thread_id,
                "checkpoint_ns": row.checkpoint_ns,
                "checkpoint_id": row.checkpoint_id,
            }
        }
        parent_config: RunnableConfig | None = None
        if row.parent_checkpoint_id:
            parent_config = {
                "configurable": {
                    "thread_id": row.thread_id,
                    "checkpoint_ns": row.checkpoint_ns,
                    "checkpoint_id": row.parent_checkpoint_id,
                }
            }
        checkpoint = cast(
            Checkpoint,
            self.serde.loads_typed((row.checkpoint_type, row.checkpoint_blob)),
        )
        metadata = cast(
            CheckpointMetadata,
            self.serde.loads_typed((row.metadata_type, row.metadata_blob)),
        )
        pending_writes = [
            (
                w.task_id,
                w.channel,
                self.serde.loads_typed((w.value_type, w.value_blob)),
            )
            for w in writes
        ]
        return CheckpointTuple(
            config=config,
            checkpoint=checkpoint,
            metadata=metadata,
            parent_config=parent_config,
            pending_writes=pending_writes,
        )

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = get_checkpoint_id(config)

        async with self._session_factory() as session:
            stmt = select(LangGraphCheckpoint).where(
                LangGraphCheckpoint.thread_id == thread_id,
                LangGraphCheckpoint.checkpoint_ns == checkpoint_ns,
            )
            if checkpoint_id:
                stmt = stmt.where(LangGraphCheckpoint.checkpoint_id == checkpoint_id)
            else:
                stmt = stmt.order_by(LangGraphCheckpoint.id.desc()).limit(1)

            row = await session.scalar(stmt)
            if row is None:
                return None

            writes = list(
                await session.scalars(
                    select(LangGraphCheckpointWrite)
                    .where(
                        LangGraphCheckpointWrite.thread_id == row.thread_id,
                        LangGraphCheckpointWrite.checkpoint_ns == row.checkpoint_ns,
                        LangGraphCheckpointWrite.checkpoint_id == row.checkpoint_id,
                    )
                    .order_by(LangGraphCheckpointWrite.task_id.asc(), LangGraphCheckpointWrite.idx.asc())
                )
            )
            return self._row_to_tuple(row, writes)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        async with self._session_factory() as session:
            stmt = select(LangGraphCheckpoint)
            if config is not None:
                configurable = config.get("configurable", {})
                if "thread_id" in configurable:
                    stmt = stmt.where(LangGraphCheckpoint.thread_id == str(configurable["thread_id"]))
                if "checkpoint_ns" in configurable:
                    stmt = stmt.where(
                        LangGraphCheckpoint.checkpoint_ns == str(configurable["checkpoint_ns"])
                    )
                checkpoint_id = get_checkpoint_id(config)
                if checkpoint_id:
                    stmt = stmt.where(LangGraphCheckpoint.checkpoint_id == checkpoint_id)

            if before is not None:
                before_id = get_checkpoint_id(before)
                if before_id:
                    before_row_id = await session.scalar(
                        select(LangGraphCheckpoint.id)
                        .where(LangGraphCheckpoint.checkpoint_id == before_id)
                        .order_by(LangGraphCheckpoint.id.desc())
                        .limit(1)
                    )
                    if before_row_id is not None:
                        stmt = stmt.where(LangGraphCheckpoint.id < before_row_id)

            stmt = stmt.order_by(LangGraphCheckpoint.id.desc())
            rows = list(await session.scalars(stmt))

            matched: list[LangGraphCheckpoint] = []
            for row in rows:
                if not _matches_filter(row.metadata_json, filter):
                    continue
                matched.append(row)
                if limit is not None and len(matched) >= limit:
                    break

            if not matched:
                return

            checkpoint_ids = [r.checkpoint_id for r in matched]
            thread_ids = list({r.thread_id for r in matched})
            all_writes = list(
                await session.scalars(
                    select(LangGraphCheckpointWrite)
                    .where(
                        LangGraphCheckpointWrite.thread_id.in_(thread_ids),
                        LangGraphCheckpointWrite.checkpoint_id.in_(checkpoint_ids),
                    )
                    .order_by(LangGraphCheckpointWrite.task_id.asc(), LangGraphCheckpointWrite.idx.asc())
                )
            )
            writes_by_key: dict[tuple[str, str, str], list[LangGraphCheckpointWrite]] = {}
            for write in all_writes:
                key = (write.thread_id, write.checkpoint_ns, write.checkpoint_id)
                writes_by_key.setdefault(key, []).append(write)

            tuples = [
                self._row_to_tuple(
                    row,
                    writes_by_key.get((row.thread_id, row.checkpoint_ns, row.checkpoint_id), []),
                )
                for row in matched
            ]

        for item in tuples:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        del new_versions
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = str(checkpoint["id"])
        parent_checkpoint_id = configurable.get("checkpoint_id")

        checkpoint_type, checkpoint_blob = self.serde.dumps_typed(checkpoint)
        merged_metadata = get_checkpoint_metadata(config, metadata)
        metadata_type, metadata_blob = self.serde.dumps_typed(merged_metadata)
        metadata_json = _to_json_safe(dict(merged_metadata))

        async with self._session_factory.begin() as session:
            stmt = pg_insert(LangGraphCheckpoint).values(
                thread_id=thread_id,
                checkpoint_ns=checkpoint_ns,
                checkpoint_id=checkpoint_id,
                parent_checkpoint_id=str(parent_checkpoint_id) if parent_checkpoint_id else None,
                checkpoint_type=checkpoint_type,
                checkpoint_blob=checkpoint_blob,
                metadata_type=metadata_type,
                metadata_blob=metadata_blob,
                metadata_json=metadata_json,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_lg_checkpoints_thread_ns_id",
                set_={
                    "parent_checkpoint_id": stmt.excluded.parent_checkpoint_id,
                    "checkpoint_type": stmt.excluded.checkpoint_type,
                    "checkpoint_blob": stmt.excluded.checkpoint_blob,
                    "metadata_type": stmt.excluded.metadata_type,
                    "metadata_blob": stmt.excluded.metadata_blob,
                    "metadata_json": stmt.excluded.metadata_json,
                },
            )
            await session.execute(stmt)

        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        if not writes:
            return
        configurable = config.get("configurable", {})
        thread_id = str(configurable["thread_id"])
        checkpoint_ns = str(configurable.get("checkpoint_ns", ""))
        checkpoint_id = str(configurable["checkpoint_id"])

        rows_to_upsert: list[dict[str, Any]] = []
        rows_to_insert_once: list[dict[str, Any]] = []
        for idx, (channel, value) in enumerate(writes):
            value_type, value_blob = self.serde.dumps_typed(value)
            mapped_idx = WRITES_IDX_MAP.get(channel, idx)
            payload = {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint_id,
                "task_id": task_id,
                "task_path": task_path,
                "idx": mapped_idx,
                "channel": channel,
                "value_type": value_type,
                "value_blob": value_blob,
            }
            if channel in WRITES_IDX_MAP:
                rows_to_upsert.append(payload)
            else:
                rows_to_insert_once.append(payload)

        async with self._session_factory.begin() as session:
            if rows_to_insert_once:
                stmt_once = pg_insert(LangGraphCheckpointWrite).values(rows_to_insert_once)
                stmt_once = stmt_once.on_conflict_do_nothing(constraint="uq_lg_writes_key")
                await session.execute(stmt_once)
            if rows_to_upsert:
                stmt_upsert = pg_insert(LangGraphCheckpointWrite).values(rows_to_upsert)
                stmt_upsert = stmt_upsert.on_conflict_do_update(
                    constraint="uq_lg_writes_key",
                    set_={
                        "channel": stmt_upsert.excluded.channel,
                        "value_type": stmt_upsert.excluded.value_type,
                        "value_blob": stmt_upsert.excluded.value_blob,
                        "task_path": stmt_upsert.excluded.task_path,
                    },
                )
                await session.execute(stmt_upsert)

    async def adelete_thread(self, thread_id: str) -> None:
        await self.adelete_threads([thread_id])

    async def adelete_threads(self, thread_ids: Sequence[str]) -> None:
        cleaned = [str(tid) for tid in thread_ids if tid]
        if not cleaned:
            return
        async with self._session_factory.begin() as session:
            await session.execute(
                delete(LangGraphCheckpointWrite).where(
                    LangGraphCheckpointWrite.thread_id.in_(cleaned)
                )
            )
            await session.execute(
                delete(LangGraphCheckpoint).where(LangGraphCheckpoint.thread_id.in_(cleaned))
            )

    async def arename_thread(self, old_thread_id: str, new_thread_id: str) -> None:
        if old_thread_id == new_thread_id:
            return
        async with self._session_factory.begin() as session:
            await session.execute(
                update(LangGraphCheckpointWrite)
                .where(LangGraphCheckpointWrite.thread_id == old_thread_id)
                .values(thread_id=new_thread_id)
            )
            await session.execute(
                update(LangGraphCheckpoint)
                .where(LangGraphCheckpoint.thread_id == old_thread_id)
                .values(thread_id=new_thread_id)
            )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        raise NotImplementedError("PostgresCheckpointSaver only supports async methods.")

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        raise NotImplementedError("PostgresCheckpointSaver only supports async methods.")

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        raise NotImplementedError("PostgresCheckpointSaver only supports async methods.")

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        raise NotImplementedError("PostgresCheckpointSaver only supports async methods.")

    def delete_thread(self, thread_id: str) -> None:
        raise NotImplementedError("PostgresCheckpointSaver only supports async methods.")
