<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'conserve_plan'"
              class="link detail-link"
              type="button"
              :data-testid="`start-detail-${row.id}`"
              @click="openStartDetail(row)"
            >
              开工详情
            </button>
            <button
              v-if="meta.key === 'root_protect'"
              class="link detail-link"
              type="button"
              data-testid="open-root-workflow"
              @click="goRootWorkflow"
            >
              分区防护作业台
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="detailVisible" class="modal-backdrop" data-testid="start-detail-modal" @click.self="detailVisible = false">
      <div class="modal detail-modal">
        <h3>养护开工详情 · {{ detailPlan?.['方案编号'] ?? detailPlan?.id }}</h3>
        <div v-if="detailLoading" class="detail-loading">正在打开开工详情…</div>
        <template v-else-if="detailData">
          <div v-if="!detailData.linked" class="detail-note">
            该方案未关联根系防护区施工凭据案，暂无分区开工详情。
          </div>
          <template v-else>
            <section class="detail-answers">
              <article class="answer-card">
                <h4>原 6 米是否已生效</h4>
                <p :class="detailData.answers?.['原6米是否已生效']?.answer ? 'ok-text' : 'warn-text'">
                  {{ detailData.answers?.['原6米是否已生效']?.answer ? '是，原6米曾核定生效' : '否' }}
                </p>
                <p class="answer-statement">{{ detailData.answers?.['原6米是否已生效']?.statement }}</p>
              </article>
              <article class="answer-card">
                <h4>班组当下能进入的区段</h4>
                <ul class="segment-list enter">
                  <li v-for="seg in detailData.answers?.['班组当下能进入哪个区段']?.enterable ?? []" :key="`in-${seg.seg_id}`">
                    ✅ {{ seg.zone_name }} · {{ seg.label }}（{{ seg.standard_id }}）
                  </li>
                </ul>
                <ul class="segment-list blocked">
                  <li v-for="seg in detailData.answers?.['班组当下能进入哪个区段']?.blocked ?? []" :key="`out-${seg.seg_id}`">
                    ⛔ {{ seg.zone_name }} · {{ seg.label }} —— {{ seg.basis }}
                  </li>
                </ul>
              </article>
            </section>

            <section class="detail-block">
              <h4>范围版本沿革（含历史快照）</h4>
              <table class="mini-table">
                <thead><tr><th>版本</th><th>分区</th><th>长度</th><th>状态</th><th>依据</th></tr></thead>
                <tbody>
                  <tr v-for="v in detailData.scope_history ?? []" :key="v.version_id">
                    <td>{{ v.version_id }}</td><td>{{ v.zone_key }}</td><td>{{ v.total_length_m }}米</td>
                    <td>{{ v.status }}</td><td>{{ v.source_ref }}</td>
                  </tr>
                </tbody>
              </table>
            </section>

            <section class="detail-block">
              <h4>接续任务与现场回执</h4>
              <p v-for="t in detailData.continuation ?? []" :key="t.task_id" class="chain-line">
                🔗 {{ t.task_id }}（{{ t.kind }}）· {{ t.crew }} · {{ t.status }}
                <span v-if="t.parent_task_id"> · 接续自 {{ t.parent_task_id }}</span>
              </p>
              <p v-for="r in detailData.receipts_on_root_record ?? []" :key="r.receipt_id" class="chain-line receipt-line">
                📋 {{ r.receipt_id }}：{{ r.work_item }} → 实际进入
                {{ (r.entered_segments ?? []).map((s: any) => s.label).join('、') }}（回执已回写根系保护记录）
              </p>
              <div v-if="detailData.frozen_start_snapshot" class="snapshot-box">
                <strong>已验收历史快照（不可变）：</strong>
                {{ detailData.frozen_start_snapshot.plan_code }} 开工于 {{ detailData.frozen_start_snapshot.opened_at }}，
                所凭巡查 {{ detailData.frozen_start_snapshot.relied_patrol_ids?.join('、') }}，
                开工范围 {{ detailData.frozen_start_snapshot.start_scope?.map((s: any) => s.scope_label).join('、') }}。
              </div>
            </section>

            <details class="detail-raw">
              <summary>查看完整开工详情 JSON</summary>
              <pre>{{ JSON.stringify(detailData, null, 2) }}</pre>
            </details>
          </template>
        </template>
        <p v-if="detailError" class="error-text">{{ detailError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="detailVisible = false">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { fetchJson } from '@/api/client'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const router = useRouter()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 养护方案“开工详情”抽屉：核验范围沿革、当下可进入区段、凭据、接续与现场回执。
const detailVisible = ref(false)
const detailLoading = ref(false)
const detailError = ref('')
const detailPlan = ref<EntryRow | null>(null)
const detailData = ref<any>(null)

function goRootWorkflow() {
  void router.push('/root-workflow')
}

async function openStartDetail(row: EntryRow) {
  detailPlan.value = row
  detailData.value = null
  detailError.value = ''
  detailVisible.value = true
  detailLoading.value = true
  try {
    detailData.value = await fetchJson<any>(`/api/root-workflow/plans/${Number(row.id)}/start-detail`)
  } catch (error) {
    detailError.value = error instanceof Error ? error.message : '开工详情读取失败'
  } finally {
    detailLoading.value = false
  }
}
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.detail-link { margin-left: 8px; font-weight: 600; }
.detail-modal { width: min(860px, 100%); }
.detail-loading, .detail-note { color: var(--muted); font-size: 13px; padding: 8px 0; }
.detail-answers { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin: 12px 0; }
.answer-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #f8fafc; }
.answer-card h4, .detail-block h4 { margin: 0 0 6px; font-size: 14px; }
.answer-statement { font-size: 12px; color: var(--muted); line-height: 1.7; margin: 6px 0 0; }
.ok-text { color: #15803d; font-weight: 700; margin: 0; }
.warn-text { color: #b42318; font-weight: 700; margin: 0; }
.segment-list { list-style: none; margin: 0; padding: 0; font-size: 12px; line-height: 1.9; }
.segment-list.blocked li { color: #b42318; }
.detail-block { margin: 14px 0; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-table th, .mini-table td { border: 1px solid var(--border); padding: 5px 8px; text-align: left; }
.chain-line { font-size: 12px; line-height: 1.8; margin: 2px 0; }
.receipt-line { color: #166534; }
.snapshot-box { margin-top: 8px; padding: 8px 10px; background: #fffbeb; border: 1px solid #fde68a; border-radius: 6px; font-size: 12px; line-height: 1.7; }
.detail-raw summary { cursor: pointer; font-size: 12px; color: var(--brand); }
.detail-raw pre { max-height: 320px; overflow: auto; background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; font-size: 11px; }
@media (max-width: 900px) { .detail-answers { grid-template-columns: 1fr; } }
</style>
