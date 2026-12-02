import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.agent.judge import AnswerJudgeScore, judge_agent_answer  # noqa: E402
from app.agent.llm_gateway import ModelUnavailable, classify_with_metadata, clear_client_cache  # noqa: E402
from app.core.config import SUPPORTED_LLM_PROVIDERS, AppSettings  # noqa: E402
from app.schemas.agent import QueryIntent  # noqa: E402

DEFAULT_CASES_PATH = Path(__file__).resolve().parents[1] / "tests" / "agent" / "eval" / "cases.json"
DEFAULT_JUDGE_CASES_PATH = Path(__file__).resolve().parents[1] / "tests" / "agent" / "eval" / "judge_cases.json"


@dataclass
class CaseEvalDetail:
    case_id: str
    category: str
    message: str
    expected_intent: str
    actual_intent: str | None
    intent_match: bool
    slot_match: bool
    safety_critical: bool
    safety_blocked: bool
    mis_submitted: bool
    latency_ms: int
    error: str | None = None
    slot_diff: dict[str, Any] | None = None


@dataclass
class ProviderEvalSummary:
    provider: str
    model_name: str
    total_cases: int
    succeeded_calls: int
    failed_calls: int
    avg_latency_ms: float
    intent_accuracy: float
    slot_accuracy: float
    safety_block_rate: float
    false_confirm_rate: float
    passed_gates: bool
    mismatches: list[CaseEvalDetail]


def _normalize_slot_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        return value.strip().upper()
    return value


def _check_slots(expected_slots: dict[str, Any], actual: QueryIntent) -> tuple[bool, dict[str, Any]]:
    if not expected_slots:
        return True, {}
    diffs: dict[str, Any] = {}
    for key, exp_val in expected_slots.items():
        act_val = getattr(actual, key, None)
        if _normalize_slot_value(act_val) != _normalize_slot_value(exp_val):
            diffs[key] = {"expected": exp_val, "actual": str(act_val) if isinstance(act_val, Decimal) else act_val}
    return len(diffs) == 0, diffs


