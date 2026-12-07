"""根系防护分区施工凭据与养护任务接续工作流。

背景：根系保护模块原先只登记“根系裸露 + 保护措施”，缺少：

1. 按保护带分区核对施工标准的操作（北侧保护带与南侧作业带标准不同，措施不得跨区代用）；
2. 巡查记录扩张根系禁入范围后，原批准范围与新禁入范围的冲突裁决；
3. 养护方案领取任务前对“防护区施工凭据”的核验，以及只下发班组当下可执行的区段；
4. 禁止范围更正后“现场只有一份可实际进场范围”的版本约束；
5. 同一班组未结束作业的接续状态，以及实际进入地块向根系保护记录的现场回执回写；
6. 已验收养护方案开工当时范围与所凭巡查记录的不可变存档。

状态保存在业务库同一个 SQLite 文件的 ``rw_state`` 表中（整份 JSON 文档 + 写事务），
模块记录（root_protect / conserve_plan）只保存对外可见的镜像摘要与回执列表。
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
import json
import sqlite3
import threading
import uuid
from typing import Any, Iterator

from app.store import store

# ---------------------------------------------------------------------------
# 情景常量：TREE-0002 国槐，ROOT-0004 分区防护记录，CONS-0004 本次领取方案，
# CONS-0005 北侧保护带已验收历史方案。
# ---------------------------------------------------------------------------

CASE_KEY = "ROOT-CASE-TREE-0002"
ROOT_RECORD_ID = 4
PLAN_CURRENT_ID = 4
PLAN_ACCEPTED_ID = 5
CREW_NAME = "养护班"
CREW_LEADER = "赵养护"
TECHNICIAN = "林技术员"
PATROL_INSPECTOR = "杨巡护"

ZONE_NORTH = "Z-NORTH"
ZONE_SOUTH = "Z-SOUTH"

PATROL_NORTH_20260912 = "PAT-20260912-N"
PATROL_SOUTH_EXPAND = "PAT-20261203-EXPAND"
CHECK_SOUTH_6M = "CHK-20261120-S"
SCOPE_NORTH = "SV-N-20260912"
SCOPE_SOUTH_6 = "SV-S-6-20261120"
SCOPE_SOUTH_4 = "SV-S-4-20261207"
CRED_NORTH_OLD = "CRED-N-20260915"
CRED_NORTH_CURRENT = "CRED-N-20261201"
CRED_SOUTH_6 = "CRED-S-6-20261120"
CRED_SOUTH_4 = "CRED-S-4-20261207"
TASK_OLD = "TASK-OLD-20261120"
TASK_NORTH_ACCEPTED = "TASK-N-20260916"
RECEIPT_NORTH = "RCPT-N-20261008"


class WorkflowRuleError(Exception):
    """业务规则被违反（如进入新增禁区、标准跨区代用、凭据缺失）。"""

    def __init__(self, message: str, payload: dict[str, Any] | None = None):
        super().__init__(message)
        self.payload = payload or {}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4]}"


def _deep_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def find_exclusion_patch(
    state: dict[str, Any], zone_key: str, seg_id: str
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """找到某分区某区段对应的巡查扩张禁入补丁，返回 (巡查记录, 补丁)。"""
    for patrol in state.get("patrols", []):
        for patch in patrol.get("exclusion_patches", []):
            if patch.get("zone_key") == zone_key and patch.get("seg_id") == seg_id:
                return patrol, patch
    return None, None


ZONE_CODE = {ZONE_NORTH: "N", ZONE_SOUTH: "S"}


def zone_code(zone_key: str) -> str:
    return ZONE_CODE.get(zone_key, zone_key.split("-")[-1][:1].upper())


# ---------------------------------------------------------------------------
# 种子情景：技术员核过南侧 6 米时，养护班已领取防护布设与开挖手续两项工序，均未开工；
# 随后新一轮巡查把南侧 4–6 米段扩张为禁入段，保留的 0–4 米仍可布设；
# 北侧保护带已有按北侧专用标准完工并验收的 CONS-0005（历史快照可查）。
# ---------------------------------------------------------------------------

def build_seed_state() -> dict[str, Any]:
    return {
        "version": 1,
        "seq": {"check": 1, "patrol": 1, "correction": 1, "claim": 1, "receipt": 1, "attempt": 1, "task": 1},
        "cases": {
            CASE_KEY: {
                "case_key": CASE_KEY,
                "root_record_id": ROOT_RECORD_ID,
                "tree_code": "TREE-0002",
                "title": "TREE-0002 国槐南北保护带根系分区防护案",
                "area_name": "南北保护带联合作业区",
                "primary_plan_id": PLAN_CURRENT_ID,
                "area_zone_keys": [ZONE_NORTH, ZONE_SOUTH],
                "zones": [
                    {
                        "zone_key": ZONE_NORTH,
                        "name": "北侧保护带",
                        "orientation": "北侧",
                        "geometry_length_m": 5.0,
                        "approved_length_m": 5.0,
                        "standard_id": "STD-N-2026",
                        "current_scope_version_id": SCOPE_NORTH,
                        "segments": [
                            {"seg_id": "N-1", "label": "北侧0–2.5米段", "start_m": 0.0, "end_m": 2.5, "length_m": 2.5},
                            {"seg_id": "N-2", "label": "北侧2.5–5米段", "start_m": 2.5, "end_m": 5.0, "length_m": 2.5},
                        ],
                    },
                    {
                        "zone_key": ZONE_SOUTH,
                        "name": "南侧作业带",
                        "orientation": "南侧",
                        "geometry_length_m": 6.0,
                        "approved_length_m": 6.0,
                        "standard_id": "STD-S-2026",
                        "current_scope_version_id": SCOPE_SOUTH_6,
                        "segments": [
                            {"seg_id": "S-A", "label": "南侧0–4米保留段", "start_m": 0.0, "end_m": 4.0, "length_m": 4.0},
                            {"seg_id": "S-B", "label": "南侧4–6米段（巡查扩张新增禁区）", "start_m": 4.0, "end_m": 6.0, "length_m": 2.0},
                        ],
                    },
                ],
            }
        },
        "standards": {
            "STD-N-2026": {
                "standard_id": "STD-N-2026",
                "zone_key": ZONE_NORTH,
                "name": "北侧保护带施工标准（2026版）",
                "measures": "木桩围栏隔离 + 地表腐殖土覆盖5cm + 人工浅覆土",
                "allowed_work": ["防护布设", "围栏检修", "覆土覆盖"],
                "forbidden_work": ["机械开挖", "南侧透气砖/透气孔工艺"],
                "max_excavation_cm": 0,
                "basis": "北侧根系浅密且已设围栏，禁止任何开挖；北侧措施只适用于北侧保护带。",
                "owner": TECHNICIAN,
            },
            "STD-S-2026": {
                "standard_id": "STD-S-2026",
                "zone_key": ZONE_SOUTH,
                "name": "南侧作业带施工标准（2026版）",
                "measures": "清除树基堆放物 + 铺设透气砖 + 人工透气孔",
                "allowed_work": ["防护布设", "透气砖铺设", "人工开挖"],
                "forbidden_work": ["机械开挖", "北侧木桩围栏+腐殖土覆盖工艺"],
                "max_excavation_cm": 30,
                "basis": "南侧曾堆放建材导致板结，仅允许人工浅开挖（≤30cm），严禁机械；南侧标准不得用北侧措施代用。",
                "owner": TECHNICIAN,
            },
        },
        "patrols": [
            {
                "patrol_id": PATROL_NORTH_20260912,
                "case_key": CASE_KEY,
                "title": "北侧保护带秋季巡查",
                "inspector": PATROL_INSPECTOR,
                "inspected_at": "2026-09-12",
                "received_at": "2026-09-12",
                "findings": "北侧根区围栏完好，未见新增裸露，维持木桩围栏+腐殖土覆盖。",
                "exclusion_patches": [],
                "expands_exclusion": False,
                "supports_snapshot": f"SNAP-CONS-{PLAN_ACCEPTED_ID}",
            },
            {
                "patrol_id": PATROL_SOUTH_EXPAND,
                "case_key": CASE_KEY,
                "title": "南侧根区新一轮巡查：根系禁入范围扩张",
                "inspector": PATROL_INSPECTOR,
                "inspected_at": "2026-12-03",
                "received_at": "2026-12-03",
                "findings": "南侧4–6米段新见根系裸露并向原作业带外缘延伸，该2米不宜再进入施工，根系禁入范围向南扩张至6米边界。",
                "exclusion_patches": [
                    {
                        "zone_key": ZONE_SOUTH,
                        "seg_id": "S-B",
                        "length_m": 2.0,
                        "reason": "新一轮巡查发现根系外扩，扩张根系禁入范围",
                        "needs_separate_review": True,
                    }
                ],
                "expands_exclusion": True,
            },
        ],
        "checks": [
            {
                "check_id": CHECK_SOUTH_6M,
                "case_key": CASE_KEY,
                "operator": TECHNICIAN,
                "checked_at": "2026-11-20T09:20:00",
                "scope_version_id": SCOPE_SOUTH_6,
                "results": [
                    {
                        "zone_key": ZONE_SOUTH,
                        "zone_name": "南侧作业带",
                        "standard_id": "STD-S-2026",
                        "verdict": "可施工",
                        "enterable_segments": ["S-A", "S-B"],
                        "basis": "技术员现场按南侧施工标准核对6米作业带：堆放物可清除，透气砖+人工浅开挖≤30cm可行。",
                    }
                ],
                "summary": "技术员圈出南侧作业区并核定6米可施工（原批准范围）。",
            }
        ],
        "scope_versions": [
            {
                "version_id": SCOPE_NORTH,
                "case_key": CASE_KEY,
                "zone_key": ZONE_NORTH,
                "kind": "核定作业范围",
                "label": "北侧保护带5米范围",
                "total_length_m": 5.0,
                "enterable": [
                    {"seg_id": "N-1", "label": "北侧0–2.5米段", "length_m": 2.5},
                    {"seg_id": "N-2", "label": "北侧2.5–5米段", "length_m": 2.5},
                ],
                "excluded": [],
                "source_type": "巡查+核定",
                "source_ref": PATROL_NORTH_20260912,
                "approved_by": TECHNICIAN,
                "approved_at": "2026-09-12T14:00:00",
                "status": "当前有效",
                "was_effective": True,
                "effective_from": "2026-09-12",
                "effective_to": None,
                "superseded_by": None,
                "note": "北侧保护带范围至今未更正，与北侧专用标准绑定。",
            },
            {
                "version_id": SCOPE_SOUTH_6,
                "case_key": CASE_KEY,
                "zone_key": ZONE_SOUTH,
                "kind": "技术员核定范围",
                "label": "南侧作业带原6米批准范围",
                "total_length_m": 6.0,
                "enterable": [
                    {"seg_id": "S-A", "label": "南侧0–4米保留段", "length_m": 4.0},
                    {"seg_id": "S-B", "label": "南侧4–6米段", "length_m": 2.0},
                ],
                "excluded": [],
                "source_type": "技术员核对",
                "source_ref": CHECK_SOUTH_6M,
                "approved_by": TECHNICIAN,
                "approved_at": "2026-11-20T09:30:00",
                "status": "已生效·巡查冲突待更正",
                "was_effective": True,
                "effective_from": "2026-11-20",
                "effective_to": None,
                "superseded_by": None,
                "note": "原批准南侧6米；2026-12-03巡查扩张后S-B与新禁入范围冲突，正式更正前仍为登记的原批准版本。",
            },
        ],
        "corrections": [],
        "credentials": [
            {
                "credential_id": CRED_NORTH_OLD,
                "case_key": CASE_KEY,
                "plan_id": PLAN_ACCEPTED_ID,
                "plan_code": "CONS-0005",
                "kind": "防护区施工凭据",
                "zone_key": ZONE_NORTH,
                "scope_version_id": SCOPE_NORTH,
                "standard_id": "STD-N-2026",
                "work_items": ["防护布设"],
                "segments": ["N-1", "N-2"],
                "issued_by": TECHNICIAN,
                "issued_at": "2026-09-15T10:00:00",
                "status": "已履约归档",
                "superseded_by": None,
                "note": "CONS-0005北侧保护带开工凭据，方案验收后归档。",
            },
            {
                "credential_id": CRED_NORTH_CURRENT,
                "case_key": CASE_KEY,
                "plan_id": PLAN_CURRENT_ID,
                "plan_code": "CONS-0004",
                "kind": "防护区施工凭据",
                "zone_key": ZONE_NORTH,
                "scope_version_id": SCOPE_NORTH,
                "standard_id": "STD-N-2026",
                "work_items": ["防护布设", "围栏检修"],
                "segments": ["N-1", "N-2"],
                "issued_by": TECHNICIAN,
                "issued_at": "2026-12-01T10:00:00",
                "status": "有效",
                "superseded_by": None,
                "note": "CONS-0004作业区跨北侧保护带，北侧工序凭据（措施仍限北侧标准）。",
            },
            {
                "credential_id": CRED_SOUTH_6,
                "case_key": CASE_KEY,
                "plan_id": PLAN_CURRENT_ID,
                "plan_code": "CONS-0004",
                "kind": "防护区施工凭据（旧许可）",
                "zone_key": ZONE_SOUTH,
                "scope_version_id": SCOPE_SOUTH_6,
                "standard_id": "STD-S-2026",
                "work_items": ["防护布设", "开挖作业"],
                "segments": ["S-A", "S-B"],
                "issued_by": TECHNICIAN,
                "issued_at": "2026-11-20T09:40:00",
                "status": "已签发·范围冲突",
                "conflicting_segments": ["S-B"],
                "superseded_by": None,
                "note": "技术员核过6米后真正发出的南侧施工凭据；养护班旧领工的防护布设与开挖手续均凭它办理。",
            },
        ],
        "tasks": [
            {
                "task_id": TASK_NORTH_ACCEPTED,
                "case_key": CASE_KEY,
                "plan_id": PLAN_ACCEPTED_ID,
                "plan_code": "CONS-0005",
                "crew": CREW_NAME,
                "leader": CREW_LEADER,
                "order_label": "北侧保护带施工领工",
                "kind": "历史领工",
                "parent_task_id": None,
                "claimed_at": "2026-09-16T08:30:00",
                "updated_at": "2026-10-08T15:00:00",
                "status": "已验收",
                "scope_version_ids": [SCOPE_NORTH],
                "credential_ids": [CRED_NORTH_OLD],
                "items": [
                    {
                        "item_id": "WI-N-SETUP",
                        "name": "北侧防护布设",
                        "paper_no": "RWP-N-SETUP-20260916",
                        "work_type": "防护布设",
                        "zone_key": ZONE_NORTH,
                        "standard_id": "STD-N-2026",
                        "segments": ["N-1", "N-2"],
                        "status": "已完成",
                        "actual_segments": ["N-1", "N-2"],
                        "receipt_id": RECEIPT_NORTH,
                    }
                ],
            },
            {
                "task_id": TASK_OLD,
                "case_key": CASE_KEY,
                "plan_id": PLAN_CURRENT_ID,
                "plan_code": "CONS-0004",
                "crew": CREW_NAME,
                "leader": CREW_LEADER,
                "order_label": "南侧6米旧领工",
                "kind": "旧领工",
                "parent_task_id": None,
                "claimed_at": "2026-11-20T10:10:00",
                "updated_at": "2026-12-03T16:00:00",
                "status": "已领取·两项工序均未开工",
                "scope_version_ids": [SCOPE_SOUTH_6],
                "credential_ids": [CRED_SOUTH_6],
                "items": [
                    {
                        "item_id": "WI-SETUP-01",
                        "name": "防护布设",
                        "paper_no": "RWP-SETUP-20261120-01",
                        "work_type": "防护布设",
                        "zone_key": ZONE_SOUTH,
                        "standard_id": "STD-S-2026",
                        "segments": ["S-A", "S-B"],
                        "status": "未开工",
                        "actual_segments": [],
                        "receipt_id": None,
                        "note": "单独可做的防护布设领工单，领取时未开工。",
                    },
                    {
                        "item_id": "WI-EXCAV-02",
                        "name": "开挖手续",
                        "paper_no": "RWP-EXCAV-20261120-02",
                        "work_type": "开挖作业",
                        "zone_key": ZONE_SOUTH,
                        "standard_id": "STD-S-2026",
                        "segments": ["S-A", "S-B"],
                        "status": "未开工",
                        "actual_segments": [],
                        "receipt_id": None,
                        "note": "单独可做的开挖手续，领取时未开工；南侧限人工浅开挖≤30cm。",
                    }
                ],
            },
        ],
        "claims": [],
        "receipts": [
            {
                "receipt_id": RECEIPT_NORTH,
                "case_key": CASE_KEY,
                "root_record_id": ROOT_RECORD_ID,
                "plan_id": PLAN_ACCEPTED_ID,
                "plan_code": "CONS-0005",
                "task_id": TASK_NORTH_ACCEPTED,
                "crew": CREW_NAME,
                "leader": CREW_LEADER,
                "work_item": "北侧防护布设（木桩围栏+腐殖土覆盖）",
                "entered_segments": [
                    {"zone_key": ZONE_NORTH, "seg_id": "N-1", "label": "北侧0–2.5米段", "length_m": 2.5},
                    {"zone_key": ZONE_NORTH, "seg_id": "N-2", "label": "北侧2.5–5米段", "length_m": 2.5},
                ],
                "not_entered_segments": [],
                "registered_by": CREW_NAME,
                "receipt_recorder": PATROL_INSPECTOR,
                "recorded_at": "2026-10-08T16:00:00",
                "note": "北侧保护带施工完成并随CONS-0005验收，实际进入地块已回写根系保护记录ROOT-0004。",
            }
        ],
        "attempts": [],
        "snapshots": {
            str(PLAN_ACCEPTED_ID): {
                "plan_id": PLAN_ACCEPTED_ID,
                "plan_code": "CONS-0005",
                "frozen": True,
                "opened_at": "2026-09-16T08:30:00",
                "accepted_at": "2026-10-08T15:00:00",
                "crew": CREW_NAME,
                "start_scope": [
                    {
                        "zone_key": ZONE_NORTH,
                        "zone_name": "北侧保护带",
                        "scope_version_id": SCOPE_NORTH,
                        "scope_label": "北侧保护带5米（N-1+N-2）",
                        "enterable_segments": ["N-1", "N-2"],
                        "standard_id": "STD-N-2026",
                        "measures": "木桩围栏隔离 + 地表腐殖土覆盖5cm + 人工浅覆土",
                    }
                ],
                "relied_patrol_ids": [PATROL_NORTH_20260912],
                "relied_check_ids": [],
                "credential_ids": [CRED_NORTH_OLD],
                "receipt_ids": [RECEIPT_NORTH],
                "acceptance_note": "已验收养护方案；开工当时范围与所凭巡查记录冻结存档，更正不影响历史可查。",
            }
        },
        "events": [
            {"at": "2026-09-12T14:00:00", "kind": "巡查核定", "detail": "PAT-20260912-N 核定北侧保护带5米范围与STD-N-2026标准。"},
            {"at": "2026-09-15T10:00:00", "kind": "凭据签发", "detail": f"{CRED_NORTH_OLD} 凭北侧范围签发，供CONS-0005开工。"},
            {"at": "2026-10-08T16:00:00", "kind": "现场回执", "detail": f"{RECEIPT_NORTH} 回写ROOT-0004：养护班实际进入北侧N-1/N-2。"},
            {"at": "2026-11-20T09:30:00", "kind": "技术员核定", "detail": "林技术员按STD-S-2026核对南侧作业带6米（CHK-20261120-S）。"},
            {"at": "2026-11-20T09:40:00", "kind": "凭据签发", "detail": f"{CRED_SOUTH_6} 凭原6米范围签发，含防护布设与开挖作业。"},
            {"at": "2026-11-20T10:10:00", "kind": "班组领工", "detail": f"{CREW_NAME}领取{TASK_OLD}：防护布设、开挖手续两项工序，均未开工。"},
            {"at": "2026-12-01T10:00:00", "kind": "凭据签发", "detail": f"{CRED_NORTH_CURRENT} 为CONS-0004跨北侧保护带工序签发。"},
            {"at": "2026-12-03T16:00:00", "kind": "巡查扩张", "detail": f"{PATROL_SOUTH_EXPAND} 将南侧S-B（4–6米）扩张为新增禁入段，与原6米批准范围冲突。"},
        ],
    }


class RootWorkflow:
    """读写 rw_state 文档并实现全部根系防护工作流规则。"""

    def __init__(self) -> None:
        self.path = store.path
        self._lock = threading.RLock()
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS rw_state ("
                "key TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )
            row = db.execute("SELECT key FROM rw_state WHERE key='workflow'").fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO rw_state (key, data, updated_at) VALUES (?, ?, ?)",
                    ("workflow", json.dumps(build_seed_state(), ensure_ascii=False), _now()),
                )
            db.commit()

    # ----- 持久化 ---------------------------------------------------------

    def read_state(self) -> dict[str, Any]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            row = db.execute("SELECT data FROM rw_state WHERE key='workflow'").fetchone()
        if row is None:  # 极端情况下表被清，重建种子
            state = build_seed_state()
            self._write_state(state)
            return state
        return json.loads(row[0])

    def _write_state(self, state: dict[str, Any]) -> None:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute(
                "INSERT INTO rw_state (key, data, updated_at) VALUES ('workflow', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (json.dumps(state, ensure_ascii=False), _now()),
            )
            db.commit()

    @contextmanager
    def mutate(self) -> Iterator[dict[str, Any]]:
        """进程内串行化 RMW；SQLite 写事务保证落盘。"""
        self._lock.acquire()
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT data FROM rw_state WHERE key='workflow'").fetchone()
                state = json.loads(row[0]) if row else build_seed_state()
                yield state
                db.execute(
                    "UPDATE rw_state SET data=?, updated_at=? WHERE key='workflow'",
                    (json.dumps(state, ensure_ascii=False), _now()),
                )
                db.commit()
        finally:
            self._lock.release()

    def _event(self, state: dict[str, Any], kind: str, detail: str) -> None:
        state["events"].append({"at": _now(), "kind": kind, "detail": detail})
        state["events"] = state["events"][-200:]

    # ----- 查找辅助 -------------------------------------------------------

    def get_case(self, state: dict[str, Any], case_key: str) -> dict[str, Any] | None:
        return state["cases"].get(case_key)

    def case_for_root(self, root_record_id: int) -> tuple[str, dict[str, Any]] | None:
        state = self.read_state()
        for key, case in state["cases"].items():
            if int(case.get("root_record_id", -1)) == int(root_record_id):
                return key, case
        # 兜底：同一棵古树（TREE-0002）的既有根系保护记录（如 ROOT-0001）也归入本案。
        row = store.find("root_protect", int(root_record_id))
        tree_code = (row or {}).get("古树编号")
        if tree_code:
            for key, case in state["cases"].items():
                if case.get("tree_code") == tree_code:
                    return key, case
        return None

    def case_for_plan(self, plan_id: int) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
        """返回 (case_key, case, state)。"""
        state = self.read_state()
        for key, case in state["cases"].items():
            if int(case.get("primary_plan_id", -1)) == int(plan_id):
                return key, case, state
            for coll in ("credentials", "tasks", "receipts", "claims"):
                if any(int(item.get("plan_id", -1)) == int(plan_id) for item in state.get(coll, [])):
                    return key, case, state
            if str(plan_id) in state.get("snapshots", {}):
                return key, case, state
        # 兜底：同一棵古树的既有养护方案（如 CONS-0001）也可打开开工详情/领取任务。
        plan_row = store.find("conserve_plan", int(plan_id))
        tree_code = (plan_row or {}).get("古树编号")
        if tree_code:
            for key, case in state["cases"].items():
                if case.get("tree_code") == tree_code:
                    return key, case, state
        return None

    @staticmethod
    def find_zone(case: dict[str, Any], ref: str) -> dict[str, Any] | None:
        ref = str(ref or "").strip()
        if not ref:
            return None
        for zone in case["zones"]:
            if ref in (zone["zone_key"], zone["name"], zone["orientation"] + "保护带",
                       zone["orientation"] + "作业带", zone["orientation"]):
                return zone
        # 容忍“南侧”“南侧作业带6米”等说法
        for zone in case["zones"]:
            if zone["orientation"] in ref or zone["name"] in ref:
                return zone
        return None

    @staticmethod
    def find_segment(case: dict[str, Any], seg_ref: str) -> dict[str, Any] | None:
        seg_ref = str(seg_ref or "").strip()
        for zone in case["zones"]:
            for seg in zone["segments"]:
                if seg_ref in (seg["seg_id"], seg["label"]) or seg_ref == seg["seg_id"]:
                    return {**seg, "zone_key": zone["zone_key"], "zone_name": zone["name"]}
        # 形如 “南0–4米” “南侧4米” 的长度描述
        return None

    def current_version(self, state: dict[str, Any], zone: dict[str, Any]) -> dict[str, Any]:
        vid = zone["current_scope_version_id"]
        for ver in state["scope_versions"]:
            if ver["version_id"] == vid:
                return ver
        raise WorkflowRuleError(f"分区 {zone['name']} 缺少当前范围版本 {vid}")

    def segment_access(
        self, state: dict[str, Any], case: dict[str, Any], zone: dict[str, Any], seg: dict[str, Any]
    ) -> dict[str, Any]:
        """裁决单个区段当下能否进场。

        优先级：当前有效范围版本的 excluded 清单 > 已收到巡查的扩张禁入补丁 >
        当前版本 enterable。任何凭据都不能覆盖禁入裁决。
        """
        seg_id = seg["seg_id"]
        ver = self.current_version(state, zone)
        for excluded in ver.get("excluded", []):
            if excluded["seg_id"] == seg_id:
                return {
                    "access": "禁入",
                    "allowed": False,
                    "basis": f"当前范围版本 {ver['version_id']} 已将该段列为禁入：{excluded.get('reason', '范围更正')}",
                    "source_ref": excluded.get("source_patrol") or ver.get("source_ref"),
                }
        for patch_patrol in state["patrols"]:
            for patch in patch_patrol.get("exclusion_patches", []):
                if patch["zone_key"] == zone["zone_key"] and patch["seg_id"] == seg_id:
                    return {
                        "access": "禁入",
                        "allowed": False,
                        "basis": f"巡查记录 {patch_patrol['patrol_id']} 扩张根系禁入范围：{patch['reason']}",
                        "source_ref": patch_patrol["patrol_id"],
                        "needs_separate_review": bool(patch.get("needs_separate_review", True)),
                    }
        for entered in ver.get("enterable", []):
            if entered["seg_id"] == seg_id:
                return {
                    "access": "可施工",
                    "allowed": True,
                    "basis": f"当前范围版本 {ver['version_id']}（{ver.get('source_type')}：{ver.get('source_ref')}）核准可进场",
                    "source_ref": ver.get("source_ref"),
                }
        return {"access": "未知", "allowed": False, "basis": "该区段不在任何已核准范围版本内", "source_ref": None}

    def zone_assessment(self, state: dict[str, Any], case: dict[str, Any], zone: dict[str, Any]) -> dict[str, Any]:
        standard = state["standards"][zone["standard_id"]]
        ver = self.current_version(state, zone)
        segments = []
        for seg in zone["segments"]:
            access = self.segment_access(state, case, zone, seg)
            segments.append({**_deep_copy(seg), **access})
        allowed_segs = [s["seg_id"] for s in segments if s["allowed"]]
        blocked_segs = [s["seg_id"] for s in segments if not s["allowed"]]
        if not blocked_segs:
            verdict = "可施工"
        elif allowed_segs:
            verdict = "部分可施工"
        else:
            verdict = "禁止施工"
        creds = [
            c for c in state["credentials"]
            if c["case_key"] == case["case_key"] and c["zone_key"] == zone["zone_key"]
        ]
        return {
            "zone_key": zone["zone_key"],
            "zone_name": zone["name"],
            "orientation": zone["orientation"],
            "geometry_length_m": zone["geometry_length_m"],
            "approved_length_m": zone.get("approved_length_m", zone["geometry_length_m"]),
            "standard": _deep_copy(standard),
            "current_scope_version_id": ver["version_id"],
            "current_scope_status": ver["status"],
            "scope_label": ver["label"],
            "segments": segments,
            "enterable_segments": allowed_segs,
            "blocked_segments": blocked_segs,
            "verdict": verdict,
            "basis": self._zone_basis(zone, standard, ver, segments),
            "measure_binding": {
                "standard_id": standard["standard_id"],
                "measures": standard["measures"],
                "rule": "施工标准与保护带一一绑定，北侧保护带措施不得代用到南侧作业带，反之亦然。",
            },
            "credentials": [
                {"credential_id": c["credential_id"], "status": c["status"], "scope_version_id": c["scope_version_id"],
                 "plan_id": c.get("plan_id"), "work_items": c["work_items"], "segments": c["segments"]}
                for c in creds
            ],
        }

    @staticmethod
    def _zone_basis(zone: dict[str, Any], standard: dict[str, Any], ver: dict[str, Any], segments: list[dict]) -> str:
        parts = [f"按{standard['standard_id']}《{standard['name']}》核对：{standard['measures']}"]
        for seg in segments:
            parts.append(f"{seg['label']}——{seg['access']}（{seg['basis']}）")
        parts.append(f"依据范围版本 {ver['version_id']} 与来源 {ver.get('source_ref')}")
        return "；".join(parts)

    def current_scope(self, state: dict[str, Any], case: dict[str, Any]) -> list[dict[str, Any]]:
        return [self.zone_assessment(state, case, zone) for zone in case["zones"]]

    # ----- 镜像到通用模块记录 ---------------------------------------------

    @staticmethod
    def _mirror_root(root_record_id: int, mutator) -> None:
        with store.edit("root_protect"):
            row = store.find("root_protect", root_record_id)
            if row is None:
                return
            mutator(row)

    @staticmethod
    def _mirror_plan(plan_id: int, mutator) -> None:
        with store.edit("conserve_plan"):
            row = store.find("conserve_plan", plan_id)
            if row is None:
                return
            mutator(row)

    @staticmethod
    def _mirror_root_tree(tree_code: str, mutator) -> None:
        """把对外留痕镜像到同一棵古树的全部根系保护记录（既有 ROOT-0001 与情景 ROOT-0004）。"""
        target_ids = [
            int(row["id"]) for row in store.rows("root_protect")
            if row.get("古树编号") == tree_code
        ]
        for root_id in target_ids:
            with store.edit("root_protect"):
                row = store.find("root_protect", root_id)
                if row is not None:
                    mutator(row)

    @staticmethod
    def append_mirrored(list_name: str, key_field: str, payload: dict[str, Any]):
        """生成带幂等去重的镜像追加器。"""
        def _append(row: dict[str, Any]) -> None:
            bucket = row.setdefault(list_name, [])
            if not any(str(item.get(key_field)) == str(payload.get(key_field)) for item in bucket):
                bucket.append(payload)
        return _append

    # ----- 查询类用例 -----------------------------------------------------

    def list_cases(self) -> dict[str, Any]:
        state = self.read_state()
        items = []
        for key, case in state["cases"].items():
            assessments = self.current_scope(state, case)
            items.append({
                "case_key": key,
                "root_record_id": case["root_record_id"],
                "tree_code": case["tree_code"],
                "title": case["title"],
                "area_name": case["area_name"],
                "zones": [
                    {
                        "zone_key": a["zone_key"],
                        "zone_name": a["zone_name"],
                        "verdict": a["verdict"],
                        "approved_length_m": a["approved_length_m"],
                        "enterable_segments": a["enterable_segments"],
                        "blocked_segments": a["blocked_segments"],
                        "current_scope_version_id": a["current_scope_version_id"],
                    }
                    for a in assessments
                ],
                "credential_count": sum(1 for c in state["credentials"] if c["case_key"] == key),
                "receipt_count": sum(1 for r in state["receipts"] if r["case_key"] == key),
                "patrol_count": sum(1 for p in state["patrols"] if p["case_key"] == key),
            })
        return {"ok": True, "total": len(items), "cases": items}

    def case_detail(self, case_key: str) -> dict[str, Any] | None:
        state = self.read_state()
        case = state["cases"].get(case_key)
        if case is None:
            return None
        assessments = self.current_scope(state, case)
        return {
            "ok": True,
            "case": _deep_copy(case),
            "zone_assessments": assessments,
            "standards": {z["standard_id"]: state["standards"][z["standard_id"]] for z in case["zones"]},
            "patrols": [p for p in state["patrols"] if p["case_key"] == case_key],
            "scope_versions": [v for v in state["scope_versions"] if v["case_key"] == case_key],
            "corrections": [c for c in state["corrections"] if c["case_key"] == case_key],
            "credentials": [c for c in state["credentials"] if c["case_key"] == case_key],
            "tasks": [t for t in state["tasks"] if t["case_key"] == case_key],
            "claims": [c for c in state["claims"] if c["case_key"] == case_key],
            "receipts": [r for r in state["receipts"] if r["case_key"] == case_key],
            "checks": [c for c in state["checks"] if c["case_key"] == case_key],
            "attempts": [a for a in state["attempts"] if a["case_key"] == case_key],
            "events": [e for e in state["events"]],
        }

    def credentials(self, case_key: str | None = None, plan_id: int | None = None) -> dict[str, Any]:
        state = self.read_state()
        rows = list(state["credentials"])
        if case_key:
            rows = [c for c in rows if c["case_key"] == case_key]
        if plan_id is not None:
            rows = [c for c in rows if int(c.get("plan_id", -1)) == int(plan_id)]
        return {"ok": True, "total": len(rows), "credentials": _deep_copy(rows)}

    def start_detail(self, plan_id: int) -> dict[str, Any] | None:
        """养护方案“开工详情”：范围沿革、当下可进入区段、凭据核验、接续任务、现场回执、历史快照。"""
        located = self.case_for_plan(plan_id)
        plan_row = store.find("conserve_plan", int(plan_id))
        if plan_row is None and located is None:
            return None
        if located is None:
            return {"ok": True, "plan": plan_row, "linked": False,
                    "message": "该养护方案未关联根系防护区施工凭据案。"}
        case_key, case, state = located
        assessments = self.current_scope(state, case)
        plan_credentials = [c for c in state["credentials"] if int(c.get("plan_id", -1)) == int(plan_id)]
        plan_tasks = [t for t in state["tasks"] if int(t.get("plan_id", -1)) == int(plan_id)]
        plan_claims = [c for c in state["claims"] if int(c.get("plan_id", -1)) == int(plan_id)]
        case_receipts = [r for r in state["receipts"] if r["case_key"] == case_key]

        south_6 = next((v for v in state["scope_versions"] if v["version_id"] == SCOPE_SOUTH_6), None)
        south_assess = next((a for a in assessments if a["zone_key"] == ZONE_SOUTH), None)
        south_current_id = south_assess["current_scope_version_id"] if south_assess else None
        south_4 = next((v for v in state["scope_versions"] if v["version_id"] == south_current_id
                        and v["zone_key"] == ZONE_SOUTH and v["version_id"] != SCOPE_SOUTH_6), None)
        cred_6 = next((c for c in state["credentials"] if c["credential_id"] == CRED_SOUTH_6), None)
        old_task = next((t for t in state["tasks"] if t["task_id"] == TASK_OLD), None)

        original_six = {
            "question": "原南侧6米作业带是否已生效",
            "answer": bool(south_6 and south_6.get("was_effective")),
            "statement": (
                "原南侧6米已于2026-11-20经技术员按南侧标准核对核定（CHK-20261120-S），"
                f"并据此真正发出施工凭据 {CRED_SOUTH_6}、由{CREW_NAME}领取旧领工 {TASK_OLD}（防护布设+开挖手续，均未开工）；"
                "2026-12-03巡查 PAT-20261203-EXPAND 扩张4–6米为禁入段，2026-12-07更正为4米后，"
                "原6米版本退出当前进场依据，但作为历史范围永久可查。"
            ),
            "scope_version": _deep_copy(south_6) if south_6 else None,
            "effective_evidence": {
                "check_id": CHECK_SOUTH_6M,
                "credential_id": CRED_SOUTH_6 if cred_6 else None,
                "old_task_id": TASK_OLD if old_task else None,
                "expansion_patrol_id": PATROL_SOUTH_EXPAND,
                "corrected_version_id": SCOPE_SOUTH_4 if south_4 else None,
            },
        }
        current_entry = []
        blocked = []
        for assessment in assessments:
            for seg in assessment["segments"]:
                item = {
                    "zone_key": assessment["zone_key"],
                    "zone_name": assessment["zone_name"],
                    "seg_id": seg["seg_id"],
                    "label": seg["label"],
                    "length_m": seg["length_m"],
                    "access": seg["access"],
                    "allowed": seg["allowed"],
                    "basis": seg["basis"],
                    "standard_id": assessment["standard"]["standard_id"],
                    "current_scope_version_id": assessment["current_scope_version_id"],
                }
                (current_entry if seg["allowed"] else blocked).append(item)

        snapshot = state["snapshots"].get(str(plan_id))
        latest_claim = plan_claims[-1] if plan_claims else None
        # 接续链：同一班组在本案的全部任务（旧领工 -> 新领取），按领取时间排序
        continuation = [
            {"task_id": t["task_id"], "kind": t["kind"], "crew": t["crew"], "status": t["status"],
             "claimed_at": t["claimed_at"], "parent_task_id": t.get("parent_task_id"),
             "order_label": t.get("order_label"),
             "items": t["items"]}
            for t in state["tasks"] if t["case_key"] == case_key and t["crew"] == CREW_NAME
        ]

        return {
            "ok": True,
            "linked": True,
            "plan": plan_row,
            "case_key": case_key,
            "case_title": case["title"],
            "opened_detail": {
                "plan_id": plan_id,
                "plan_code": (plan_row or {}).get("方案编号"),
                "tree_code": (plan_row or {}).get("古树编号"),
                "current_status": (plan_row or {}).get("status"),
                "crew": CREW_NAME,
                "latest_claim": _deep_copy(latest_claim) if latest_claim else None,
            },
            "answers": {
                "原6米是否已生效": original_six,
                "班组当下能进入哪个区段": {
                    "answer": "南侧仅可进入0–4米保留段（S-A，4米，按STD-S-2026）；北侧保护带N-1/N-2（5米，按STD-N-2026）可做北侧标准工序；南侧4–6米新增禁区S-B任何情况下不得进入。",
                    "enterable": current_entry,
                    "blocked": blocked,
                    "unique_current_scope_rule": "更正后每个分区只有 current_scope_version_id 指向的一份当前可进场范围。",
                },
            },
            "zone_assessments": assessments,
            "scope_history": _deep_copy([v for v in state["scope_versions"] if v["case_key"] == case_key]),
            "credentials": _deep_copy(plan_credentials),
            "continuation": continuation,
            "claims": _deep_copy(plan_claims),
            "latest_claim": _deep_copy(latest_claim) if latest_claim else None,
            "receipts_on_root_record": _deep_copy(case_receipts),
            "frozen_start_snapshot": _deep_copy(snapshot) if snapshot else None,
        }

    # ----- 用例：按分区核对施工标准 ---------------------------------------

    def check_standards(self, case_key: str, values: dict[str, Any]) -> dict[str, Any]:
        state = self.read_state()
        case = state["cases"].get(case_key)
        if case is None:
            return {"ok": False, "message": f"根系防护案 {case_key} 不存在"}
        operator = str(values.get("操作人") or values.get("operator") or TECHNICIAN)
        zone_refs = values.get("分区") or values.get("zone_keys") or values.get("zones")
        if isinstance(zone_refs, str):
            zone_refs = [zone_refs]
        with self.mutate() as st:
            cs = st["cases"][case_key]
            zones = cs["zones"]
            if zone_refs:
                picked = [z for ref in zone_refs if (z := self.find_zone(cs, str(ref))) is not None]
                if not picked:
                    return {"ok": False, "message": f"未找到分区：{zone_refs}"}
                zones = picked
            results = [self.zone_assessment(st, cs, z) for z in zones]
            check_id = f"CHK-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4]}"
            record = {
                "check_id": check_id,
                "case_key": case_key,
                "operator": operator,
                "checked_at": _now(),
                "scope_version_ids": [r["current_scope_version_id"] for r in results],
                "results": results,
                "summary": "；".join(f"{r['zone_name']}：{r['verdict']}" for r in results),
            }
            st["checks"].append(record)
            self._event(st, "分区核对", f"{operator}按分区核对施工标准：{record['summary']}")
        return {"ok": True, "message": "已按保护带分区核对施工标准，每块保护带的可施工依据如下。",
                "check": _deep_copy(record), "verdicts": _deep_copy(results)}

    def validate_work(self, case_key: str, values: dict[str, Any]) -> dict[str, Any]:
        """校验某分区拟实施工序是否符合该分区自己的标准（阻止北侧措施代用南侧）。"""
        state = self.read_state()
        case = state["cases"].get(case_key)
        if case is None:
            return {"ok": False, "message": f"根系防护案 {case_key} 不存在"}
        zone = self.find_zone(case, str(values.get("分区") or values.get("zone_key") or ""))
        if zone is None:
            return {"ok": False, "message": "未指定有效分区（北侧保护带/南侧作业带）"}
        standard = state["standards"][zone["standard_id"]]
        work_type = str(values.get("作业类型") or values.get("work_type") or "").strip()
        standard_id = str(values.get("标准编号") or values.get("standard_id") or "").strip()
        errors = []
        if standard_id and standard_id != zone["standard_id"]:
            wrong = state["standards"].get(standard_id)
            errors.append(
                f"标准跨区代用被拒绝：{zone['name']} 只能适用 {zone['standard_id']}（{standard['measures']}），"
                f"不能套用 {standard_id}（{wrong['measures'] if wrong else '未知标准'}）。"
            )
        if work_type:
            allowed = standard["allowed_work"]
            if not any(work_type in item or item in work_type for item in allowed):
                errors.append(f"工序「{work_type}」不属于 {zone['name']} 标准 {zone['standard_id']} 的允许工序 {allowed}。")
            if any(work_type in forbidden or forbidden in work_type for forbidden in standard["forbidden_work"]):
                errors.append(f"工序「{work_type}」是 {zone['name']} 标准明令禁止的工序。")
        access_results = self.current_scope(state, case)
        zone_assess = next(a for a in access_results if a["zone_key"] == zone["zone_key"])
        seg_refs = values.get("区段") or values.get("segments") or []
        if isinstance(seg_refs, str):
            seg_refs = [seg_refs]
        blocked = []
        for ref in seg_refs:
            seg = self.find_segment(case, str(ref))
            if seg is None or seg["zone_key"] != zone["zone_key"]:
                errors.append(f"区段「{ref}」不属于 {zone['name']}")
                continue
            access = next(s for s in zone_assess["segments"] if s["seg_id"] == seg["seg_id"])
            if not access["allowed"]:
                blocked.append({"seg_id": seg["seg_id"], "label": seg["label"], "basis": access["basis"]})
                errors.append(f"区段 {seg['label']} 当前为禁入段，不得施工：{access['basis']}")
        if errors:
            return {"ok": False, "message": "施工标准核验未通过：" + " ".join(errors),
                    "zone": zone["zone_key"], "standard_id": standard["standard_id"],
                    "blocked_segments": blocked}
        return {"ok": True, "message": f"{zone['name']} 拟实施工序符合 {standard['standard_id']}，可在核准区段施工。",
                "zone": zone["zone_key"], "standard": _deep_copy(standard)}

    # ----- 用例：登记巡查记录（可扩张禁入） -------------------------------

    def add_patrol(self, case_key: str, values: dict[str, Any]) -> dict[str, Any]:
        state = self.read_state()
        if state["cases"].get(case_key) is None:
            return {"ok": False, "message": f"根系防护案 {case_key} 不存在"}
        patrol_id = str(values.get("巡查编号") or values.get("patrol_id") or _new_id("PAT"))
        if any(p["patrol_id"] == patrol_id for p in state["patrols"]):
            return {"ok": False, "message": f"巡查记录 {patrol_id} 已存在"}
        patches = []
        raw_patches = values.get("扩张禁入") or values.get("exclusion_patches") or []
        if isinstance(raw_patches, dict):
            raw_patches = [raw_patches]
        for patch in raw_patches:
            zone = self.find_zone(state["cases"][case_key], str(patch.get("分区") or patch.get("zone_key") or ""))
            seg = self.find_segment(state["cases"][case_key], str(patch.get("区段") or patch.get("seg_id") or ""))
            if zone is None or seg is None or seg["zone_key"] != zone["zone_key"]:
                return {"ok": False, "message": f"扩张禁入补丁的分区/区段无效：{patch}"}
            patches.append({"zone_key": zone["zone_key"], "seg_id": seg["seg_id"],
                            "length_m": seg["length_m"],
                            "reason": str(patch.get("原因") or patch.get("reason") or "巡查发现根系扩张"),
                            "needs_separate_review": bool(patch.get("需另审", patch.get("needs_separate_review", True)))})
        patrol = {
            "patrol_id": patrol_id,
            "case_key": case_key,
            "title": str(values.get("标题") or values.get("title") or "根系巡查记录"),
            "inspector": str(values.get("记录人") or values.get("inspector") or PATROL_INSPECTOR),
            "inspected_at": str(values.get("巡查日期") or values.get("inspected_at") or datetime.now().date().isoformat()),
            "received_at": str(values.get("收到日期") or values.get("received_at") or datetime.now().date().isoformat()),
            "findings": str(values.get("巡查发现") or values.get("findings") or ""),
            "exclusion_patches": patches,
            "expands_exclusion": bool(patches),
        }
        with self.mutate() as st:
            st["patrols"].append(patrol)
            self._event(st, "巡查登记", f"{patrol_id} {patrol['title']}" +
                        (f"，扩张禁入：{[p['seg_id'] for p in patches]}" if patches else ""))
        return {"ok": True, "message": "巡查记录已登记；如含扩张补丁，相关区段即刻按禁入裁决。",
                "patrol": _deep_copy(patrol), "zone_assessments": self.current_scope(self.read_state(), state["cases"][case_key])}

    # ----- 用例：更正禁止/作业范围（6 米 -> 4 米） -------------------------

    def correct_scope(self, case_key: str, values: dict[str, Any]) -> dict[str, Any]:
        state = self.read_state()
        case = state["cases"].get(case_key)
        if case is None:
            return {"ok": False, "message": f"根系防护案 {case_key} 不存在"}
        zone = self.find_zone(case, str(values.get("分区") or values.get("zone_key") or ZONE_SOUTH))
        if zone is None:
            return {"ok": False, "message": "未找到要更正的分区（应为南侧作业带）"}
        operator = str(values.get("操作人") or values.get("operator") or TECHNICIAN)
        reason = str(values.get("更正原因") or values.get("reason") or
                     f"依据新一轮巡查 {PATROL_SOUTH_EXPAND} 扩张的根系禁入范围，将作业带更正为保留可施工长度。")
        patrol_ref = str(values.get("巡查记录") or values.get("patrol_id") or PATROL_SOUTH_EXPAND)

        current_ver = self.current_version(state, zone)
        # 幂等：已经是 4 米更正后的版本
        if current_ver["zone_key"] == ZONE_SOUTH and current_ver["total_length_m"] <= 4.0 and \
                float(values.get("更正长度", 4) or 4) == current_ver["total_length_m"]:
            fresh_state = self.read_state()
            assessments = self.current_scope(fresh_state, case)
            south = next(a for a in assessments if a["zone_key"] == ZONE_SOUTH)
            current_cred = next((c for c in fresh_state["credentials"]
                                 if c["zone_key"] == ZONE_SOUTH and c["status"] == "有效"
                                 and c["scope_version_id"] == current_ver["version_id"]), None)
            return {"ok": True, "message": f"南侧作业带已更正为 {current_ver['total_length_m']:g} 米，现场当前唯一可进场范围无需重复更正。",
                    "idempotent": True, "current_scope": assessments, "south_assessment": south,
                    "new_credential": current_cred}

        to_length = float(values.get("更正长度") or values.get("to_length") or 4.0)
        from_length = float(values.get("原长度") or values.get("from_length") or current_ver["total_length_m"])
        if abs(from_length - current_ver["total_length_m"]) > 1e-6:
            return {"ok": False,
                    "message": f"原长度 {from_length:g} 米与当前登记版本 {current_ver['version_id']} 的 "
                               f"{current_ver['total_length_m']:g} 米不一致，不能更正。"}
        if to_length >= from_length:
            return {"ok": False, "message": "范围更正只能收缩禁入冲突段（更正长度应小于原长度）。"}

        # 按几何分段边界切分：end_m <= to_length 的段保留为可进场，其余列为禁入。
        enterable, excluded = [], []
        for seg in zone["segments"]:
            if seg["end_m"] <= to_length + 1e-9:
                enterable.append({"seg_id": seg["seg_id"], "label": seg["label"], "length_m": seg["length_m"]})
            else:
                patrol, patch_info = find_exclusion_patch(state, zone["zone_key"], seg["seg_id"])
                excluded.append({
                    "seg_id": seg["seg_id"], "label": seg["label"], "length_m": seg["length_m"],
                    "reason": (patch_info or {}).get("reason", reason),
                    "source_patrol": (patrol["patrol_id"] if patrol else patrol_ref),
                    "needs_separate_review": bool((patch_info or {}).get("needs_separate_review", True)),
                })
        if not enterable:
            return {"ok": False, "message": "更正后没有任何保留可施工段，拒绝发布空范围。"}

        date_compact = datetime.now().strftime("%Y%m%d")
        code = zone_code(zone["zone_key"])
        new_version_id = f"SV-{code}-{to_length:g}-{date_compact}"
        if any(v["version_id"] == new_version_id for v in state["scope_versions"]):
            new_version_id = _new_id(f"SV-{code}-{to_length:g}")
        new_cred_id = f"CRED-{code}-{to_length:g}-{date_compact}"
        if any(c["credential_id"] == new_cred_id for c in state["credentials"]):
            new_cred_id = _new_id(f"CRED-{code}-{to_length:g}")
        correction_id = _new_id("CORR")

        with self.mutate() as st:
            cs = st["cases"][case_key]
            z = next(z for z in cs["zones"] if z["zone_key"] == zone["zone_key"])
            old_ver = next(v for v in st["scope_versions"] if v["version_id"] == current_ver["version_id"])
            old_ver["status"] = f"历史版本·原{from_length:g}米曾生效（已更正）"
            old_ver["effective_to"] = datetime.now().date().isoformat()
            old_ver["superseded_by"] = new_version_id

            new_version = {
                "version_id": new_version_id,
                "case_key": case_key,
                "zone_key": zone["zone_key"],
                "kind": "禁止范围更正",
                "label": f"{zone['name']}更正后{to_length:g}米范围",
                "total_length_m": to_length,
                "enterable": enterable,
                "excluded": excluded,
                "source_type": "范围更正+巡查记录",
                "source_ref": patrol_ref,
                "approved_by": operator,
                "approved_at": _now(),
                "status": "当前有效",
                "was_effective": True,
                "effective_from": datetime.now().date().isoformat(),
                "effective_to": None,
                "superseded_by": None,
                "note": reason,
            }
            st["scope_versions"].append(new_version)
            z["current_scope_version_id"] = new_version_id
            z["approved_length_m"] = to_length
            z["corrected_from_m"] = from_length
            z["correction_count"] = z.get("correction_count", 0) + 1

            # 旧凭据标记被新许可替代（其“真正发出且曾生效”的事实保留）
            for cred in st["credentials"]:
                if cred["case_key"] == case_key and cred["zone_key"] == zone["zone_key"] \
                        and cred["scope_version_id"] == current_ver["version_id"] and cred["status"] != "已履约归档":
                    cred["status"] = "历史凭据·已被新许可替代（原范围曾生效）"
                    cred["superseded_by"] = new_cred_id

            standard_id = zone["standard_id"]
            new_credential = {
                "credential_id": new_cred_id,
                "case_key": case_key,
                "plan_id": case.get("primary_plan_id"),
                "plan_code": "CONS-0004",
                "kind": "防护区施工凭据（更正后新许可）",
                "zone_key": zone["zone_key"],
                "scope_version_id": new_version_id,
                "standard_id": standard_id,
                "work_items": ["防护布设", "人工开挖"],
                "segments": [e["seg_id"] for e in enterable],
                "issued_by": operator,
                "issued_at": _now(),
                "status": "有效",
                "superseded_by": None,
                "note": f"南侧6米更正为{to_length:g}米后，对保留段发出的新施工凭据；禁入段{[e['seg_id'] for e in excluded]}需另审。",
            }
            st["credentials"].append(new_credential)

            correction = {
                "correction_id": correction_id,
                "case_key": case_key,
                "zone_key": zone["zone_key"],
                "zone_name": zone["name"],
                "operator": operator,
                "corrected_at": _now(),
                "from_length_m": from_length,
                "to_length_m": to_length,
                "from_version_id": current_ver["version_id"],
                "to_version_id": new_version_id,
                "patrol_id": patrol_ref,
                "reason": reason,
                "enterable_segments": enterable,
                "excluded_segments": excluded,
                "new_credential_id": new_cred_id,
                "single_current_scope": True,
            }
            st["corrections"].append(correction)
            self._event(st, "范围更正",
                        f"{operator}将{zone['name']} {from_length:g}米更正为{to_length:g}米；"
                        f"当前唯一可进场：{[e['seg_id'] for e in enterable]}；禁入另审：{[e['seg_id'] for e in excluded]}；"
                        f"新发凭据 {new_cred_id}。")

        # 镜像到同古树的根系保护记录（ROOT-0001/ROOT-0004），使通用接口/页面也能核对更正留痕
        correction_mirror = {
            "更正编号": correction_id,
            "分区": zone["name"],
            "操作人": operator,
            "更正时间": correction["corrected_at"],
            "原作业带长度": f"{from_length:g}米",
            "更正后长度": f"{to_length:g}米",
            "依据巡查记录": patrol_ref,
            "更正后可进场区段": "、".join(e["label"] for e in enterable),
            "新增禁入/另审段": "、".join(e["label"] for e in excluded),
            "新施工凭据": new_cred_id,
            "更正原因": reason,
        }
        self._mirror_root_tree(case["tree_code"],
                               self.append_mirrored("范围更正记录", "更正编号", correction_mirror))

        fresh = self.read_state()
        assessments = self.current_scope(fresh, fresh["cases"][case_key])
        return {
            "ok": True,
            "message": f"已在根系保护记录中把{zone['name']}由{from_length:g}米更正为{to_length:g}米；"
                       f"现场当前只有一份可实际进场范围：{ '、'.join(e['label'] for e in enterable) }。",
            "correction": correction,
            "new_credential": _deep_copy(new_credential),
            "original_six_meter_effective": {
                "yes": True,
                "version_id": current_ver["version_id"],
                "credential_id": CRED_SOUTH_6,
                "statement": "原6米版本曾于2026-11-20核定生效并据此发出旧凭据与旧领工，更正后转为历史版本，记录保留可查。",
            },
            "current_scope": assessments,
        }

    # ----- 用例：养护班领取任务（核验凭据，只给可执行范围） ---------------

    def claim_plan(self, plan_id: int, values: dict[str, Any]) -> dict[str, Any]:
        located = self.case_for_plan(plan_id)
        plan_row = store.find("conserve_plan", int(plan_id))
        if located is None and plan_row is None:
            return {"ok": False, "message": f"养护方案 {plan_id} 不存在"}
        if located is None:
            return {"ok": False, "message": f"养护方案 {plan_id} 未关联防护区施工凭据案，不能领取任务。"}
        case_key, case, _ = located
        crew = str(values.get("班组") or values.get("crew") or CREW_NAME)
        leader = str(values.get("班组长") or values.get("领取人") or values.get("leader") or CREW_LEADER)

        state = self.read_state()
        # 幂等：同一班组对同一方案已有进行中的领取任务，直接返回接续详情
        active = next((c for c in state["claims"]
                       if int(c.get("plan_id", -1)) == int(plan_id) and c["crew"] == crew
                       and c.get("task_status") == "已领取·接续进行中"), None)
        if active is not None:
            return {"ok": True, "idempotent": True,
                    "message": f"{crew}已领取该养护任务，作业处于接续进行中，未重复发单。",
                    "claim": _deep_copy(active), "start_detail": self.start_detail(plan_id)}

        assessments = self.current_scope(state, case)
        granted, blocked, checks = [], [], []
        for assessment in assessments:
            for seg in assessment["segments"]:
                # 凭据是防护区/作业区级别的施工授权：核验“有效 + 绑定当前范围版本 +
                # 覆盖该段 + 与分区标准一致”；优先采用本方案名下凭据，其次同案凭据。
                seg_creds = [c for c in state["credentials"]
                             if c["case_key"] == case_key and c["zone_key"] == assessment["zone_key"]
                             and c["status"] == "有效"
                             and c["scope_version_id"] == assessment["current_scope_version_id"]
                             and seg["seg_id"] in c["segments"]]
                cred = next((c for c in seg_creds if int(c.get("plan_id", -1)) == int(plan_id)),
                            seg_creds[0] if seg_creds else None)
                check_item = {
                    "zone_key": assessment["zone_key"], "seg_id": seg["seg_id"], "label": seg["label"],
                    "access": seg["access"], "standard_id": assessment["standard"]["standard_id"],
                    "scope_version_id": assessment["current_scope_version_id"],
                    "credential_id": cred["credential_id"] if cred else None,
                    "credential_status": cred["status"] if cred else None,
                    "work_items_on_credential": cred["work_items"] if cred else [],
                }
                checks.append(check_item)
                if seg["allowed"] and cred is not None:
                    granted.append({**check_item, "executable_work": cred["work_items"]})
                elif not seg["allowed"]:
                    blocked.append({**check_item, "reason": seg["basis"],
                                    "needs_separate_review": bool(seg.get("needs_separate_review", True))})
                else:
                    blocked.append({**check_item, "reason": "区段可进场但未核验到绑定当前范围版本的有效施工凭据",
                                    "needs_separate_review": False})
        if not granted:
            return {"ok": False,
                    "message": "领取任务核验未通过：没有任何区段同时满足“当前可进场 + 有效防护区施工凭据 + 分区标准”。",
                    "credential_checks": checks, "blocked": blocked}

        claim_id = _new_id("CLM")
        task_id = _new_id("TASK-NEW")
        with self.mutate() as st:
            cs = st["cases"][case_key]
            old_task = next((t for t in st["tasks"] if t["task_id"] == TASK_OLD), None)
            carried_items = []
            if old_task is not None:
                for item in old_task["items"]:
                    receipt = next((r for r in st["receipts"] if r.get("receipt_id") == item.get("receipt_id")), None)
                    if item["work_type"] == "防护布设" and item.get("receipt_id"):
                        carry_status = f"防护布设已实际登记并回执（{item['receipt_id']}），随新任务接续核对"
                    elif item["work_type"] == "开挖作业":
                        attempt = next((a for a in reversed(st["attempts"])
                                        if a.get("task_id") == old_task["task_id"]), None)
                        if attempt:
                            review = [r["seg_id"] for r in attempt.get("segment_results", []) if r.get("needs_separate_review")]
                            carry_status = (f"开挖手续已核对：{('、'.join(review))} 需另审，"
                                            "保留4米段可按新凭据实施；作业未实际开工，随新任务接续")
                        else:
                            carry_status = "开挖手续已领取未开工，随新任务接续"
                    else:
                        carry_status = item["status"]
                    carried_items.append({**_deep_copy(item), "carry_status": carry_status,
                                          "continuation_of": old_task["task_id"]})
            claim = {
                "claim_id": claim_id,
                "case_key": case_key,
                "plan_id": int(plan_id),
                "plan_code": (plan_row or {}).get("方案编号", f"CONS-{plan_id:04d}"),
                "crew": crew,
                "leader": leader,
                "claimed_at": _now(),
                "task_id": task_id,
                "parent_task_id": TASK_OLD if old_task else None,
                "task_status": "已领取·接续进行中",
                "credential_checks": checks,
                "granted_segments": [{"zone_key": g["zone_key"], "seg_id": g["seg_id"], "label": g["label"],
                                      "credential_id": g["credential_id"], "standard_id": g["standard_id"],
                                      "executable_work": g["executable_work"]} for g in granted],
                "blocked_segments": blocked,
                "message": f"凭据核验通过，只下发 {len(granted)} 个当下可执行区段；{len(blocked)} 个禁入/待审段不下发。",
            }
            st["claims"].append(claim)
            new_task = {
                "task_id": task_id,
                "case_key": case_key,
                "plan_id": int(plan_id),
                "plan_code": claim["plan_code"],
                "crew": crew,
                "leader": leader,
                "order_label": "更正4米后养护班新领取任务",
                "kind": "新领取",
                "parent_task_id": TASK_OLD if old_task else None,
                "claimed_at": _now(),
                "updated_at": _now(),
                "status": "已领取·接续进行中",
                "scope_version_ids": list({g["scope_version_id"] for g in granted}),
                "credential_ids": list({g["credential_id"] for g in granted if g["credential_id"]}),
                "items": carried_items or [{"item_id": _new_id("WI"), "name": "分区养护施工",
                                             "work_type": "养护作业", "segments": [g["seg_id"] for g in granted],
                                             "status": "已领取", "actual_segments": []}],
                "new_granted_segments": [{"zone_key": g["zone_key"], "seg_id": g["seg_id"]} for g in granted],
            }
            st["tasks"].append(new_task)
            self._event(st, "领取任务",
                        f"{crew}提交领取 {claim['plan_code']}（{claim_id}），核验凭据后下发区段 "
                        f"{[g['seg_id'] for g in granted]}，接续旧领工 {TASK_OLD}；禁入/另审 {[b['seg_id'] for b in blocked]}。")

        # 镜像养护方案状态：领取即开工（实施中）
        self._mirror_plan(int(plan_id), lambda row: (
            row.update({
                "status": "实施中",
                "pending": True,
                "abnormal": False,
                "班组": crew,
                "班组长": leader,
                "领取时间": claim["claimed_at"],
                "领取单号": claim_id,
                "接续旧领工": TASK_OLD if old_task else None,
                "当前可进场区段": "、".join(g["label"] for g in granted),
                "禁入待另审区段": "、".join(b["label"] for b in blocked) if blocked else "",
            })
        ))
        detail = self.start_detail(plan_id)
        return {"ok": True, "message": claim["message"], "claim": claim, "task_id": task_id,
                "granted_segments": claim["granted_segments"], "blocked_segments": blocked,
                "start_detail": detail}

    # ----- 用例：登记防护布设（只能登记实际进入的非禁区） -----------------

    def register_setup(self, plan_id: int, values: dict[str, Any]) -> dict[str, Any]:
        located = self.case_for_plan(plan_id)
        if located is None:
            return {"ok": False, "message": f"养护方案 {plan_id} 未关联根系防护案。"}
        case_key, case, state0 = located
        crew = str(values.get("班组") or values.get("crew") or CREW_NAME)
        task_ref = str(values.get("领工编号") or values.get("task_id") or TASK_OLD)
        seg_refs = values.get("区段") or values.get("segments") or []
        if isinstance(seg_refs, str):
            seg_refs = [seg_refs]

        state = self.read_state()
        old_task = next((t for t in state["tasks"] if t["task_id"] == task_ref and t["case_key"] == case_key),
                        next((t for t in state["tasks"] if t["case_key"] == case_key and t["crew"] == crew
                              and t["kind"] == "旧领工"), None))
        if old_task is None:
            return {"ok": False, "message": "找不到班组对应的原领工任务，无法按原领工登记布设。"}
        setup_item = next((i for i in old_task["items"] if i["work_type"] == "防护布设"), None)

        # 未显式给区段时：从原领工的布设区段中取“当下仍可进场”的部分（即保留4米 S-A）
        if not seg_refs:
            candidate_refs = setup_item["segments"] if setup_item else []
            assessments = self.current_scope(state, case)
            allowed_ids = {s["seg_id"] for a in assessments for s in a["segments"] if s["allowed"]}
            seg_refs = [sid for sid in candidate_refs if sid in allowed_ids]
            if not seg_refs:
                seg_refs = allowed_ids

        requested = []
        blocked = []
        for ref in seg_refs:
            seg = self.find_segment(case, str(ref))
            if seg is None:
                return {"ok": False, "message": f"布设区段「{ref}」在防护案中不存在。"}
            zone = next(z for z in case["zones"] if z["zone_key"] == seg["zone_key"])
            access = self.segment_access(state, case, zone, seg)
            requested.append({**seg, **access})
            if not access["allowed"]:
                blocked.append({"seg_id": seg["seg_id"], "label": seg["label"], "basis": access["basis"]})
        if blocked:
            return {"ok": False,
                    "message": "登记防护布设被拒绝：班组不得进入巡查扩张的新增禁区；请只登记保留可施工段。"
                               + " 冲突段：" + "；".join(f"{b['label']}（{b['basis']}）" for b in blocked),
                    "blocked_segments": blocked, "requested_segments": [r["seg_id"] for r in requested]}

        # 标准绑定校验（若调用方显式带了标准编号）
        std_id = str(values.get("标准编号") or values.get("standard_id") or "").strip()
        if std_id:
            for seg in requested:
                zone = next(z for z in case["zones"] if z["zone_key"] == seg["zone_key"])
                if std_id != zone["standard_id"]:
                    return {"ok": False,
                            "message": f"标准跨区代用被拒绝：{seg['zone_name']} 不得使用 {std_id} 的措施。"}

        entered = [{"zone_key": s["zone_key"], "seg_id": s["seg_id"], "label": s["label"], "length_m": s["length_m"]}
                   for s in requested]
        receipt_id = _new_id("RCPT")
        with self.mutate() as st:
            cs = st["cases"][case_key]
            task = next(t for t in st["tasks"] if t["task_id"] == old_task["task_id"])
            item = next((i for i in task["items"] if i["work_type"] == "防护布设"), None)
            # 幂等：同一工序已登记过相同实际区段的回执
            existing = next((r for r in st["receipts"] if r.get("task_id") == task["task_id"]
                             and r.get("work_item", "").startswith("防护布设")), None)
            if existing and set(e["seg_id"] for e in existing["entered_segments"]) == {e["seg_id"] for e in entered}:
                return {"ok": True, "idempotent": True,
                        "message": "该布设已按相同区段登记现场回执，不重复回写。",
                        "receipt": _deep_copy(existing)}
            receipt = {
                "receipt_id": receipt_id,
                "case_key": case_key,
                "root_record_id": ROOT_RECORD_ID,
                "plan_id": task.get("plan_id"),
                "plan_code": task.get("plan_code"),
                "task_id": task["task_id"],
                "crew": crew,
                "leader": old_task.get("leader", CREW_LEADER),
                "work_item": "防护布设（按原领工实际登记，未进入禁区）",
                "entered_segments": entered,
                "not_entered_segments": [],
                "registered_by": crew,
                "receipt_recorder": PATROL_INSPECTOR,
                "recorded_at": _now(),
                "note": f"养护班从原领工 {task['task_id']} 实际登记布设，实际进入："
                        + "、".join(e["label"] for e in entered) + "；新增禁区段未进入。",
            }
            st["receipts"].append(receipt)
            if item is not None:
                item["status"] = "已登记·实际布设完成"
                item["actual_segments"] = [e["seg_id"] for e in entered]
                item["receipt_id"] = receipt_id
            task["status"] = "布设已登记（保留4米段）·开挖核对中"
            task["updated_at"] = receipt["recorded_at"]
            self._event(st, "现场回执",
                        f"{receipt_id} 回写ROOT-0004：{crew}防护布设实际进入 {[e['seg_id'] for e in entered]}，未进入新增禁区。")

        # 回写根系保护记录：现场回执列表（同古树的 ROOT-0001/ROOT-0004 均可见，按回执编号去重）
        receipt_mirror = {
            "回执编号": receipt_id,
            "关联任务": old_task["task_id"],
            "关联方案": old_task.get("plan_code"),
            "班组": crew,
            "作业项": "防护布设",
            "实际进入地块": "、".join(e["label"] for e in entered),
            "进入区段编号": [e["seg_id"] for e in entered],
            "未进入区段": [b["label"] for b in blocked],
            "回执记录人": PATROL_INSPECTOR,
            "回执时间": receipt["recorded_at"],
            "回执说明": receipt["note"],
        }
        self._mirror_root_tree(case["tree_code"],
                               self.append_mirrored("现场回执", "回执编号", receipt_mirror))
        return {"ok": True,
                "message": f"防护布设已按原领工实际登记并回写根系保护现场回执：实际进入 {'、'.join(e['label'] for e in entered)}；"
                           "新增禁区段未进入。",
                "receipt": receipt, "entered_segments": entered, "task_id": old_task["task_id"]}

    # ----- 用例：尝试开挖（核验真正发出的凭据与需另审段） -------------------

    def attempt_excavation(self, plan_id: int, values: dict[str, Any]) -> dict[str, Any]:
        located = self.case_for_plan(plan_id)
        if located is None:
            return {"ok": False, "message": f"养护方案 {plan_id} 未关联根系防护案。"}
        case_key, case, _ = located
        crew = str(values.get("班组") or values.get("crew") or CREW_NAME)
        task_ref = str(values.get("领工编号") or values.get("task_id") or TASK_OLD)
        seg_refs = values.get("区段") or values.get("segments") or []
        if isinstance(seg_refs, str):
            seg_refs = [seg_refs]
        state = self.read_state()
        old_task = next((t for t in state["tasks"] if t["task_id"] == task_ref and t["case_key"] == case_key),
                        next((t for t in state["tasks"] if t["case_key"] == case_key and t["crew"] == crew
                              and t["kind"] == "旧领工"), None))
        excav_item = next((i for i in (old_task["items"] if old_task else []) if i["work_type"] == "开挖作业"), None)
        if not seg_refs and excav_item is not None:
            seg_refs = list(excav_item["segments"])  # 用旧开挖手续覆盖的原6米两段去尝试
        if not seg_refs:
            seg_refs = [s["seg_id"] for z in case["zones"] for s in z["segments"]]

        results = []
        for ref in seg_refs:
            seg = self.find_segment(case, str(ref))
            if seg is None:
                return {"ok": False, "message": f"开挖区段「{ref}」在防护案中不存在。"}
            zone = next(z for z in case["zones"] if z["zone_key"] == seg["zone_key"])
            standard = state["standards"][zone["standard_id"]]
            access = self.segment_access(state, case, zone, seg)
            creds = [c for c in state["credentials"]
                     if c["case_key"] == case_key and c["zone_key"] == zone["zone_key"]
                     and "开挖作业" in c.get("work_items", []) and seg["seg_id"] in c["segments"]]
            valid_creds = [c for c in creds if c["status"] == "有效"]
            paper_no = excav_item["paper_no"] if excav_item and seg["zone_key"] == ZONE_SOUTH else None
            standard_allows = any("开挖" in w for w in standard["allowed_work"]) and \
                not any("开挖" in w and "禁止" in w for w in standard["forbidden_work"]) or \
                (zone["zone_key"] == ZONE_SOUTH and "人工开挖" in standard["allowed_work"])
            allowed = bool(access["allowed"] and standard_allows and (valid_creds or creds))
            if not access["allowed"]:
                reason = (f"禁入裁决：{access['basis']}；旧凭据/开挖手续不能覆盖巡查扩张，"
                          "该段需要另审（根系保护更正范围后仍不得进场）。")
            elif not standard_allows:
                reason = f"分区标准 {standard['standard_id']} 不允许开挖（最大开挖深度 {standard['max_excavation_cm']}cm）。"
            elif not creds:
                reason = "未查到覆盖该区段开挖作业的已发出施工凭据。"
            else:
                cur = valid_creds[0] if valid_creds else creds[0]
                reason = (f"凭据核验通过：{cur['credential_id']}（状态 {cur['status']}，范围版本 {cur['scope_version_id']}）"
                          f"+ 开挖手续 {paper_no or '无'}；按 {standard['standard_id']} 限人工浅开挖≤{standard['max_excavation_cm']}cm。")
                if cur["status"] != "有效":
                    reason += " 注意：所凭为旧版本凭据，正式施工前应以更正后新许可为准。"
            results.append({
                "seg_id": seg["seg_id"], "label": seg["label"], "zone_key": zone["zone_key"],
                "access": access["access"], "allowed": allowed,
                "needs_separate_review": (not access["allowed"]) or bool(seg.get("needs_separate_review")),
                "reason": reason,
                "standard_id": standard["standard_id"], "max_excavation_cm": standard["max_excavation_cm"],
                "credentials_checked": [{"credential_id": c["credential_id"], "status": c["status"],
                                          "scope_version_id": c["scope_version_id"]} for c in creds],
                "excavation_paper": paper_no,
            })
        blocked = [r for r in results if not r["allowed"]]
        review_segments = [r for r in results if r["needs_separate_review"]]
        attempt_id = _new_id("ATT")
        with self.mutate() as st:
            st["attempts"].append({
                "attempt_id": attempt_id, "case_key": case_key, "plan_id": int(plan_id),
                "task_id": old_task["task_id"] if old_task else None, "crew": crew,
                "attempted_at": _now(), "requested_segments": seg_refs,
                "segment_results": results,
                "blocked_segments": [r["seg_id"] for r in blocked],
                "review_segments": [r["seg_id"] for r in review_segments],
            })
            if old_task is not None and excav_item is not None:
                task = next(t for t in st["tasks"] if t["task_id"] == old_task["task_id"])
                item = next(i for i in task["items"] if i["item_id"] == excav_item["item_id"])
                if blocked:
                    item["status"] = "核对受阻·" + "、".join(r["seg_id"] for r in blocked) + "需另审"
                else:
                    item["status"] = "核对通过·可开工"
                task["status"] = "开挖凭据已核对" + ("·存在需另审段" if blocked else "·可继续")
                task["updated_at"] = _now()
            self._event(st, "开挖核对",
                        f"{crew}尝试开挖 {seg_refs}：可施工 {[r['seg_id'] for r in results if r['allowed']]}，"
                        f"拒绝/另审 {[r['seg_id'] for r in blocked]}。")
        message = (
            "开挖尝试已核对真正发出的施工凭据："
            + "；".join(r["label"] + ("可开挖" if r["allowed"] else "不得开挖（需另审）") for r in results)
            + "。"
        )
        return {"ok": True, "message": message, "attempt_id": attempt_id, "segment_results": results,
                "allowed_segments": [r["seg_id"] for r in results if r["allowed"]],
                "blocked_segments": blocked, "review_segments": review_segments}

    # ----- 通用动作分派入口（供模块服务调用） ------------------------------

    def dispatch_plan_action(self, plan_id: int, kind: str, values: dict[str, Any]):
        """返回 (entry_dict|None, message)；业务硬失败返回 (None, message)。"""
        try:
            if kind == "claim":
                result = self.claim_plan(plan_id, values)
            elif kind == "setup":
                result = self.register_setup(plan_id, values)
            elif kind == "excavate":
                result = self.attempt_excavation(plan_id, values)
            else:
                return None, f"未知根系防护动作：{kind}"
        except WorkflowRuleError as exc:
            return None, str(exc)
        if not result.get("ok"):
            return None, result.get("message", "根系防护工作流核验未通过")
        entry = store.find("conserve_plan", int(plan_id)) or {"id": plan_id}
        entry = _deep_copy(entry)
        entry["开工详情"] = self.start_detail(plan_id)
        entry.setdefault("workflow_result", result)
        return entry, result.get("message", "操作完成")

    def dispatch_root_action(self, root_record_id: int, kind: str, values: dict[str, Any]):
        located = self.case_for_root(int(root_record_id))
        if located is None:
            # 允许通过 values 显式指定案号
            case_key = str(values.get("案号") or values.get("case_key") or "")
            if case_key and self.read_state()["cases"].get(case_key):
                case_key = case_key
            else:
                return None, f"根系保护记录 {root_record_id} 未关联分区防护案，不能执行分区作业动作。"
        else:
            case_key, _ = located
        try:
            if kind == "check":
                result = self.check_standards(case_key, values)
            elif kind == "patrol":
                result = self.add_patrol(case_key, values)
            elif kind == "correct":
                result = self.correct_scope(case_key, values)
            else:
                return None, f"未知根系保护动作：{kind}"
        except WorkflowRuleError as exc:
            return None, str(exc)
        if not result.get("ok"):
            return None, result.get("message", "根系防护操作未通过核验")
        entry = store.find("root_protect", int(root_record_id)) or {"id": root_record_id}
        entry = _deep_copy(entry)
        detail = self.case_detail(case_key)
        entry["分区防护案"] = {
            "case_key": case_key,
            "zone_assessments": detail["zone_assessments"] if detail else [],
            "corrections": detail["corrections"] if detail else [],
            "receipts": detail["receipts"] if detail else [],
        }
        entry.setdefault("workflow_result", result)
        return entry, result.get("message", "操作完成")


workflow = RootWorkflow()
