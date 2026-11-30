import asyncio
import inspect
import json
import logging
from collections.abc import Callable
from typing import Any, Literal

from aio_pika.abc import AbstractIncomingMessage, AbstractQueue
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import BusinessClock
from app.core.config import AppSettings
from app.core.db import create_database_engine, create_session_factory
from app.core.telemetry import bind_trace_id, reset_trace_id
from app.services.jobs import (
    FaultInjector,
    TransientJobError,
    execute_job_in_transaction,
    record_job_dead_letter,
    record_job_transient_failure,
)
from app.services.sandbox import consume_worker_fault_rule
from app.workers.topology import TopologyConfig, connect_rabbitmq, declare_topology

logger = logging.getLogger(__name__)

AfterCommitHook = Callable[[AbstractIncomingMessage], Any]


def classify_job_error(exc: Exception) -> Literal["transient", "non_retryable"]:
    """区分数据库/网络暂态错误（走退避重试）与不可恢复异常（直接进 DLQ）。"""
    if isinstance(
        exc,
        (
            TransientJobError,
            OperationalError,
            InterfaceError,
            SQLAlchemyTimeoutError,
            TimeoutError,
            ConnectionError,
            OSError,
        ),
    ):
        return "transient"
    if isinstance(exc, DBAPIError) and exc.connection_invalidated:
        return "transient"
    return "non_retryable"


def _format_error_message(exc: Exception) -> str:
    if isinstance(exc, TransientJobError):
        return str(exc) or type(exc).__name__
    detail = str(exc).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


async def handle_incoming_message(
    message: AbstractIncomingMessage,
    session_factory: async_sessionmaker[AsyncSession],
    clock: BusinessClock,
    *,
    fault_injector: FaultInjector | None = None,
    after_commit_hook: AfterCommitHook | None = None,
    backoff_base_seconds: int = 5,
) -> str:
    try:
        payload = json.loads(message.body.decode("utf-8"))
        job_id = int(payload["job_id"])
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        logger.warning("Rejecting malformed message to DLQ: message_id=%s", message.message_id)
        await message.reject(requeue=False)
        return "malformed"

    trace_token = bind_trace_id(
        payload.get("trace_id") if isinstance(payload.get("trace_id"), str) else None
    )
    try:
        active_fault_injector = fault_injector
        if active_fault_injector is None:
            scenario = await consume_worker_fault_rule(session_factory, job_id=job_id)
            if scenario == "worker_transient_error":
                def _raise_transient(_job: Any) -> None:
                    raise TransientJobError("沙箱注入：Worker 暂态故障（模拟依赖超时）")

                active_fault_injector = _raise_transient
            elif scenario == "worker_non_retryable_error":
                def _raise_fatal(_job: Any) -> None:
                    raise RuntimeError("沙箱注入：Worker 不可恢复异常")

                active_fault_injector = _raise_fatal

        try:
            async with session_factory.begin() as session:
                status, _msg = await execute_job_in_transaction(
                    session,
                    job_id=job_id,
                    clock=clock,
                    fault_injector=active_fault_injector,
                )
        except Exception as exc:
            error_text = _format_error_message(exc)
            if classify_job_error(exc) == "transient":
                logger.warning(
                    "Transient job error encountered: job_id=%s error=%s",
                    job_id,
                    error_text,
                )
                try:
                    async with session_factory.begin() as failure_session:
                        outcome = await record_job_transient_failure(
                            failure_session,
                            job_id=job_id,
                            error_message=error_text,
                            backoff_base_seconds=backoff_base_seconds,
                        )
                except Exception:
                    logger.exception(
                        "Failed to persist transient failure; requeuing message_id=%s job_id=%s",
                        message.message_id,
                        job_id,
                    )
                    await message.nack(requeue=True)
                    return "requeued"

                if outcome == "retrying":
                    await message.ack()
                    return "retrying"
                await message.reject(requeue=False)
                return "dead_lettered"

            logger.exception(
                "Non-retryable job error, routing to DLQ: job_id=%s error=%s",
                job_id,
                error_text,
            )
            try:
                async with session_factory.begin() as failure_session:
                    await record_job_dead_letter(
                        failure_session,
                        job_id=job_id,
                        error_message=error_text,
                        classification="non_retryable",
                    )
            except Exception:
                logger.exception(
                    "Failed to persist dead-letter state before rejecting message_id=%s job_id=%s",
                    message.message_id,
                    job_id,
                )
            await message.reject(requeue=False)
            return "dead_lettered"

        if after_commit_hook is not None:
            hook_result = after_commit_hook(message)
            if inspect.isawaitable(hook_result):
                await hook_result
            return "after_commit_hook"

        await message.ack()
        return status
    finally:
        reset_trace_id(trace_token)


async def consume_queue(
    queue: AbstractQueue,
    session_factory: async_sessionmaker[AsyncSession],
    clock: BusinessClock,
) -> None:
    """消费单个队列并隔离单条消息的意外异常，避免单条毒消息击穿消费协程。"""
    async with queue.iterator() as queue_iter:
        async for incoming in queue_iter:
            try:
                await handle_incoming_message(incoming, session_factory, clock)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Unhandled error while consuming queue=%s message_id=%s",
                    queue.name,
                    incoming.message_id,
                )
                try:
                    await incoming.reject(requeue=False)
                except Exception:
                    logger.exception(
                        "Failed to reject poisoned message: queue=%s message_id=%s",
                        queue.name,
                        incoming.message_id,
                    )


async def run_consumer(prefetch_count: int = 10) -> None:
    settings = AppSettings.load()
    clock = BusinessClock(settings.sandbox_business_date)
    engine = create_database_engine(settings.require_database_url())
    session_factory = create_session_factory(engine)
    connection = await connect_rabbitmq(settings.require_rabbitmq_url())
    try:
        async with connection:
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=prefetch_count)
            topology = await declare_topology(channel, TopologyConfig.production())
            queues: list[AbstractQueue] = [topology.queue]
            if topology.refund_queue is not None:
                queues.append(topology.refund_queue)
            if topology.price_change_queue is not None:
                queues.append(topology.price_change_queue)
            logger.info("Consumer worker started: queues=%s", [q.name for q in queues])

            await asyncio.gather(*(consume_queue(queue, session_factory, clock) for queue in queues))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run_consumer())
    except KeyboardInterrupt:
        pass
