"""养护方案领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

在通用审批/实施/验收流转之外，挂载“领取任务必须核验防护区施工凭据”的工作流，
以及按原领工登记防护布设、尝试开挖的区段级核验；规则见 app.services.root_workflow。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.root_workflow import workflow


class ConservePlanService(BaseModuleService):
    MODULE = "conserve_plan"
    ENTITY = "养护方案"
    OPERATION_TERM = "提交审批"
    ACTION_HOLD = None
    LIST_FIELDS = ["方案编号", "古树编号", "养护类型", "养护措施", "实施周期", "经费预算", "编制人", "编制日期"]
    REQUIRED_FIELDS = ["方案编号", "古树编号", "养护类型"]
    STATUS_ORDER = ["编制中", "待审批", "实施中", "已验收"]
    ACTION_RULES = {"提交审批": "待审批", "开始实施": "实施中", "验收完成": "已验收"}
    NEGATIVE_ACTIONS = []

    # 养护班组领取/施工类动作 -> 工作流用例（兼容情景叙述中的多种说法）。
    WORKFLOW_ACTIONS = {
        "领取任务": "claim",
        "提交领取任务": "claim",
        "领取养护任务": "claim",
        "班组领取": "claim",
        "养护班领取": "claim",
        "登记防护布设": "setup",
        "登记布设": "setup",
        "布设登记": "setup",
        "实际登记布设": "setup",
        "登记实际布设": "setup",
        "尝试开挖": "excavate",
        "开挖尝试": "excavate",
        "申请开挖": "excavate",
        "登记开挖": "excavate",
        "开挖核对": "excavate",
    }

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        canonical = self.WORKFLOW_ACTIONS.get((action or "").strip())
        if canonical is not None:
            return workflow.dispatch_plan_action(entry_id, canonical, values or {})
        return super().run_action(entry_id, action, values)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        if row is None:
            return None
        detail = workflow.start_detail(entry_id)
        if detail and detail.get("linked"):
            row = dict(row)
            row["开工详情"] = detail
        return row
