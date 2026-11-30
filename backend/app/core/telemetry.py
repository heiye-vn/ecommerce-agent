import json
import logging
import os
import re
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.core.config import AppSettings

_TRACE_ID_VAR: ContextVar[str | None] = ContextVar("commerce_agent_trace_id", default=None)
_VALID_TRACE_RE = re.compile(r"^[A-Za-z0-9._-]{4,64}$")
_SENSITIVE_KEY_WORDS = ("password", "secret", "token", "api_key", "authorization", "cookie")


def generate_trace_id() -> str:
    return f"tr-{uuid4().hex[:16]}"


def sanitize_trace_id(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if _VALID_TRACE_RE.fullmatch(cleaned):
        return cleaned
    return None


def get_trace_id() -> str | None:
    return _TRACE_ID_VAR.get()


def bind_trace_id(trace_id: str | None) -> Token[str | None]:
    return _TRACE_ID_VAR.set(sanitize_trace_id(trace_id) or generate_trace_id())


def reset_trace_id(token: Token[str | None]) -> None:
    _TRACE_ID_VAR.reset(token)


def _scrub_fields(fields: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, val in fields.items():
        lowered = key.lower()
        if any(word in lowered for word in _SENSITIVE_KEY_WORDS):
            continue
        cleaned[key] = val
    return cleaned


def log_json_event(
    target_logger: logging.Logger,
    level: int,
    event: str,
    **fields: Any,
) -> None:
    payload = {
        "ts": datetime.now(UTC).isoformat(),
        "event": event,
        "trace_id": get_trace_id(),
        **_scrub_fields(fields),
    }
    target_logger.log(level, json.dumps(payload, ensure_ascii=False, default=str))


def configure_optional_telemetry(settings: AppSettings) -> dict[str, bool]:
    """按 .env 可选启用 OpenTelemetry 与 LangSmith，未配置或缺少依赖时零侵入降级。"""
    status = {"otel": False, "langsmith": False}
    if settings.langsmith_tracing:
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        status["langsmith"] = True

    if settings.otel_exporter_otlp_endpoint:
        try:
            from opentelemetry import trace
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            provider = TracerProvider(resource=Resource.create({"service.name": "commerce-agent-backend"}))
            provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint))
            )
            trace.set_tracer_provider(provider)
            status["otel"] = True
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "OpenTelemetry optional setup skipped: %s",
                type(exc).__name__,
            )
    return status
