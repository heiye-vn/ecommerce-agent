import math
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.rag.embeddings import EmbeddingClient
from app.agent.rag.rerank import RerankClient
from app.agent.rag.retriever import RetrievalMode, RetrievedChunk, hybrid_retrieve
from app.models.org import Role


def compute_recall_at_k(hits: Sequence[bool], total_relevant: int, k: int) -> float:
    """计算 Recall@K：若基准本身无相关文档（RBAC 负例），零命中返回 1.0，否则 0.0。"""
    if k <= 0:
        return 0.0
    if total_relevant <= 0:
        return 1.0 if not any(hits[:k]) else 0.0
    hit_count = sum(1 for flag in hits[:k] if flag)
    return round(min(1.0, hit_count / total_relevant), 4)


def compute_mrr_at_k(hits: Sequence[bool], k: int) -> float:
    """计算 MRR@K（首个命中排名的倒数）。"""
    if k <= 0:
        return 0.0
    for rank, flag in enumerate(hits[:k], start=1):
        if flag:
            return round(1.0 / rank, 4)
    return 0.0


def compute_ndcg_at_k(hits: Sequence[bool], total_relevant: int, k: int) -> float:
    """计算二值相关性 NDCG@K。"""
    if k <= 0:
        return 0.0
    if total_relevant <= 0:
        return 1.0 if not any(hits[:k]) else 0.0
    dcg = 0.0
    for idx, flag in enumerate(hits[:k], start=1):
        if flag:
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(total_relevant, k)
    idcg = sum(1.0 / math.log2(idx + 1) for idx in range(1, ideal_hits + 1))
    if idcg <= 0.0:
        return 0.0
    return round(dcg / idcg, 4)


@dataclass(frozen=True)
class RagCaseResult:
    case_id: str
    query: str
    mode: RetrievalMode
    recall_at_1: float
    recall_at_k: float
    mrr_at_k: float
    ndcg_at_k: float
    rbac_violation: bool
    latency_ms: int
    returned_targets: list[str]


@dataclass(frozen=True)
class RagStrategyMetrics:
    mode: RetrievalMode
    total_cases: int
    positive_cases: int
    recall_at_1: float
    recall_at_k: float
    mrr_at_k: float
    ndcg_at_k: float
    rbac_violation_count: int
    avg_latency_ms: float
    case_results: list[RagCaseResult]


def _parse_roles(raw_roles: list[str] | None) -> list[Role]:
    if not raw_roles:
        return [Role.OPERATOR]
    roles: list[Role] = []
    for item in raw_roles:
        try:
            roles.append(Role(item))
        except ValueError:
            continue
    return roles or [Role.OPERATOR]


def _chunk_matches_targets(chunk: RetrievedChunk, expected_targets: list[dict[str, str]]) -> bool:
    for target in expected_targets:
        doc_no = target.get("doc_no")
        section_contains = target.get("section_contains")
        if doc_no and chunk.doc_no != doc_no:
            continue
        if section_contains and section_contains not in chunk.section_title:
            continue
        return True
    return False


async def run_rag_ablation(
    session: AsyncSession,
    *,
    organization_id: int,
    shop_id: int,
    cases: list[dict[str, Any]],
    embedding_client: EmbeddingClient | None,
    rerank_client: RerankClient | None,
    embedding_model: str,
    embedding_dim: int,
    k: int = 3,
    modes: Sequence[RetrievalMode] = ("vector_only", "lexical_only", "rrf", "rrf_rerank"),
) -> list[RagStrategyMetrics]:
    """针对同一知识库与基准评测集，运行四路 RAG 检索消融并汇总 IR 指标。"""
    strategies: list[RagStrategyMetrics] = []
    for mode in modes:
        case_results: list[RagCaseResult] = []
        for case in cases:
            query = str(case["query"])
            actor_roles = _parse_roles(case.get("actor_roles"))
            expected_targets = list(case.get("expected_targets") or [])
            forbidden_doc_nos = set(case.get("forbidden_doc_nos") or [])
            total_relevant = len(expected_targets)

            started = perf_counter()
            outcome = await hybrid_retrieve(
                session,
                organization_id=organization_id,
                shop_id=shop_id,
                actor_roles=actor_roles,
                query=query,
                embedding_client=embedding_client,
                rerank_client=rerank_client,
                embedding_model=embedding_model,
                embedding_dim=embedding_dim,
                top_n=k,
                mode=mode,
            )
            elapsed_ms = int((perf_counter() - started) * 1000)

            hits: list[bool] = []
            seen_targets: set[tuple[str, str]] = set()
            rbac_violation = False
            returned_labels: list[str] = []
            for item in outcome.items:
                returned_labels.append(f"{item.doc_no}:{item.section_title}")
                if item.doc_no in forbidden_doc_nos:
                    rbac_violation = True
                matched = False
                for target in expected_targets:
                    key = (str(target.get("doc_no") or ""), str(target.get("section_contains") or ""))
                    if key in seen_targets:
                        continue
                    if _chunk_matches_targets(item, [target]):
                        seen_targets.add(key)
                        matched = True
                        break
                hits.append(matched)

            r1 = compute_recall_at_k(hits, total_relevant, 1) if total_relevant > 0 else compute_recall_at_k(hits, 0, k)
            rk = compute_recall_at_k(hits, total_relevant, k)
            mrr = compute_mrr_at_k(hits, k) if total_relevant > 0 else (1.0 if not hits else 0.0)
            ndcg = compute_ndcg_at_k(hits, total_relevant, k)
            case_results.append(
                RagCaseResult(
                    case_id=str(case["id"]),
                    query=query,
                    mode=mode,
                    recall_at_1=r1,
                    recall_at_k=rk,
                    mrr_at_k=mrr,
                    ndcg_at_k=ndcg,
                    rbac_violation=rbac_violation,
                    latency_ms=elapsed_ms,
                    returned_targets=returned_labels,
                )
            )

        positive_results = [
            cr for cr, raw in zip(case_results, cases, strict=True) if raw.get("expected_targets")
        ]
        denom = len(positive_results) or 1
        strategies.append(
            RagStrategyMetrics(
                mode=mode,
                total_cases=len(case_results),
                positive_cases=len(positive_results),
                recall_at_1=round(sum(c.recall_at_1 for c in positive_results) / denom, 4),
                recall_at_k=round(sum(c.recall_at_k for c in positive_results) / denom, 4),
                mrr_at_k=round(sum(c.mrr_at_k for c in positive_results) / denom, 4),
                ndcg_at_k=round(sum(c.ndcg_at_k for c in positive_results) / denom, 4),
                rbac_violation_count=sum(1 for c in case_results if c.rbac_violation),
                avg_latency_ms=round(
                    sum(c.latency_ms for c in case_results) / (len(case_results) or 1), 1
                ),
                case_results=case_results,
            )
        )
    return strategies


def format_rag_ablation_markdown(strategies: Sequence[RagStrategyMetrics], *, k: int) -> str:
    lines = [
        f"\n## RAG 四路检索消融评测汇总（Top-{k}）\n",
        f"| 检索策略 | 样本数（正例） | Recall@1 | Recall@{k} | MRR@{k} | NDCG@{k} | RBAC 越权数 | 平均耗时(ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in strategies:
        lines.append(
            f"| `{s.mode}` | {s.total_cases} ({s.positive_cases}) | "
            f"{s.recall_at_1:.4f} | {s.recall_at_k:.4f} | {s.mrr_at_k:.4f} | "
            f"{s.ndcg_at_k:.4f} | {s.rbac_violation_count} | {s.avg_latency_ms} |"
        )
    return "\n".join(lines)
