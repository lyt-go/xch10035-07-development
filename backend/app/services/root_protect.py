"""根系保护领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

在通用状态流转之外，挂载“分区施工标准核对 / 巡查扩张 / 禁入范围更正”工作流，
具体规则见 app.services.root_workflow。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.root_workflow import workflow


class RootProtectService(BaseModuleService):
    MODULE = "root_protect"
    ENTITY = "保护记录"
    OPERATION_TERM = "确认良好"
    ACTION_HOLD = None
    LIST_FIELDS = ["记录编号", "古树编号", "根系裸露", "土壤板结", "人为干扰", "保护措施", "记录人", "记录日期"]
    REQUIRED_FIELDS = ["记录编号", "古树编号", "根系裸露"]
    STATUS_ORDER = ["已检查", "根系良好", "根系受损", "已修复"]
    ACTION_RULES = {"确认良好": "根系良好", "标记受损": "根系受损", "修复完成": "已修复"}
    NEGATIVE_ACTIONS = []

    # 分区防护工作流动作（中文动作名 -> 工作流用例），兼容多种口语写法。
    WORKFLOW_ACTIONS = {
        "核对分区标准": "check",
        "分区核对": "check",
        "按分区核对": "check",
        "核对施工标准": "check",
        "分区核对施工标准": "check",
        "登记巡查记录": "patrol",
        "接收巡查记录": "patrol",
        "新增巡查记录": "patrol",
        "更正禁入范围": "correct",
        "更正作业带": "correct",
        "更正范围": "correct",
        "更正南侧作业带": "correct",
        "范围更正": "correct",
    }

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        canonical = self.WORKFLOW_ACTIONS.get((action or "").strip())
        if canonical is not None:
            return workflow.dispatch_root_action(entry_id, canonical, values or {})
        return super().run_action(entry_id, action, values)

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        row = super().get_entry(entry_id)
        if row is None:
            return None
        located = workflow.case_for_root(entry_id)
        if located is not None:
            case_key, _case = located
            detail = workflow.case_detail(case_key)
            row = dict(row)
            row["分区防护案"] = {
                "case_key": case_key,
                "zone_assessments": detail["zone_assessments"] if detail else [],
                "scope_versions": detail["scope_versions"] if detail else [],
                "corrections": detail["corrections"] if detail else [],
                "patrols": detail["patrols"] if detail else [],
                "credentials": detail["credentials"] if detail else [],
                "receipts": detail["receipts"] if detail else [],
                "checks": detail["checks"] if detail else [],
            }
        return row
