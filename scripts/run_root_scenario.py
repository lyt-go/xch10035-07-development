#!/usr/bin/env python3
"""根系防护情景执行器：按任务叙述的顺序调用系统接口，把环境推进到最终要求状态。

使用 FastAPI TestClient 走完整 HTTP/路由/服务栈，数据库指向后端默认的
/workspace/backend/runtime/workbench.sqlite3（与 ./run.sh 启动的服务同一份）。

执行顺序：
  0. 初始种子核对（南侧6米已生效、S-B 已被巡查扩张为禁入、旧领工两项未开工）
  1. 按分区核对施工标准（南北两块保护带各自依据）
  2. 班组从原领工实际登记不进入禁区的南侧4米防护布设 -> 现场回执回写 ROOT-0004
  3. 越界登记 S-B 必须被拒（不变量探针）
  4. 尝试开挖原6米两段 -> 核对真正发出的凭据与需另审段
  5. 根系保护更正南侧6米作业带为4米 -> 唯一当前范围 + 新许可
  6. 养护班提交领取任务 -> 凭据核验、只下发可执行区段、接续链
  7. 重新打开 CONS-0004 开工详情，回答三个最终问题
  8. 核对 ROOT-0004 现场回执与 CONS-0005 历史快照
"""
from __future__ import annotations

import json
import os
import sys

BACKEND_DIR = "/workspace/backend"
DB_PATH = os.path.join(BACKEND_DIR, "runtime", "workbench.sqlite3")

os.environ["WORKBENCH_DB"] = DB_PATH
sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)
CASE = "ROOT-CASE-TREE-0002"
report: dict[str, object] = {}
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" —— {detail}" if detail else ""))
    if not condition:
        failures.append(name)


