"""根系防护分区作业流专用接口：分区核对、巡查扩张、范围更正、凭据核验、
班组领取、布设登记、开挖核对与养护开工详情。

业务规则全部在 app.services.root_workflow 中，路由层只做参数接收与 404 映射。
动作类接口沿用仓库约定：业务校验失败返回 HTTP 200 + ``{ok:false, message}``。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.root_workflow import workflow

router = APIRouter(prefix="/api/root-workflow", tags=["根系防护作业流"])


@router.get("/cases")
def list_cases() -> dict[str, Any]:
    """列出根系防护分区案及其当前分区裁决。"""
    return workflow.list_cases()


@router.get("/cases/{case_key}")
def get_case(case_key: str) -> dict[str, Any]:
    """读取一个防护案的完整工作流状态（分区/标准/巡查/版本/凭据/任务/回执）。"""
    detail = workflow.case_detail(case_key)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"根系防护案 {case_key} 不存在")
    return detail


@router.post("/cases/{case_key}/check")
def check_standards(case_key: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按保护带分区核对施工标准，返回每块保护带能否施工的依据。"""
    return workflow.check_standards(case_key, body)


@router.post("/cases/{case_key}/validate-work")
def validate_work(case_key: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """校验某分区拟实施工序/标准是否匹配本带标准（阻止北侧措施代用南侧）。"""
    return workflow.validate_work(case_key, body)


@router.post("/cases/{case_key}/patrols")
def add_patrol(case_key: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """登记新一轮巡查记录；携带扩张补丁时即刻扩大根系禁入范围。"""
    return workflow.add_patrol(case_key, body)


@router.post("/cases/{case_key}/correct-scope")
def correct_scope(case_key: str, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """更正禁止/作业范围（如南侧6米作业带更正为4米），发布唯一当前可进场版本与新凭据。"""
    return workflow.correct_scope(case_key, body)


@router.get("/credentials")
def list_credentials(
    case_key: str | None = Query(default=None),
    plan_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """核对真正发出的防护区施工凭据。"""
    return workflow.credentials(case_key=case_key, plan_id=plan_id)


@router.get("/credentials/{credential_id}")
def get_credential(credential_id: str) -> dict[str, Any]:
    state = workflow.read_state()
    cred = next((c for c in state["credentials"] if c["credential_id"] == credential_id), None)
    if cred is None:
        raise HTTPException(status_code=404, detail=f"施工凭据 {credential_id} 不存在")
    return {"ok": True, "credential": cred}


@router.get("/plans/{plan_id}/start-detail")
def plan_start_detail(plan_id: int) -> dict[str, Any]:
    """重新打开养护方案的开工详情：原范围是否生效、当下可进入区段、凭据、接续与回执。"""
    detail = workflow.start_detail(plan_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"养护方案 {plan_id} 不存在")
    return detail


@router.post("/plans/{plan_id}/claim")
def claim_plan(plan_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """养护班提交领取任务：核验防护区施工凭据，只下发当前可执行区段并建立接续链。"""
    return workflow.claim_plan(plan_id, body)


@router.post("/plans/{plan_id}/setup")
def register_setup(plan_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按原领工实际登记防护布设（只允许登记当下可进场的非禁区区段），并回写现场回执。"""
    return workflow.register_setup(plan_id, body)


@router.post("/plans/{plan_id}/excavate")
def attempt_excavation(plan_id: int, body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """尝试开挖：逐段核对真正发出的凭据/手续，标出不得进入与需要另审的段。"""
    return workflow.attempt_excavation(plan_id, body)
