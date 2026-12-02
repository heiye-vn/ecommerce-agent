from typing import Any, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

RESOURCE_TYPE_LABELS: dict[str, str] = {
    "promotion": "促销活动",
    "refund": "订单退款",
    "price_change": "商品调价",
}


class ApprovalWorkflowState(TypedDict, total=False):
    shop_id: int
    session_id: int
    approval_id: int
    approval_no: str
    resource_type: str
    resource_no: str
    summary: str
    submitted_by_id: int
    decision: Literal["approved", "rejected"]
    approver_name: str
    decision_comment: str | None
    execution_status: str | None
    execution_message: str
    job_no: str | None
    final_summary: str


def prepare_interrupt(state: ApprovalWorkflowState) -> ApprovalWorkflowState:
    resource_label = RESOURCE_TYPE_LABELS.get(state.get("resource_type", ""), "运营申请")
    summary = state.get("summary") or (
        f"{resource_label}（审批单 {state.get('approval_no', '')} / 单号 {state.get('resource_no', '')}）等待人工审批"
    )
    return {"summary": summary}


def await_human_approval(state: ApprovalWorkflowState) -> ApprovalWorkflowState:
    payload = {
        "approval_id": state["approval_id"],
        "approval_no": state["approval_no"],
        "resource_type": state["resource_type"],
        "resource_no": state["resource_no"],
        "summary": state.get("summary", ""),
    }
    resumed: dict[str, Any] = interrupt(payload)
    decision_raw = str(resumed.get("decision", "rejected"))
    decision: Literal["approved", "rejected"] = (
        "approved" if decision_raw == "approved" else "rejected"
    )
    return {
        "decision": decision,
        "approver_name": str(resumed.get("approver_name") or "审批员"),
        "decision_comment": (
            str(resumed["decision_comment"])
            if resumed.get("decision_comment") is not None
            else None
        ),
        "execution_status": (
            str(resumed["execution_status"])
            if resumed.get("execution_status") is not None
            else None
        ),
        "execution_message": str(resumed.get("execution_message") or ""),
        "job_no": str(resumed["job_no"]) if resumed.get("job_no") else None,
    }


def finalize_after_decision(state: ApprovalWorkflowState) -> ApprovalWorkflowState:
    resource_label = RESOURCE_TYPE_LABELS.get(state.get("resource_type", ""), "运营申请")
    approval_no = state.get("approval_no", "")
    resource_no = state.get("resource_no", "")
    approver_name = state.get("approver_name") or "审批员"
    comment = state.get("decision_comment")
    execution_message = state.get("execution_message") or ""
    job_no = state.get("job_no")
    decision = state.get("decision", "rejected")

    parts: list[str] = []
    if decision == "approved":
        parts.append(
            f"{resource_label}审批已通过并自动恢复执行：{approval_no}"
            f"（关联单据 {resource_no}），审批人：{approver_name}。"
        )
    else:
        parts.append(
            f"{resource_label}审批已被驳回并结束挂起工作流：{approval_no}"
            f"（关联单据 {resource_no}），审批人：{approver_name}。"
        )

    if comment:
        parts.append(f"审批意见：{comment}。")
    if execution_message:
        parts.append(f"执行状态：{execution_message}")
    if job_no:
        parts.append(f"后台任务号：{job_no}。")
    return {"final_summary": "\n".join(parts)}


_approval_builder = StateGraph(ApprovalWorkflowState)
_approval_builder.add_node("prepare_interrupt", prepare_interrupt)
_approval_builder.add_node("await_human_approval", await_human_approval)
_approval_builder.add_node("finalize_after_decision", finalize_after_decision)
_approval_builder.add_edge(START, "prepare_interrupt")
_approval_builder.add_edge("prepare_interrupt", "await_human_approval")
_approval_builder.add_edge("await_human_approval", "finalize_after_decision")
_approval_builder.add_edge("finalize_after_decision", END)


def compile_approval_workflow_graph(checkpointer: BaseCheckpointSaver[Any] | None = None) -> Any:
    return _approval_builder.compile(checkpointer=checkpointer)