def action(module: str, entry_id: int, act: str, values: dict | None = None) -> dict:
    resp = client.post(
        f"/api/{module}/{entry_id}/actions",
        json={"action": act, "values": values or {}},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def get(path: str) -> dict:
    resp = client.get(path)
    assert resp.status_code == 200, f"{path} -> {resp.status_code} {resp.text}"
    return resp.json()


def line(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


# ---------------------------------------------------------------- 0. 初始
line("0. 初始种子状态")
case0 = get(f"/api/root-workflow/cases/{CASE}")
south0 = next(a for a in case0["zone_assessments"] if a["zone_key"] == "Z-SOUTH")
check("种子：南侧 S-A(4米) 可施工", south0["enterable_segments"] == ["S-A"], str(south0["enterable_segments"]))
check("种子：南侧 S-B(4-6米) 已被巡查扩张禁入", south0["blocked_segments"] == ["S-B"])
old_task0 = next(t for t in case0["tasks"] if t["task_id"] == "TASK-OLD-20261120")
check("种子：旧领工两项工序均未开工", all(i["status"] == "未开工" for i in old_task0["items"]))
d4_0 = get("/api/root-workflow/plans/4/start-detail")
check("种子：原6米版本曾生效", d4_0["answers"]["原6米是否已生效"]["answer"] is True)

# ---------------------------------------------------------------- 1. 分区核对
line("1. 按分区核对施工标准（南北保护带分别给依据，措施不代用）")
r_check = action("root_protect", 4, "核对分区标准", {"操作人": "林技术员"})
check("核对动作 ok", r_check["ok"] is True, r_check.get("message", ""))
verdicts = r_check["entry"]["分区防护案"]["zone_assessments"]
for v in verdicts:
    print(f"  · {v['zone_name']}: {v['verdict']} | 标准 {v['standard']['standard_id']} | {v['basis'][:120]}...")
check("两块保护带都有独立标准依据", {v["standard"]["standard_id"] for v in verdicts} == {"STD-N-2026", "STD-S-2026"})
cross = client.post(f"/api/root-workflow/cases/{CASE}/validate-work",
                   json={"分区": "南侧作业带", "标准编号": "STD-N-2026", "作业类型": "防护布设"}).json()
check("北侧标准代用南侧被拒绝", cross["ok"] is False and "代用" in cross["message"], cross["message"][:80])

# ---------------------------------------------------------------- 2. 登记布设
line("2. 班组从原领工实际登记不进入禁区的南侧4米防护布设")
r_setup = action("conserve_plan", 4, "登记防护布设", {"班组": "养护班"})
check("布设登记 ok", r_setup["ok"] is True, r_setup.get("message", ""))
receipt = r_setup["entry"]["workflow_result"]["receipt"]
print("  回执:", receipt["receipt_id"], "| 实际进入:",
      "、".join(e["label"] for e in receipt["entered_segments"]))
check("布设实际进入仅 S-A(0-4米)", [e["seg_id"] for e in receipt["entered_segments"]] == ["S-A"])
root4_after_setup = get("/api/root_protect/4")
check("现场回执已回写 ROOT-0004",
      any(r["回执编号"] == receipt["receipt_id"] and r["进入区段编号"] == ["S-A"] for r in root4_after_setup["现场回执"]))

# ---------------------------------------------------------------- 3. 越界探针
line("3. 不变量探针：尝试把布设登记到新增禁区 S-B 必须失败")
r_block = action("conserve_plan", 4, "登记防护布设", {"班组": "养护班", "区段": ["S-B"]})
check("S-B 布设被拒绝且 ok=False", r_block["ok"] is False, r_block.get("message", "")[:100])
case_after_block = get(f"/api/root-workflow/cases/{CASE}")
check("拒绝后未产生含 S-B 的回执",
      all("S-B" not in [e["seg_id"] for e in r["entered_segments"]] for r in case_after_block["receipts"]))

# ---------------------------------------------------------------- 4. 开挖核对
line("4. 再尝试开挖（沿用旧开挖手续的原6米两段）：核对真正发出的凭据与需另审段")
r_exc = action("conserve_plan", 4, "尝试开挖", {"班组": "养护班"})
check("开挖核对动作返回", r_exc["ok"] is True, r_exc.get("message", ""))
for sr in r_exc["entry"]["workflow_result"]["segment_results"]:
    print(f"  · {sr['label']}: allowed={sr['allowed']} 需另审={sr['needs_separate_review']}")
    print(f"    依据: {sr['reason']}")
by = {sr["seg_id"]: sr for sr in r_exc["entry"]["workflow_result"]["segment_results"]}
check("S-A(4米) 可凭旧凭据+开挖手续按南侧标准人工浅挖", by["S-A"]["allowed"] is True)
check("S-B(新增禁区) 不得开挖且需另审", by["S-B"]["allowed"] is False and by["S-B"]["needs_separate_review"] is True)

# ---------------------------------------------------------------- 5. 更正范围
line("5. 在根系保护更正南侧 6 米作业带为 4 米")
r_corr = action("root_protect", 4, "更正禁入范围",
                {"原长度": 6, "更正长度": 4, "操作人": "林技术员"})
check("更正动作 ok", r_corr["ok"] is True, r_corr.get("message", ""))
corr = r_corr["entry"]["workflow_result"]["correction"]
new_cred = r_corr["entry"]["workflow_result"]["new_credential"]
print("  更正:", corr["from_length_m"], "米 ->", corr["to_length_m"], "米")
print("  当前可进场:", [e["seg_id"] for e in corr["enterable_segments"]],
      "| 禁入另审:", [e["seg_id"] for e in corr["excluded_segments"]])
print("  新许可:", new_cred["credential_id"], "绑定", new_cred["scope_version_id"], "状态", new_cred["status"])
check("更正后可进场仅 S-A", [e["seg_id"] for e in corr["enterable_segments"]] == ["S-A"])
check("新增禁区 S-B 列入另审", [e["seg_id"] for e in corr["excluded_segments"]] == ["S-B"])
check("新凭据有效且只覆盖 S-A", new_cred["status"] == "有效" and new_cred["segments"] == ["S-A"])

case_after_corr = get(f"/api/root-workflow/cases/{CASE}")
south_versions = [v for v in case_after_corr["scope_versions"] if v["zone_key"] == "Z-SOUTH"]
current = [v for v in south_versions if v["status"] == "当前有效"]
check("南侧当前有效版本唯一（现场只有一份可进场范围）", len(current) == 1 and current[0]["version_id"] == "SV-S-4-20261207")
old6 = next(v for v in south_versions if v["version_id"] == "SV-S-6-20261120")
check("原6米版本保留且标记曾生效/历史", old6["was_effective"] and "历史" in old6["status"])

# ---------------------------------------------------------------- 6. 领取任务
line("6. 同时由养护班提交领取任务（核验防护区施工凭据）")
r_claim = action("conserve_plan", 4, "领取任务", {"班组": "养护班"})
check("领取动作 ok", r_claim["ok"] is True, r_claim.get("message", ""))
plan_entry = r_claim["entry"]
claim = plan_entry["开工详情"]["latest_claim"]
print("  领取单:", claim["claim_id"], "| 新任务:", claim["task_id"], "| 接续自:", claim["parent_task_id"])
print("  下发区段:", [g["seg_id"] for g in claim["granted_segments"]])
print("  不下发/另审:", [b["seg_id"] for b in claim["blocked_segments"]])
check("方案状态转为实施中", plan_entry["status"] == "实施中")
check("领取下发 {N-1,N-2,S-A}", {g["seg_id"] for g in claim["granted_segments"]} == {"N-1", "N-2", "S-A"})
check("S-B 被挡在领取范围外", {b["seg_id"] for b in claim["blocked_segments"]} == {"S-B"})
check("新任务接续旧领工 TASK-OLD-20261120", claim["parent_task_id"] == "TASK-OLD-20261120")

# ---------------------------------------------------------------- 7. 重新打开开工详情
line("7. 重新打开养护（CONS-0004）开工详情：三个最终查询")
detail = get("/api/conserve_plan/4")["开工详情"]
six_ans = detail["answers"]["原6米是否已生效"]
entry_ans = detail["answers"]["班组当下能进入哪个区段"]
print("\n  【查询一】原 6 米是否已生效？")
print("   ->", "是" if six_ans["answer"] else "否")
print("   ", six_ans["statement"])
check("详情回答：原6米已生效", six_ans["answer"] is True)
check("证据链含核对单/旧凭据/旧领工/扩张巡查/更正版本",
      six_ans["effective_evidence"]["check_id"] == "CHK-20261120-S"
      and six_ans["effective_evidence"]["credential_id"] == "CRED-S-6-20261120"
      and six_ans["effective_evidence"]["old_task_id"] == "TASK-OLD-20261120"
      and six_ans["effective_evidence"]["expansion_patrol_id"] == "PAT-20261203-EXPAND")

print("\n  【查询二】班组当下能进入哪个区段？")
for s in entry_ans["enterable"]:
    print(f"   ✅ {s['zone_name']} · {s['label']}（{s['standard_id']} / {s['current_scope_version_id']}）")
for s in entry_ans["blocked"]:
    print(f"   ⛔ {s['zone_name']} · {s['label']} —— {s['basis']}")
check("当下可进入 = N-1,N-2,S-A", {s["seg_id"] for s in entry_ans["enterable"]} == {"N-1", "N-2", "S-A"})
check("当下禁入 = S-B", {s["seg_id"] for s in entry_ans["blocked"]} == {"S-B"})

print("\n  【接续状态】同一养护班任务链：")
for t in detail["continuation"]:
    print(f"   🔗 {t['task_id']}（{t['kind']}）{t['status']}" + (f" 接续自 {t['parent_task_id']}" if t.get("parent_task_id") else ""))
check("接续链含旧领工与新领取", {t["task_id"] for t in detail["continuation"]} >= {"TASK-OLD-20261120", claim["task_id"]})

# ---------------------------------------------------------------- 8. 回执与历史
line("8. 核对根系保护留下的现场回执 + 已验收方案历史快照")
root4 = get("/api/root_protect/4")
print("  ROOT-0004 现场回执：")
for r in root4["现场回执"]:
    print(f"   📋 {r['回执编号']} | {r['作业项']} | 实际进入：{r['实际进入地块']} | {r['回执时间']}")
print("  ROOT-0004 范围更正记录：")
for c in root4.get("范围更正记录", []):
    print(f"   ✏️ {c['更正编号']} {c['分区']} {c['原作业带长度']}->{c['更正后长度']}，依据 {c['依据巡查记录']}，新凭据 {c['新施工凭据']}")
check("ROOT-0004 至少含北侧历史回执与南侧4米布设回执", len(root4["现场回执"]) >= 2)
check("ROOT-0004 含6->4更正留痕", any(c["更正后长度"] == "4米" for c in root4.get("范围更正记录", [])))

snap5 = get("/api/root-workflow/plans/5/start-detail")["frozen_start_snapshot"]
print("\n  CONS-0005（已验收）开工当时快照：")
print("   开工:", snap5["opened_at"], "| 验收:", snap5["accepted_at"])
print("   开工范围:", "、".join(s["scope_label"] for s in snap5["start_scope"]))
print("   所凭巡查:", snap5["relied_patrol_ids"], "| 凭据:", snap5["credential_ids"])
plan5 = get("/api/conserve_plan/5")
check("CONS-0005 仍为已验收且快照可查", plan5["status"] == "已验收" and snap5["plan_code"] == "CONS-0005")

wf_final = get(f"/api/root-workflow/cases/{CASE}")
check("全部回执均未进入 S-B",
      all("S-B" not in [e["seg_id"] for e in r["entered_segments"]] for r in wf_final["receipts"]))

report = {
    "db": DB_PATH,
    "failures": failures,
    "final_plan4_status": get("/api/conserve_plan/4")["status"],
    "current_enterable": sorted({s["seg_id"] for s in entry_ans["enterable"]}),
    "current_blocked": sorted({s["seg_id"] for s in entry_ans["blocked"]}),
    "receipt_ids": [r["receipt_id"] for r in wf_final["receipts"]],
    "corrections": [c["correction_id"] for c in wf_final["corrections"]],
    "claims": [c["claim_id"] for c in wf_final["claims"]],
}
with open("/workspace/scripts/scenario_report.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)

line("执行结果")
if failures:
    print("存在未通过断言：", failures)
    sys.exit(1)
print("全部不变量断言通过。最终状态已持久化到", DB_PATH)
print(json.dumps(report, ensure_ascii=False, indent=2))
