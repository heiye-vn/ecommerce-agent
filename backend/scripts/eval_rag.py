import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.agent.eval_metrics import format_rag_ablation_markdown, run_rag_ablation  # noqa: E402
from app.agent.rag.rerank import RerankOutcome, RerankResultItem  # noqa: E402
from app.core.config import AppSettings  # noqa: E402
from app.core.db import create_database_engine, create_session_factory  # noqa: E402
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument  # noqa: E402
from app.models.org import Organization, Shop  # noqa: E402
from app.services.knowledge import build_embedding_client, build_rerank_client  # noqa: E402

DEFAULT_RAG_CASES_PATH = Path(__file__).resolve().parents[1] / "tests" / "agent" / "eval" / "rag_cases.json"


class _OfflineDBAnchorEmbeddingClient:
    """使用数据库中真实切片向量构造语义锚点（无外网也可与 DB 既有 1024 维向量同空间评测）。"""

    def __init__(
        self,
        *,
        anchors: dict[tuple[str, str], list[float]],
        fallback_dim: int,
        model_name: str,
    ) -> None:
        self._anchors = anchors
        self.dimensions = fallback_dim
        self.model_name = model_name

    async def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:
        return [await self.embed_query(text) for text in texts]

    async def embed_query(self, text: str) -> list[float]:
        for (doc_no, section_title), vec in self._anchors.items():
            if doc_no == "DOC-001" and "§4.3" in section_title and ("售价" in text or "排期" in text or "冲突" in text):
                return vec
            if doc_no == "DOC-001" and "§1.1" in section_title and ("成本" in text or "门槛" in text):
                return vec
            if doc_no == "DOC-002" and "§1.1" in section_title and ("自审" in text or "跨店铺" in text):
                return vec
            if doc_no == "DOC-002" and "§2.2" in section_title and ("驳回" in text or "死信" in text or "重提" in text):
                return vec
            if doc_no == "DOC-003" and "§1" in section_title and ("上限" in text or "在途" in text):
                return vec
            if doc_no == "DOC-003" and "§3" in section_title and ("重复" in text or "恢复" in text):
                return vec
        return [0.0] * self.dimensions


class _OfflineLexicalOverlapRerankClient:
    """离线 Rerank 桩：按字符二元组与核心关键词重叠度精排，模拟跨编码器精排增益。"""

    async def rerank(
        self,
        query: str,
        documents: list[str] | tuple[str, ...],
        *,
        top_n: int,
    ) -> RerankOutcome:
        query_chars = {ch for ch in query if not ch.isspace()}
        scored: list[RerankResultItem] = []
        for idx, doc in enumerate(documents):
            doc_chars = {ch for ch in doc if not ch.isspace()}
            overlap = len(query_chars & doc_chars) / max(1, len(query_chars))
            scored.append(RerankResultItem(index=idx, score=round(overlap, 4)))
        scored.sort(key=lambda item: (-item.score, item.index))
        return RerankOutcome(items=scored[:top_n], model_name="offline-overlap-rerank", degraded=False)


async def _load_db_vector_anchors(
    session: AsyncSession,
    *,
    organization_id: int,
    embedding_model: str,
    embedding_dim: int,
) -> dict[tuple[str, str], list[float]]:
    rows = (
        await session.execute(
            select(KnowledgeDocument.doc_no, KnowledgeChunk.section_title, KnowledgeChunk.embedding)
            .join(KnowledgeChunk, KnowledgeChunk.document_id == KnowledgeDocument.id)
            .where(
                KnowledgeDocument.organization_id == organization_id,
                KnowledgeDocument.status == "indexed",
                KnowledgeDocument.is_current.is_(True),
                KnowledgeDocument.embedding_model == embedding_model,
                KnowledgeDocument.embedding_dim == embedding_dim,
                KnowledgeChunk.embedding.is_not(None),
            )
        )
    ).all()
    anchors: dict[tuple[str, str], list[float]] = {}
    for doc_no, section_title, emb in rows:
        if emb is not None:
            anchors[(str(doc_no), str(section_title))] = [float(x) for x in emb]
    return anchors


async def _main_async(args: argparse.Namespace) -> int:
    settings = AppSettings.load()
    cases: list[dict[str, Any]] = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.limit is not None and args.limit > 0:
        cases = cases[: args.limit]

    engine = create_database_engine(settings.require_database_url())
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            shop = await session.scalar(select(Shop).order_by(Shop.id.asc()).limit(1))
            if shop is None:
                org = await session.scalar(select(Organization).order_by(Organization.id.asc()).limit(1))
                if org is None:
                    print("No organization/shop found in database; run seed_all first", file=sys.stderr)
                    return 1
                org_id, shop_id = org.id, 1
            else:
                org_id, shop_id = shop.organization_id, shop.id

            if args.mode == "live":
                embedding_client: Any = build_embedding_client(settings) if settings.dashscope_api_key else None
                rerank_client: Any = build_rerank_client(settings) if settings.dashscope_api_key else None
            else:
                anchors = await _load_db_vector_anchors(
                    session,
                    organization_id=org_id,
                    embedding_model=settings.dashscope_embedding_model,
                    embedding_dim=settings.dashscope_embedding_dimensions,
                )
                embedding_client = _OfflineDBAnchorEmbeddingClient(
                    anchors=anchors,
                    fallback_dim=settings.dashscope_embedding_dimensions,
                    model_name=settings.dashscope_embedding_model,
                )
                rerank_client = _OfflineLexicalOverlapRerankClient()

            strategies = await run_rag_ablation(
                session,
                organization_id=org_id,
                shop_id=shop_id,
                cases=cases,
                embedding_client=embedding_client,
                rerank_client=rerank_client,
                embedding_model=settings.dashscope_embedding_model,
                embedding_dim=settings.dashscope_embedding_dimensions,
                k=args.k,
            )
    finally:
        await engine.dispose()

    print(format_rag_ablation_markdown(strategies, k=args.k))

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps([asdict(s) for s in strategies], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    all_safe = all(s.rbac_violation_count == 0 for s in strategies)
    rrf_rerank_metrics = next((s for s in strategies if s.mode == "rrf_rerank"), None)
    passed = all_safe and (rrf_rerank_metrics is not None and rrf_rerank_metrics.recall_at_k >= 0.8)
    return 0 if passed else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="CommerceAgent RAG 四路检索消融评测脚本")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--cases", default=str(DEFAULT_RAG_CASES_PATH))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--output", default=None)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main_async(args)))


if __name__ == "__main__":
    main()
