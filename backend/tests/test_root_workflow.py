"""根系防护分区施工凭据 + 养护任务接续 的端到端情景测试。

覆盖任务叙述中的完整链路：
- 种子情景：技术员核过南侧6米；养护班已领防护布设与开挖手续（均未开工）；
  新一轮巡查把南侧4–6米扩张为新增禁区，保留4米仍可布设；北侧保护带标准独立；
  CONS-0005 已验收并冻结开工当时范围与所凭巡查记录。
- 班组按原领工登记不进禁区的4米布设 -> 现场回执回写 ROOT-0004；
- 尝试开挖 -> 核对真正发出的凭据，S-A 可开挖、S-B 拒绝并需另审；
- 根系保护更正南侧6米为4米 -> 唯一当前可进场范围 + 新许可；原6米曾生效可查；
- 养护班领取任务 -> 凭据核验、只下发可执行区段、同班组接续链；
- 任何路径都不能让班组进入新增禁区；历史已验收范围保持可查。
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def rw_client():
    """每个测试使用独立临时数据库并重新导入 app，确保种子与工作流表隔离。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path
    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]
    from app.main import app
    client = TestClient(app)
    yield client
    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        os.environ.pop("WORKBENCH_DB", None)
    try:
        os.unlink(path)
    except OSError:
        pass


CASE = "ROOT-CASE-TREE-0002"


def post_action(client, module, entry_id, action, values=None):
    return client.post(
        f"/api/{module}/{entry_id}/actions",
        json={"action": action, "values": values or {}},
    )


class TestSeedScenario:
    def test_seed_has_two_belts_with_distinct_standards(self, rw_client):
        data = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        zones = {z["zone_key"]: z for z in data["case"]["zones"]}
        assert set(zones) == {"Z-NORTH", "Z-SOUTH"}
        north_std = data["standards"]["STD-N-2026"]
        south_std = data["standards"]["STD-S-2026"]
        # 两套标准/措施分区绑定，明确不能代用
        assert "木桩围栏" in north_std["measures"]
        assert "透气砖" in south_std["measures"]
        assert north_std["standard_id"] != south_std["standard_id"]
        # 种子初始裁决：南侧 S-B 已被巡查扩张为禁入，S-A 4米仍可施工
        south = next(a for a in data["zone_assessments"] if a["zone_key"] == "Z-SOUTH")
        assert south["enterable_segments"] == ["S-A"]
        assert south["blocked_segments"] == ["S-B"]
        sb = next(s for s in south["segments"] if s["seg_id"] == "S-B")
        assert sb["allowed"] is False
        assert "PAT-20261203-EXPAND" in sb["basis"]

    def test_seed_old_claim_two_items_not_started_with_real_credential(self, rw_client):
        data = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        old_task = next(t for t in data["tasks"] if t["task_id"] == "TASK-OLD-20261120")
        assert old_task["crew"] == "养护班"
        assert {i["work_type"] for i in old_task["items"]} == {"防护布设", "开挖作业"}
        assert all(i["status"] == "未开工" for i in old_task["items"])
        cred6 = next(c for c in data["credentials"] if c["credential_id"] == "CRED-S-6-20261120")
        assert cred6["scope_version_id"] == "SV-S-6-20261120"
        assert set(cred6["segments"]) == {"S-A", "S-B"}
        assert "开挖作业" in cred6["work_items"]

    def test_accepted_plan_snapshot_is_queryable_with_scope_and_patrol(self, rw_client):
        resp = rw_client.get("/api/root-workflow/plans/5/start-detail")
        assert resp.status_code == 200
        detail = resp.json()
        snap = detail["frozen_start_snapshot"]
        assert snap["plan_code"] == "CONS-0005"
        assert snap["frozen"] is True
        assert snap["relied_patrol_ids"] == ["PAT-20260912-N"]
        start_scope = snap["start_scope"][0]
        assert start_scope["scope_version_id"] == "SV-N-20260912"
        assert start_scope["enterable_segments"] == ["N-1", "N-2"]
        # 通用养护方案接口同样能打开开工详情
        plan5 = rw_client.get("/api/conserve_plan/5").json()
        assert plan5["status"] == "已验收"
        assert plan5["开工详情"]["frozen_start_snapshot"]["plan_code"] == "CONS-0005"

    def test_original_6m_was_effective_at_seed(self, rw_client):
        detail = rw_client.get("/api/root-workflow/plans/4/start-detail").json()
        answer = detail["answers"]["原6米是否已生效"]
        assert answer["answer"] is True
        assert answer["scope_version"]["version_id"] == "SV-S-6-20261120"
        assert answer["effective_evidence"]["credential_id"] == "CRED-S-6-20261120"
        assert answer["effective_evidence"]["old_task_id"] == "TASK-OLD-20261120"