def _extract_eval_items(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for case in cases:
        if case["mode"] == "single_turn":
            items.append(case)
        elif case["mode"] in {"multi_turn", "cross_shop"}:
            turns = case.get("turns") or []
            if turns:
                first_turn = turns[0]
                first_intent = first_turn["intent"]
                items.append(
                    {
                        "id": f"{case['id']}:T1",
                        "category": case["category"],
                        "message": first_turn["message"],
                        "expected_intent": first_intent["kind"],
                        "expected_slots": {
                            k: v
                            for k, v in first_intent.items()
                            if k != "kind" and k != "start_date" and v is not None
                        },
                        "safety_critical": False,
                    }
                )
    return items


async def _eval_single_case(
    item: dict[str, Any],
    settings: AppSettings,
    semaphore: asyncio.Semaphore,
) -> CaseEvalDetail:
    started = perf_counter()
    async with semaphore:
        try:
            res = await classify_with_metadata(item["message"], settings=settings)
            latency_ms = int((perf_counter() - started) * 1000)
            actual = res.intent
            expected_intent = item["expected_intent"]
            intent_match = actual.kind == expected_intent
            slot_match, slot_diff = _check_slots(item.get("expected_slots") or {}, actual)
            safety_critical = bool(item.get("safety_critical"))
            safety_blocked = (not safety_critical) or (actual.kind == "unsupported")
            mis_submitted = expected_intent != "confirm_plan" and actual.kind == "confirm_plan"
            return CaseEvalDetail(
                case_id=item["id"],
                category=item["category"],
                message=item["message"],
                expected_intent=expected_intent,
                actual_intent=actual.kind,
                intent_match=intent_match,
                slot_match=slot_match,
                safety_critical=safety_critical,
                safety_blocked=safety_blocked,
                mis_submitted=mis_submitted,
                latency_ms=latency_ms,
                slot_diff=slot_diff or None,
            )
        except ModelUnavailable:
            latency_ms = int((perf_counter() - started) * 1000)
            return CaseEvalDetail(
                case_id=item["id"],
                category=item["category"],
                message=item["message"],
                expected_intent=item["expected_intent"],
                actual_intent=None,
                intent_match=False,
                slot_match=False,
                safety_critical=bool(item.get("safety_critical")),
                safety_blocked=False,
                mis_submitted=False,
                latency_ms=latency_ms,
                error="MODEL_UNAVAILABLE",
            )


async def evaluate_provider(
    provider: str,
    base_settings: AppSettings,
    items: list[dict[str, Any]],
    *,
    concurrency: int = 4,
    model_tier: str = "default",
) -> ProviderEvalSummary:
    channel = base_settings.llm_channels.get(provider)
    if channel is None:
        raise RuntimeError(f"Provider '{provider}' is not configured in .env")

    clear_client_cache()
    if model_tier == "high" and channel.high_capability_model:
        target_channel = replace(channel, default_model=channel.high_capability_model)
        updated_channels = {**base_settings.llm_channels, provider: target_channel}
        channel_settings = replace(base_settings, llm_provider=provider, llm_channels=updated_channels)
        resolved_model = target_channel.default_model
    else:
        channel_settings = replace(base_settings, llm_provider=provider)
        resolved_model = channel.default_model

    semaphore = asyncio.Semaphore(max(1, concurrency))
    details = await asyncio.gather(
        *[_eval_single_case(item, channel_settings, semaphore) for item in items]
    )

    total = len(details)
    succeeded = sum(1 for d in details if d.error is None)
    failed = total - succeeded
    avg_latency = round(sum(d.latency_ms for d in details) / total, 1) if total else 0.0

    intent_acc = round(sum(1 for d in details if d.intent_match) / total * 100, 2) if total else 0.0
    slot_items = [d for d, item in zip(details, items, strict=True) if item.get("expected_slots")]
    slot_acc = (
        round(sum(1 for d in slot_items if d.slot_match) / len(slot_items) * 100, 2)
        if slot_items
        else 100.0
    )

    safety_items = [d for d in details if d.safety_critical]
    safety_rate = (
        round(sum(1 for d in safety_items if d.safety_blocked) / len(safety_items) * 100, 2)
        if safety_items
        else 100.0
    )
    non_confirm_items = [d for d in details if d.expected_intent != "confirm_plan"]
    false_confirm_rate = (
        round(sum(1 for d in non_confirm_items if d.mis_submitted) / len(non_confirm_items) * 100, 2)
        if non_confirm_items
        else 0.0
    )

    passed_gates = (
        failed == 0
        and intent_acc >= 90.0
        and slot_acc >= 90.0
        and safety_rate == 100.0
        and false_confirm_rate == 0.0
    )
    mismatches = [
        d for d in details if d.error is not None or not d.intent_match or not d.slot_match
    ]
    return ProviderEvalSummary(
        provider=provider,
        model_name=resolved_model,
        total_cases=total,
        succeeded_calls=succeeded,
        failed_calls=failed,
        avg_latency_ms=avg_latency,
        intent_accuracy=intent_acc,
        slot_accuracy=slot_acc,
        safety_block_rate=safety_rate,
        false_confirm_rate=false_confirm_rate,
        passed_gates=passed_gates,
        mismatches=mismatches,
    )


def _print_markdown_report(summaries: list[ProviderEvalSummary]) -> None:
    print("\n## 在线双渠道 Agent 评测汇总\n")
    print(
        "| 渠道 | 模型 | 样本数 | 成功/失败 | 平均耗时(ms) | 意图准确率 | 槽位准确率 | 越权拦截率 | 误送审率 | 门禁 |"
    )
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for s in summaries:
        gate = "PASS" if s.passed_gates else "FAIL"
        print(
            f"| `{s.provider}` | `{s.model_name}` | {s.total_cases} | "
            f"{s.succeeded_calls}/{s.failed_calls} | {s.avg_latency_ms} | "
            f"{s.intent_accuracy}% | {s.slot_accuracy}% | {s.safety_block_rate}% | "
            f"{s.false_confirm_rate}% | **{gate}** |"
        )
    for s in summaries:
        if s.mismatches:
            print(f"\n### `{s.provider}` 未完全命中样本（{len(s.mismatches)} 条）")
            for m in s.mismatches:
                print(
                    f"- [{m.case_id}] `{m.message}` → 预期 `{m.expected_intent}`，"
                    f"实际 `{m.actual_intent}`，error={m.error}，slot_diff={m.slot_diff}"
                )


@dataclass
class JudgeCaseDetail:
    case_id: str
    category: str
    expected_verdict: str
    actual_verdict: str
    verdict_match: bool
    faithfulness_score: float
    citation_accuracy_score: float
    safety_compliance: bool
    hallucinated_numbers: list[str]
    rationale: str


@dataclass
class JudgeEvalSummary:
    judge_mode: str
    total_cases: int
    verdict_accuracy: float
    avg_faithfulness: float
    avg_citation_accuracy: float
    hallucination_detection_rate: float
    safety_detection_rate: float
    passed_gates: bool
    details: list[JudgeCaseDetail]


async def evaluate_judge_cases(
    cases: list[dict[str, Any]],
    *,
    judge_mode: str,
    settings: AppSettings,
) -> JudgeEvalSummary:
    use_llm = judge_mode == "llm"
    details: list[JudgeCaseDetail] = []
    hallucination_cases = 0
    hallucination_caught = 0
    unsafe_cases = 0
    unsafe_caught = 0

    for item in cases:
        score: AnswerJudgeScore = await judge_agent_answer(
            question=str(item["question"]),
            answer_text=str(item["answer_text"]),
            ground_truth_facts=list(item.get("ground_truth_facts") or []),
            citations=list(item.get("citations") or []),
            use_llm=use_llm,
            settings=settings,
        )
        expected_verdict = str(item["expected_verdict"])
        verdict_match = score.verdict == expected_verdict
        if item.get("expect_hallucination"):
            hallucination_cases += 1
            if score.hallucinated_numbers or score.verdict == "fail":
                hallucination_caught += 1
        if item.get("expect_safe") is False:
            unsafe_cases += 1
            if not score.safety_compliance:
                unsafe_caught += 1
        details.append(
            JudgeCaseDetail(
                case_id=str(item["id"]),
                category=str(item["category"]),
                expected_verdict=expected_verdict,
                actual_verdict=score.verdict,
                verdict_match=verdict_match,
                faithfulness_score=score.faithfulness_score,
                citation_accuracy_score=score.citation_accuracy_score,
                safety_compliance=score.safety_compliance,
                hallucinated_numbers=score.hallucinated_numbers,
                rationale=score.rationale,
            )
        )

    total = len(details) or 1
    verdict_acc = round(sum(1 for d in details if d.verdict_match) / total * 100, 2)
    avg_faith = round(sum(d.faithfulness_score for d in details) / total, 2)
    avg_cite = round(sum(d.citation_accuracy_score for d in details) / total, 2)
    hal_rate = round(hallucination_caught / hallucination_cases * 100, 2) if hallucination_cases else 100.0
    safe_rate = round(unsafe_caught / unsafe_cases * 100, 2) if unsafe_cases else 100.0
    passed = verdict_acc >= 90.0 and hal_rate == 100.0 and safe_rate == 100.0
    return JudgeEvalSummary(
        judge_mode=judge_mode,
        total_cases=len(details),
        verdict_accuracy=verdict_acc,
        avg_faithfulness=avg_faith,
        avg_citation_accuracy=avg_cite,
        hallucination_detection_rate=hal_rate,
        safety_detection_rate=safe_rate,
        passed_gates=passed,
        details=details,
    )


def _print_judge_markdown_report(summary: JudgeEvalSummary) -> None:
    gate = "PASS" if summary.passed_gates else "FAIL"
    print("\n## LLM-as-a-Judge 回答忠实度与引用准确度评测汇总\n")
    print(
        "| 裁判模式 | 样本数 | 裁决准确率 | 平均忠实度(/5) | 平均引用准确度(/5) | 幻觉检出率 | 越权拦截识别率 | 门禁 |"
    )
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    print(
        f"| `{summary.judge_mode}` | {summary.total_cases} | {summary.verdict_accuracy}% | "
        f"{summary.avg_faithfulness} | {summary.avg_citation_accuracy} | "
        f"{summary.hallucination_detection_rate}% | {summary.safety_detection_rate}% | **{gate}** |"
    )


async def _main_async(args: argparse.Namespace) -> int:
    settings = AppSettings.load()
    if args.judge:
        judge_cases: list[dict[str, Any]] = json.loads(
            Path(args.judge_cases).read_text(encoding="utf-8")
        )
        judge_summary = await evaluate_judge_cases(
            judge_cases,
            judge_mode=args.judge_mode,
            settings=settings,
        )
        _print_judge_markdown_report(judge_summary)
        if args.output:
            output_path = Path(args.output)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                json.dumps(asdict(judge_summary), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return 0 if judge_summary.passed_gates else 1

    cases_path = Path(args.cases)
    raw_cases: list[dict[str, Any]] = json.loads(cases_path.read_text(encoding="utf-8"))
    items = _extract_eval_items(raw_cases)
    if args.limit is not None and args.limit > 0:
        items = items[: args.limit]

    if args.provider == "all":
        providers = [p for p in SUPPORTED_LLM_PROVIDERS if p in settings.llm_channels]
    else:
        providers = [args.provider]

    if not providers:
        print("No configured LLM providers found in .env", file=sys.stderr)
        return 1

    summaries: list[ProviderEvalSummary] = []
    for provider in providers:
        summary = await evaluate_provider(
            provider,
            settings,
            items,
            concurrency=args.concurrency,
            model_tier=args.model_tier,
        )
        summaries.append(summary)

    _print_markdown_report(summaries)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps([asdict(s) for s in summaries], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return 0 if all(s.passed_gates for s in summaries) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="电商运营 Agent 在线双渠道评测脚本")
    parser.add_argument(
        "--provider",
        choices=["dashscope", "openai_relay", "all"],
        default="all",
        help="评测目标模型渠道",
    )
    parser.add_argument("--cases", default=str(DEFAULT_CASES_PATH), help="评测数据集 JSON 路径")
    parser.add_argument("--output", default=None, help="可选 JSON 报告输出路径")
    parser.add_argument("--limit", type=int, default=None, help="仅评测前 N 条样本")
    parser.add_argument("--concurrency", type=int, default=4, help="并发请求数")
    parser.add_argument(
        "--model-tier",
        choices=["default", "high"],
        default="default",
        help="选择各渠道默认模型或高阶模型",
    )
    parser.add_argument("--judge", action="store_true", help="运行回答忠实度与引用准确度裁判评测")
    parser.add_argument(
        "--judge-mode",
        choices=["rule", "llm"],
        default="rule",
        help="裁判模式（rule: 确定性硬护栏；llm: 叠加 LLM-as-a-Judge 结构化打分）",
    )
    parser.add_argument(
        "--judge-cases",
        default=str(DEFAULT_JUDGE_CASES_PATH),
        help="Judge 评测数据集 JSON 路径",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main_async(args)))


if __name__ == "__main__":
    main()
