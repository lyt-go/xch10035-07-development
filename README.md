# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 根系防护分区施工凭据作业流

`root_protect` 不再只登记根系裸露与保护措施，而是与 `conserve_plan` 联动，实现
“按保护带分区核对施工标准 → 巡查扩张禁入 → 范围更正（6 米→4 米）→ 施工凭据核验 →
养护班领取任务（只下发可执行区段）→ 布设/开挖区段闸口 → 现场回执回写根系保护记录 →
已验收方案开工快照永久可查”的完整链路。领域规则集中在
`backend/app/services/root_workflow.py`，状态保存在业务库 `rw_state` 表（整份 JSON 文档 +
写事务），并把回执/更正/领取镜像到 `root_protect`（ROOT-0004）与 `conserve_plan`
（CONS-0004/CONS-0005）记录中。

核心不变量：

1. **分区标准绑定**：北侧保护带 `STD-N-2026`（木桩围栏+腐殖土覆盖，禁止开挖）与南侧作业带
   `STD-S-2026`（清堆放物+透气砖+人工浅开挖≤30cm）各自核对，北侧措施不得代用南侧。
2. **巡查即扩张禁入**：巡查记录 `PAT-20261203-EXPAND` 把南侧 4–6 米段 `S-B` 列为新增禁入段；
   任何布设/开挖/领取都不得授予 `S-B` 进入权，该段标记“需另审”。
3. **唯一当前范围**：更正南侧 6 米（`SV-S-6-20261120`）为 4 米（`SV-S-4-20261207`）后，
   每分区只有一份 `当前有效` 范围；原 6 米版本保留为历史并可证明“曾生效”，同时换发新许可
   `CRED-S-4-20261207`；旧凭据 `CRED-S-6-20261120` 的真实签发事实保留。
4. **领取必核验凭据**：`CONS-0004` 由养护班领取时逐段核验“当前可进场 + 绑定当前版本的有效凭据
   + 分区标准”，只下发 `N-1/N-2/S-A`，`S-B` 不下发；新任务 `TASK-NEW-*` 以
   `parent_task_id=TASK-OLD-20261120` 接续同一班组未结束的防护布设/开挖手续。
5. **回执回写**：按原领工实际登记的南侧 4 米布设生成回执 `RCPT-*` 并写入 ROOT-0004 的
   `现场回执`（实际进入区段可核对）；CONS-0005（已验收）的开工范围与所凭巡查
   `PAT-20260912-N` 冻结在 `frozen_start_snapshot`，后续更正不影响历史可查。

专用接口（前缀 `/api/root-workflow`，业务失败仍返回 HTTP 200 + `{ok:false,message}`）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /cases`、`GET /cases/{case_key}` | 防护案列表 / 完整状态（分区裁决、标准、巡查、版本、凭据、任务、回执） |
| `POST /cases/{key}/check` | 按分区核对施工标准，返回每块保护带能否施工的依据 |
| `POST /cases/{key}/validate-work` | 校验工序/标准是否匹配本带（拦截跨区代用与禁工序） |
| `POST /cases/{key}/patrols` | 登记巡查记录，可携带禁入扩张补丁 |
| `POST /cases/{key}/correct-scope` | 更正范围（`{原长度:6,更正长度:4}`），发布唯一当前版本与新凭据（幂等） |
| `GET /credentials`、`GET /credentials/{id}` | 核对真正发出的施工凭据 |
| `GET /plans/{plan_id}/start-detail` | 养护开工详情：原 6 米是否生效、当下可进入区段、凭据、接续链、回执、历史快照 |
| `POST /plans/{plan_id}/claim` | 养护班领取任务（`{班组:"养护班"}`，幂等接续） |
| `POST /plans/{plan_id}/setup` | 按原领工登记防护布设（默认只登记原工序中仍可进场段，越界拒绝并回写回执） |
| `POST /plans/{plan_id}/excavate` | 尝试开挖，逐段核对凭据/手续与需另审段 |

同一批动作也挂在通用资源接口上（`ActionPayload` 新增 `values` 业务参数），例如：

```bash
curl -X POST http://127.0.0.1:8000/api/root_protect/4/actions \
  -H 'Content-Type: application/json' \
  -d '{"action":"更正禁入范围","values":{"原长度":6,"更正长度":4,"操作人":"林技术员"}}'

curl -X POST http://127.0.0.1:8000/api/conserve_plan/4/actions \
  -H 'Content-Type: application/json' \
  -d '{"action":"领取任务","values":{"班组":"养护班"}}'

curl http://127.0.0.1:8000/api/conserve_plan/4            # 含 开工详情
curl http://127.0.0.1:8000/api/root_protect/4            # 含 现场回执/范围更正记录/分区防护案
```

前端新增“根系防护作业台”导航（`/root-workflow`，`frontend/src/views/RootWorkflowView.vue`），
提供一键执行完整情景与各步操作；养护方案列表每行的“开工详情”按钮可打开开工详情抽屉。

验证：

```bash
cd backend && .venv/bin/python -m pytest tests/ -q          # 52 个测试（含 tests/test_root_workflow.py 情景）
# 把完整叙事执行到后端默认库 runtime/workbench.sqlite3 并做不变量断言：
.venv/bin/python /workspace/scripts/run_root_scenario.py
cd frontend && npm run build                                # vue-tsc 类型检查 + 构建
```