class TestCanonicalScenarioFlow:
    def test_full_narrative_and_final_state(self, rw_client):
        # 1) 按分区核对施工标准：每块保护带给出依据
        resp = post_action(rw_client, "root_protect", 4, "核对分区标准", {"操作人": "林技术员"})
        assert resp.json()["ok"] is True, resp.json()
        verdicts = resp.json()["entry"]["分区防护案"]["zone_assessments"]
        assert {v["zone_key"] for v in verdicts} == {"Z-NORTH", "Z-SOUTH"}
        south = next(v for v in verdicts if v["zone_key"] == "Z-SOUTH")
        assert south["verdict"] == "部分可施工"
        assert "STD-S-2026" in south["basis"]
        north = next(v for v in verdicts if v["zone_key"] == "Z-NORTH")
        assert "STD-N-2026" in north["basis"]

        # 2) 北侧标准不得代用到南侧
        bad = rw_client.post(
            f"/api/root-workflow/cases/{CASE}/validate-work",
            json={"分区": "南侧作业带", "标准编号": "STD-N-2026", "作业类型": "防护布设"},
        ).json()
        assert bad["ok"] is False and "代用" in bad["message"]
        good = rw_client.post(
            f"/api/root-workflow/cases/{CASE}/validate-work",
            json={"分区": "南侧作业带", "标准编号": "STD-S-2026", "作业类型": "人工开挖", "区段": ["S-A"]},
        ).json()
        assert good["ok"] is True, good

        # 3) 班组从原领工实际登记“不进入禁区”的布设（默认只取原工序中仍可进场的 S-A 4米）
        resp = post_action(rw_client, "conserve_plan", 4, "登记防护布设", {"班组": "养护班"})
        body = resp.json()
        assert body["ok"] is True, body
        receipt = body["entry"]["workflow_result"]["receipt"]
        assert [e["seg_id"] for e in receipt["entered_segments"]] == ["S-A"]
        # 现场回执回到根系保护记录 ROOT-0004
        root4 = rw_client.get("/api/root_protect/4").json()
        mirrored = root4["现场回执"]
        assert any(r["回执编号"] == receipt["receipt_id"] for r in mirrored)
        latest = mirrored[-1]
        assert latest["进入区段编号"] == ["S-A"]
        assert "4米" in latest["实际进入地块"]

        # 3b) 试图把布设登记到新增禁区 S-B 必须被拒绝，且不得产生回执
        before_receipts = len(rw_client.get(f"/api/root-workflow/cases/{CASE}").json()["receipts"])
        blocked_setup = post_action(rw_client, "conserve_plan", 4, "登记防护布设",
                                     {"班组": "养护班", "区段": ["S-B"]})
        assert blocked_setup.json()["ok"] is False
        assert "禁区" in blocked_setup.json()["message"]
        after = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        assert len(after["receipts"]) == before_receipts
        assert not any("S-B" in [e["seg_id"] for e in r["entered_segments"]] for r in after["receipts"])

        # 4) 再尝试开挖（沿用旧开挖手续覆盖的原6米两段）：核对真正发出的凭据与另审段
        resp = post_action(rw_client, "conserve_plan", 4, "尝试开挖", {"班组": "养护班"})
        body = resp.json()
        assert body["ok"] is True, body
        results = body["entry"]["workflow_result"]["segment_results"]
        by_seg = {r["seg_id"]: r for r in results}
        assert by_seg["S-A"]["allowed"] is True
        assert by_seg["S-A"]["credentials_checked"][0]["credential_id"] == "CRED-S-6-20261120"
        assert by_seg["S-B"]["allowed"] is False
        assert by_seg["S-B"]["needs_separate_review"] is True
        assert "PAT-20261203-EXPAND" in by_seg["S-B"]["reason"] or "禁入" in by_seg["S-B"]["reason"]
        wf = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        old_task = next(t for t in wf["tasks"] if t["task_id"] == "TASK-OLD-20261120")
        exc_item = next(i for i in old_task["items"] if i["work_type"] == "开挖作业")
        assert "S-B" in exc_item["status"] and "另审" in exc_item["status"]

        # 5) 在根系保护更正南侧6米作业带为4米
        resp = post_action(rw_client, "root_protect", 4, "更正禁入范围",
                            {"原长度": 6, "更正长度": 4, "操作人": "林技术员"})
        body = resp.json()
        assert body["ok"] is True, body
        corr = body["entry"]["workflow_result"]["correction"]
        assert corr["from_length_m"] == 6 and corr["to_length_m"] == 4
        assert [e["seg_id"] for e in corr["enterable_segments"]] == ["S-A"]
        assert [e["seg_id"] for e in corr["excluded_segments"]] == ["S-B"]
        new_cred = body["entry"]["workflow_result"]["new_credential"]
        assert new_cred["scope_version_id"] == "SV-S-4-20261207"
        assert new_cred["status"] == "有效" and new_cred["segments"] == ["S-A"]
        # 根系保护记录留下更正留痕
        root4 = rw_client.get("/api/root_protect/4").json()
        assert len(root4["范围更正记录"]) == 1
        assert root4["范围更正记录"][0]["更正后长度"] == "4米"

        # 5b) 更正后现场每个分区只有一份当前有效范围；原6米转为历史且曾生效
        wf = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        south_versions = [v for v in wf["scope_versions"] if v["zone_key"] == "Z-SOUTH"]
        current = [v for v in south_versions if v["status"] == "当前有效"]
        assert len(current) == 1 and current[0]["version_id"] == "SV-S-4-20261207"
        old6 = next(v for v in south_versions if v["version_id"] == "SV-S-6-20261120")
        assert old6["was_effective"] is True and "历史" in old6["status"]
        old_cred6 = next(c for c in wf["credentials"] if c["credential_id"] == "CRED-S-6-20261120")
        assert "历史凭据" in old_cred6["status"]
        # 通用详情接口的“原6米是否已生效”仍给出肯定证据
        detail = rw_client.get("/api/root-workflow/plans/4/start-detail").json()
        assert detail["answers"]["原6米是否已生效"]["answer"] is True

        # 6) 同时由养护班提交领取任务（核验新凭据，只给可执行范围，建立接续）
        resp = post_action(rw_client, "conserve_plan", 4, "领取任务", {"班组": "养护班"})
        body = resp.json()
        assert body["ok"] is True, body
        plan_entry = body["entry"]
        assert plan_entry["status"] == "实施中"
        claim = body["entry"]["开工详情"]["latest_claim"]
        assert claim["crew"] == "养护班"
        granted_ids = {g["seg_id"] for g in claim["granted_segments"]}
        assert granted_ids == {"N-1", "N-2", "S-A"}
        blocked_ids = {b["seg_id"] for b in claim["blocked_segments"]}
        assert blocked_ids == {"S-B"}
        assert claim["parent_task_id"] == "TASK-OLD-20261120"

        # 7) 重新打开养护开工详情：当下能进入哪个区段
        detail = rw_client.get("/api/conserve_plan/4").json()["开工详情"]
        entry_ids = {e["seg_id"] for e in detail["answers"]["班组当下能进入哪个区段"]["enterable"]}
        assert entry_ids == {"N-1", "N-2", "S-A"}
        blocked_now = {b["seg_id"] for b in detail["answers"]["班组当下能进入哪个区段"]["blocked"]}
        assert blocked_now == {"S-B"}
        # 接续链可追踪：旧领工两项工序 + 新领取任务
        chain_ids = {t["task_id"] for t in detail["continuation"]}
        assert {"TASK-OLD-20261120", claim["task_id"]} <= chain_ids
        new_task = next(t for t in detail["continuation"] if t["task_id"] == claim["task_id"])
        assert new_task["parent_task_id"] == "TASK-OLD-20261120"
        carried = {i["item_id"]: i for i in new_task["items"]}
        assert "WI-EXCAV-02" in carried and "另审" in carried["WI-EXCAV-02"]["carry_status"]
        assert "WI-SETUP-01" in carried and carried["WI-SETUP-01"]["receipt_id"]

        # 8) 核对根系保护留下的现场回执：所有回执实际进入段都不包含新增禁区
        root4 = rw_client.get("/api/root_protect/4").json()
        assert len(root4["现场回执"]) >= 2  # 北侧历史回执 + 南侧4米布设回执
        wf = rw_client.get(f"/api/root-workflow/cases/{CASE}").json()
        for r in wf["receipts"]:
            assert "S-B" not in [e["seg_id"] for e in r["entered_segments"]]
        south_receipt = next(r for r in wf["receipts"] if r["receipt_id"] == receipt["receipt_id"])
        assert south_receipt["root_record_id"] == 4

        # 9) 历史已验收方案快照在全部操作后保持不变、仍可查
        snap_after = rw_client.get("/api/root-workflow/plans/5/start-detail").json()["frozen_start_snapshot"]
        assert snap_after["plan_code"] == "CONS-0005"
        assert snap_after["relied_patrol_ids"] == ["PAT-20260912-N"]
        assert snap_after["start_scope"][0]["enterable_segments"] == ["N-1", "N-2"]
        assert rw_client.get("/api/conserve_plan/5").json()["status"] == "已验收"

        # 10) 幂等：重复更正/领取/布设不产生冲突状态或重复回执
        again_corr = post_action(rw_client, "root_protect", 4, "更正禁入范围",
                                 {"原长度": 6, "更正长度": 4}).json()
        assert again_corr["ok"] is True and again_corr["entry"]["workflow_result"].get("idempotent") is True
        again_claim = post_action(rw_client, "conserve_plan", 4, "领取任务", {"班组": "养护班"}).json()
        assert again_claim["ok"] is True and again_claim["entry"]["开工详情"]["latest_claim"]["claim_id"] == claim["claim_id"]
        receipts_n = len(rw_client.get(f"/api/root-workflow/cases/{CASE}").json()["receipts"])
        again_setup = post_action(rw_client, "conserve_plan", 4, "登记防护布设", {"班组": "养护班"}).json()
        assert again_setup["ok"] is True
        assert len(rw_client.get(f"/api/root-workflow/cases/{CASE}").json()["receipts"]) == receipts_n

    def test_claim_requires_credential_case(self, rw_client):
        # 未关联防护案、且非同古树的普通养护方案（CONS-0002 / TREE-0003）不能走领取
        resp = post_action(rw_client, "conserve_plan", 2, "领取任务", {"班组": "养护班"})
        assert resp.json()["ok"] is False
        assert "凭据案" in resp.json()["message"]

    def test_existing_tree_records_resolve_to_same_case(self, rw_client):
        # 既有 TREE-0002 根系记录 ROOT-0001 也能执行分区核对并读到同一防护案
        resp = post_action(rw_client, "root_protect", 1, "核对分区标准", {})
        body = resp.json()
        assert body["ok"] is True, body
        assert body["entry"]["分区防护案"]["case_key"] == CASE
        # 既有 TREE-0002 养护方案 CONS-0001 也能打开开工详情（联动同一防护案与答案）
        plan1 = rw_client.get("/api/conserve_plan/1").json()
        assert plan1["开工详情"]["linked"] is True
        assert plan1["开工详情"]["answers"]["原6米是否已生效"]["answer"] is True

    def test_correction_from_existing_root_record_fans_mirrors_and_claim(self, rw_client):
        # 从既有 ROOT-0001 发起 6->4 更正：留痕同时镜像到 ROOT-0001 与情景 ROOT-0004
        resp = post_action(rw_client, "root_protect", 1, "更正禁入范围",
                           {"原长度": 6, "更正长度": 4})
        assert resp.json()["ok"] is True, resp.json()
        r1 = rw_client.get("/api/root_protect/1").json()
        r4 = rw_client.get("/api/root_protect/4").json()
        assert len(r1["范围更正记录"]) == 1
        assert r1["范围更正记录"][0]["更正后长度"] == "4米"
        assert len(r4["范围更正记录"]) == 1
        # 既有 CONS-0001 领取同样核验到本案当前有效凭据，只下发可执行区段
        claim = post_action(rw_client, "conserve_plan", 1, "领取任务", {"班组": "养护班"}).json()
        assert claim["ok"] is True, claim
        granted = {g["seg_id"] for g in claim["entry"]["开工详情"]["latest_claim"]["granted_segments"]}
        assert granted == {"N-1", "N-2", "S-A"}
        blocked = {b["seg_id"] for b in claim["entry"]["开工详情"]["latest_claim"]["blocked_segments"]}
        assert blocked == {"S-B"}

    def test_unknown_plan_detail_404(self, rw_client):
        assert rw_client.get("/api/root-workflow/plans/9999/start-detail").status_code == 404
        assert rw_client.get(f"/api/root-workflow/cases/NOPE").status_code == 404

    def test_standard_generic_lifecycle_still_works_with_values_contract(self, rw_client):
        # 回归：扩展 ActionPayload.values 后，原有中文状态动作链路不受影响
        r1 = post_action(rw_client, "conserve_plan", 1, "提交审批").json()
        assert r1["ok"] is True and r1["entry"]["status"] == "待审批"
        r2 = post_action(rw_client, "conserve_plan", 1, "开始实施").json()
        assert r2["entry"]["status"] == "实施中"
        r3 = post_action(rw_client, "conserve_plan", 1, "验收完成").json()
        assert r3["entry"]["status"] == "已验收"

    def test_new_patrol_expansion_blocks_segment(self, rw_client):
        # 先完成南侧6->4更正（发出 CRED-S-4），再登记一条把北侧 N-2 也扩张为禁入的新巡查；
        # 随后领取时 N-2 必须被拒，N-1 与南侧 S-A 仍可下发。
        corr = rw_client.post(f"/api/root-workflow/cases/{CASE}/correct-scope",
                              json={"原长度": 6, "更正长度": 4}).json()
        assert corr["ok"] is True, corr
        resp = rw_client.post(
            f"/api/root-workflow/cases/{CASE}/patrols",
            json={"巡查编号": "PAT-TEST-NEW", "记录人": "杨巡护",
                  "巡查发现": "北侧2.5-5米段新情况",
                  "扩张禁入": [{"分区": "北侧保护带", "区段": "N-2", "原因": "测试扩张"}]},
        ).json()
        assert resp["ok"] is True, resp
        detail = rw_client.get("/api/root-workflow/plans/4/start-detail").json()
        blocked = {b["seg_id"] for b in detail["answers"]["班组当下能进入哪个区段"]["blocked"]}
        assert "N-2" in blocked and "S-B" in blocked
        claim = rw_client.post("/api/root-workflow/plans/4/claim", json={"班组": "养护班"}).json()
        assert claim["ok"] is True
        granted = {g["seg_id"] for g in claim["granted_segments"]}
        assert "N-2" not in granted
        assert {"N-1", "S-A"} <= granted
