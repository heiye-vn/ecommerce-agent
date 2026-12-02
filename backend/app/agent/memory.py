import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.llm_gateway import get_chat_client
from app.core.config import AppSettings
from app.schemas.agent import ConversationMemorySummary

logger = logging.getLogger(__name__)

DEFAULT_SLIDING_WINDOW_MESSAGES = 6
DEFAULT_SUMMARIZE_THRESHOLD_MESSAGES = 8
MAX_SUMMARY_CHARS = 900

_ENTITY_PATTERN = re.compile(
    r"\b(?:SKU|ORD|DEMO|APR|PRM|PRC|RFD|JOB|DOC)-[A-Za-z0-9_-]+\b",
    re.IGNORECASE,
)


def extract_business_entities(texts: Sequence[str]) -> list[str]:
    """从对话消息与既有摘要中提取核心业务编号（去重保序）。"""
    seen: set[str] = set()
    entities: list[str] = []
    for text in texts:
        for match in _ENTITY_PATTERN.finditer(text or ""):
            token = match.group(0).upper()
            if token not in seen:
                seen.add(token)
                entities.append(token)
    return entities


def estimate_tokens(text: str) -> int:
    """中英文混合近似 Token 估算。"""
    if not text:
        return 0
    cjk_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other_chars = max(0, len(text) - cjk_chars)
    return max(1, cjk_chars + (other_chars + 3) // 4)


def _compact_snippet(text: str, limit: int = 64) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: limit - 1]}…"


def _build_deterministic_summary(
    *,
    existing_text: str,
    overflow_messages: Sequence[tuple[str, str]],
    merged_entities: Sequence[str],
) -> str:
    bullet_lines: list[str] = []
    if existing_text.strip():
        bullet_lines.append(existing_text.strip())
    for role, content in overflow_messages:
        role_label = "运营" if role == "user" else "Agent"
        snippet = _compact_snippet(content, limit=72)
        if snippet:
            bullet_lines.append(f"- {role_label}：{snippet}")

    combined = "\n".join(bullet_lines)
    if len(combined) > MAX_SUMMARY_CHARS:
        kept_lines = bullet_lines[-8:]
        entity_header = f"关键业务实体：{'、'.join(merged_entities[:12])}" if merged_entities else ""
        prefix = f"{entity_header}\n" if entity_header else ""
        combined = f"{prefix}" + "\n".join(kept_lines)
        if len(combined) > MAX_SUMMARY_CHARS:
            combined = f"{combined[: MAX_SUMMARY_CHARS - 1]}…"
    return combined


async def build_incremental_memory_summary(
    *,
    existing_summary: ConversationMemorySummary | None,
    overflow_messages: Sequence[tuple[str, str]],
    total_summarized_count: int,
    window_size: int = DEFAULT_SLIDING_WINDOW_MESSAGES,
    settings: AppSettings | None = None,
    use_llm: bool = False,
) -> ConversationMemorySummary:
    """将滑出滑动窗口的早期消息增量压缩并与既有摘要合并，强制保留业务实体。"""
    prior_text = existing_summary.summary_text if existing_summary is not None else ""
    prior_entities = list(existing_summary.key_entities) if existing_summary is not None else []
    new_entities = extract_business_entities([content for _role, content in overflow_messages])
    merged_entities = list(dict.fromkeys([*prior_entities, *new_entities]))

    summary_text = _build_deterministic_summary(
        existing_text=prior_text,
        overflow_messages=overflow_messages,
        merged_entities=merged_entities,
    )

    if use_llm and overflow_messages:
        client_info = get_chat_client(settings)
        if client_info is not None:
            client, _provider, _model = client_info
            turn_block = "\n".join(
                f"- [{'运营' if role == 'user' else 'Agent'}] {_compact_snippet(content, limit=180)}"
                for role, content in overflow_messages
            )
            prompt = [
                SystemMessage(
                    content=(
                        "你是电商运营长对话记忆压缩器。请将「既有摘要」和「新增早期对话」增量合并"
                        "为 3~6 条精炼中文要点。\n"
                        "硬性要求：\n"
                        "1. 必须原样保留所有 SKU/ORD/APR/PRM/PRC/RFD/DOC 等业务编号；\n"
                        "2. 保留已生成的预览结论、审批单状态与待补全条件；\n"
                        "3. 严禁编造任何未出现的数据，总字数不超过 300 字。"
                    )
                ),
                HumanMessage(
                    content=(
                        f"既有摘要：\n{prior_text or '（无）'}\n\n"
                        f"新增滑出窗口的对话：\n{turn_block}"
                    )
                ),
            ]
            try:
                msg = await client.ainvoke(prompt)
                raw = getattr(msg, "content", "")
                if isinstance(raw, str) and raw.strip():
                    candidate = raw.strip()
                    missing = [ent for ent in merged_entities if ent not in candidate.upper()]
                    if missing:
                        candidate = f"{candidate}\n关联实体：{'、'.join(missing)}"
                    summary_text = candidate[:MAX_SUMMARY_CHARS]
            except Exception as exc:
                logger.warning("LLM memory summarization degraded to rule summary: %s", type(exc).__name__)

    prior_tokens = estimate_tokens(prior_text)
    raw_overflow_tokens = sum(estimate_tokens(content) for _role, content in overflow_messages)
    new_tokens = estimate_tokens(summary_text)
    delta_saved = max(0, (prior_tokens + raw_overflow_tokens) - new_tokens)
    total_saved = (existing_summary.estimated_tokens_saved if existing_summary else 0) + delta_saved

    return ConversationMemorySummary(
        summary_text=summary_text,
        summarized_message_count=total_summarized_count,
        window_size=window_size,
        key_entities=merged_entities,
        estimated_tokens_saved=total_saved,
        updated_at=datetime.now(UTC),
    )
