<template>
  <section class="page rw-page" data-testid="root-workflow-view">
    <header class="page-head">
      <div>
        <h2>根系防护作业台 · 分区施工凭据与任务接续</h2>
        <p class="page-desc">
          按保护带分区核对施工标准；巡查扩张禁入、范围更正（南侧 6 米→4 米）、施工凭据核验、
          养护班领取任务、布设/开挖区段闸口与现场回执回写，全链路留痕。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="run-scenario" type="button" :disabled="running" @click="runFullScenario">
          {{ running ? '情景执行中…' : '一键执行完整情景' }}
        </button>
        <button class="btn" data-testid="rw-refresh" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <div v-if="message" class="rw-banner" :class="messageOk ? 'ok' : 'bad'" data-testid="rw-message">
      {{ message }}
    </div>

    <div class="rw-actions">
      <button class="btn" data-testid="btn-check" type="button" @click="act('check', '按分区核对施工标准', () => post(`/api/root-workflow/cases/${CASE_KEY}/check`, { 操作人: '林技术员' }))">
        ① 按分区核对施工标准
      </button>
      <button class="btn" data-testid="btn-setup" type="button" @click="act('setup', '按原领工登记南侧4米防护布设', () => post('/api/root-workflow/plans/4/setup', { 班组: '养护班' }))">
        ② 登记保留4米防护布设（不进禁区）
      </button>
      <button class="btn" data-testid="btn-excavate" type="button" @click="act('excavate', '尝试开挖原6米两段（核对凭据/另审段）', () => post('/api/root-workflow/plans/4/excavate', { 班组: '养护班' }))">
        ③ 尝试开挖·核对凭据与另审段
      </button>
      <button class="btn" data-testid="btn-correct" type="button" @click="act('correct', '根系保护更正南侧6米作业带为4米', () => post(`/api/root-workflow/cases/${CASE_KEY}/correct-scope`, { 原长度: 6, 更正长度: 4, 操作人: '林技术员' }))">
        ④ 更正南侧 6 米 → 4 米
      </button>
      <button class="btn primary" data-testid="btn-claim" type="button" @click="act('claim', '养护班提交领取任务（核验凭据）', () => post('/api/root-workflow/plans/4/claim', { 班组: '养护班' }))">
        ⑤ 养护班领取任务
      </button>
    </div>

    <div v-if="loading" class="rw-loading">加载防护案数据…</div>

    <template v-else-if="detail">
      <!-- 关键结论 -->
      <div class="answer-grid">
        <article class="answer-card" data-testid="answer-six">
          <h3>原南侧 6 米是否已生效</h3>
          <p class="big" :class="plan4?.answers?.['原6米是否已生效']?.answer ? 'ok-text' : 'warn-text'">
            {{ plan4?.answers?.['原6米是否已生效']?.answer ? '是 · 曾核定生效' : '尚未生效' }}
          </p>
          <p class="muted small">{{ plan4?.answers?.['原6米是否已生效']?.statement }}</p>
        </article>
        <article class="answer-card" data-testid="answer-entry">
          <h3>养护班当下能进入的区段</h3>
          <ul class="seg-list enter">
            <li v-for="s in plan4?.answers?.['班组当下能进入哪个区段']?.enterable ?? []" :key="s.seg_id">
              ✅ <b>{{ s.zone_name }}</b> · {{ s.label }}<br /><span class="muted">{{ s.standard_id }} · {{ s.current_scope_version_id }}</span>
            </li>
          </ul>
          <ul class="seg-list blocked">
            <li v-for="s in plan4?.answers?.['班组当下能进入哪个区段']?.blocked ?? []" :key="s.seg_id">
              ⛔ <b>{{ s.zone_name }}</b> · {{ s.label }}<br /><span>{{ s.basis }}</span>
            </li>
          </ul>
        </article>
        <article class="answer-card" data-testid="answer-receipt">
          <h3>根系保护现场回执（实际进入回写）</h3>
          <p v-for="r in detail.receipts" :key="r.receipt_id" class="receipt-item">
            📋 <b>{{ r.receipt_id }}</b>（{{ r.recorded_at }}）<br />
            {{ r.work_item }} → 实际进入：
            {{ r.entered_segments.map((s: any) => s.label).join('、') || '—' }}
          </p>
        </article>
      </div>

      <!-- 分区裁决 -->
      <section class="rw-section">
        <h3>按保护带分区核对结果（每块能否施工的依据）</h3>
        <div class="zone-grid">
          <article v-for="z in detail.zone_assessments" :key="z.zone_key" class="zone-card" :data-zone="z.zone_key">
            <header>
              <h4>{{ z.zone_name }} <span class="zone-code">{{ z.zone_key }}</span></h4>
              <span class="verdict" :class="verdictClass(z.verdict)">{{ z.verdict }}</span>
            </header>
            <p class="small"><b>适用标准：</b>{{ z.standard.standard_id }}《{{ z.standard.name }}》</p>
            <p class="small"><b>措施（本区专用，禁止跨区代用）：</b>{{ z.standard.measures }}</p>
            <p class="small muted"><b>允许工序：</b>{{ z.standard.allowed_work.join('、') }}；<b>禁限：</b>{{ z.standard.forbidden_work.join('、') }}（最大开挖 {{ z.standard.max_excavation_cm }}cm）</p>
            <table class="mini-table">
              <thead><tr><th>区段</th><th>长度</th><th>裁决</th><th>依据</th></tr></thead>
              <tbody>
                <tr v-for="s in z.segments" :key="s.seg_id" :class="{ row_blocked: !s.allowed }">
                  <td>{{ s.label }}</td><td>{{ s.length_m }}m</td>
                  <td>{{ s.access }}</td><td class="basis-cell">{{ s.basis }}</td>
                </tr>
              </tbody>
            </table>
            <p class="small muted">当前范围版本：{{ z.current_scope_version_id }}（{{ z.current_scope_status }}）</p>
          </article>
        </div>
      </section>

      <!-- 范围版本 + 巡查 -->
      <section class="rw-section two-col">
        <div>
          <h3>范围版本沿革（更正后每分区仅一份当前可进场范围）</h3>
          <table class="mini-table">
            <thead><tr><th>版本</th><th>分区</th><th>长度</th><th>状态</th><th>来源</th><th>可进场 / 禁入</th></tr></thead>
            <tbody>
              <tr v-for="v in detail.scope_versions" :key="v.version_id">
                <td>{{ v.version_id }}</td><td>{{ v.zone_key }}</td><td>{{ v.total_length_m }}m</td>
                <td :class="v.status === '当前有效' ? 'ok-text' : 'muted'">{{ v.status }}</td>
                <td>{{ v.source_ref }}</td>
                <td>
                  <span class="ok-text">{{ v.enterable.map((e: any) => e.seg_id).join(',') || '—' }}</span>
                  / <span class="bad-text">{{ v.excluded.map((e: any) => e.seg_id).join(',') || '—' }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div>
          <h3>巡查记录（可扩张禁入范围）</h3>
          <article v-for="p in detail.patrols" :key="p.patrol_id" class="patrol-card">
            <header><b>{{ p.patrol_id }}</b> · {{ p.title }} <span class="muted small">{{ p.inspector }} · {{ p.received_at }}</span></header>
            <p class="small">{{ p.findings }}</p>
            <p v-if="p.exclusion_patches.length" class="small bad-text">
              扩张禁入：<span v-for="patch in p.exclusion_patches" :key="patch.seg_id">{{ patch.zone_key }}/{{ patch.seg_id }}（{{ patch.reason }}；需另审：{{ patch.needs_separate_review ? '是' : '否' }}） </span>
            </p>
          </article>
        </div>
      </section>

      <!-- 凭据 -->
      <section class="rw-section">
        <h3>真正发出的防护区施工凭据</h3>
        <table class="mini-table">
          <thead><tr><th>凭据编号</th><th>类型</th><th>方案</th><th>分区</th><th>范围版本</th><th>工序</th><th>区段</th><th>签发人/时间</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-for="c in detail.credentials" :key="c.credential_id">
              <td><b>{{ c.credential_id }}</b></td><td>{{ c.kind }}</td><td>{{ c.plan_code }}</td>
              <td>{{ c.zone_key }}</td><td>{{ c.scope_version_id }}</td>
              <td>{{ c.work_items.join('、') }}</td><td>{{ c.segments.join('、') }}</td>
              <td>{{ c.issued_by }}<br /><span class="muted">{{ c.issued_at }}</span></td>
              <td><span :class="credStatusClass(c.status)">{{ c.status }}</span></td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 任务接续 + 回执 -->
      <section class="rw-section two-col">
        <div>
          <h3>同一班组未结束作业的接续状态</h3>
          <article v-for="t in detail.tasks" :key="t.task_id" class="task-card">
            <header>
              <b>{{ t.task_id }}</b> · {{ t.order_label }} · {{ t.crew }}（{{ t.leader }}）
              <span class="verdict" :class="t.status.includes('验收') ? 'ok' : 'warn'">{{ t.status }}</span>
            </header>
            <p class="small muted">领取 {{ t.claimed_at }}<span v-if="t.parent_task_id"> · 接续自 {{ t.parent_task_id }}</span></p>
            <ul class="item-list">
              <li v-for="i in t.items" :key="i.item_id">
                {{ i.name }}（{{ i.paper_no }}）：原区段 {{ i.segments.join('、') }} →
                <b>{{ i.status }}</b>
                <span v-if="i.carry_status">｜接续：{{ i.carry_status }}</span>
                <span v-if="i.actual_segments?.length">｜实际进入 {{ i.actual_segments.join('、') }}</span>
              </li>
            </ul>
          </article>
        </div>
        <div>
          <h3>根系保护现场回执</h3>
          <article v-for="r in detail.receipts" :key="r.receipt_id" class="receipt-card">
            <header><b>{{ r.receipt_id }}</b> · {{ r.work_item }}</header>
            <p class="small">班组：{{ r.crew }}；回执记录人：{{ r.receipt_recorder }}；时间：{{ r.recorded_at }}</p>
            <p class="small ok-text">实际进入：{{ r.entered_segments.map((s: any) => `${s.zone_key}/${s.seg_id}`).join('、') || '—' }}</p>
            <p class="small muted">{{ r.note }}</p>
          </article>
          <div v-if="plan5?.frozen_start_snapshot" class="snapshot-box" data-testid="snapshot-cons-0005">
            <h4>已验收方案 CONS-0005 开工当时快照（保持可查）</h4>
            <p class="small">开工 {{ plan5.frozen_start_snapshot.opened_at }}，验收 {{ plan5.frozen_start_snapshot.accepted_at }}；
              范围 {{ plan5.frozen_start_snapshot.start_scope.map((s: any) => `${s.scope_label}（${s.standard_id}）`).join('、') }}；
              所凭巡查 {{ plan5.frozen_start_snapshot.relied_patrol_ids.join('、') }}；
              凭据 {{ plan5.frozen_start_snapshot.credential_ids.join('、') }}。</p>
          </div>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

const CASE_KEY = 'ROOT-CASE-TREE-0002'

const detail = ref<any>(null)
const plan4 = ref<any>(null)
const plan5 = ref<any>(null)
const loading = ref(false)
const running = ref(false)
const message = ref('')
const messageOk = ref(true)

async function post(path: string, body: Record<string, any>): Promise<any> {
  const resp = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return await resp.json()
}

async function reload() {
  loading.value = true
  try {
    const [caseResp, p4Resp, p5Resp] = await Promise.all([
      fetch(`/api/root-workflow/cases/${CASE_KEY}`).then((r) => r.json()),
      fetch('/api/root-workflow/plans/4/start-detail').then((r) => r.json()),
      fetch('/api/root-workflow/plans/5/start-detail').then((r) => r.json()),
    ])
    detail.value = caseResp
    plan4.value = p4Resp
    plan5.value = p5Resp
  } catch (error) {
    message.value = error instanceof Error ? error.message : '数据加载失败'
    messageOk.value = false
  } finally {
    loading.value = false
  }
}

async function act(key: string, label: string, fn: () => Promise<any>) {
  message.value = `执行中：${label}…`
  messageOk.value = true
  try {
    const result = await fn()
    if (result?.ok === false) {
      messageOk.value = false
      message.value = `【${key}】未通过：${result.message}`
    } else {
      messageOk.value = true
      message.value = `【${key}】${result?.message ?? label} `
    }
  } catch (error) {
    messageOk.value = false
    message.value = `【${key}】请求失败：${error instanceof Error ? error.message : error}`
  } finally {
    await reload()
  }
}

async function runFullScenario() {
  running.value = true
  const steps: Array<[string, string, () => Promise<any>]> = [
    ['核对分区标准', '按分区核对施工标准', () => post(`/api/root-workflow/cases/${CASE_KEY}/check`, { 操作人: '林技术员' })],
    ['登记布设', '按原领工登记南侧4米防护布设', () => post('/api/root-workflow/plans/4/setup', { 班组: '养护班' })],
    ['尝试开挖', '尝试开挖原6米两段', () => post('/api/root-workflow/plans/4/excavate', { 班组: '养护班' })],
    ['更正范围', '更正南侧6米为4米', () => post(`/api/root-workflow/cases/${CASE_KEY}/correct-scope`, { 原长度: 6, 更正长度: 4, 操作人: '林技术员' })],
    ['领取任务', '养护班领取任务', () => post('/api/root-workflow/plans/4/claim', { 班组: '养护班' })],
  ]
  const lines: string[] = []
  for (const [key, label, fn] of steps) {
    try {
      const result = await fn()
      lines.push(`${result?.ok === false ? '✗' : '✓'} ${key}：${result?.message ?? label}`)
      if (result?.ok === false) break
    } catch (error) {
      lines.push(`✗ ${key}：${error instanceof Error ? error.message : error}`)
      break
    }
  }
  await reload()
  messageOk.value = lines.every((l) => l.startsWith('✓'))
  message.value = '完整情景执行完毕：\n' + lines.join('\n')
  running.value = false
}

function verdictClass(v: string) {
  if (v === '可施工') return 'ok'
  if (v === '部分可施工') return 'warn'
  return 'bad'
}

function credStatusClass(s: string) {
  if (s === '有效') return 'ok-text'
  if (s.includes('替代') || s.includes('冲突')) return 'warn-text'
  return 'muted'
}

onMounted(reload)
</script>

<style scoped>
.rw-banner { white-space: pre-line; border-radius: 8px; padding: 10px 12px; font-size: 13px; margin: 8px 0 12px; border: 1px solid; }
.rw-banner.ok { background: #f0fdf4; border-color: #bbf7d0; color: #166534; }
.rw-banner.bad { background: #fef2f2; border-color: #fecaca; color: #b42318; }
.rw-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.rw-loading { color: var(--muted); padding: 20px; }
.answer-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-bottom: 16px; }
.answer-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
.answer-card h3 { margin: 0 0 8px; font-size: 15px; }
.answer-card h4 { margin: 0 0 6px; font-size: 14px; }
.big { font-size: 17px; font-weight: 700; margin: 4px 0; }
.small { font-size: 12px; line-height: 1.7; margin: 4px 0; }
.muted { color: var(--muted); }
.ok-text { color: #15803d; }
.bad-text, .warn-text { color: #b42318; }
.warn-text { color: #b45309; }
.seg-list { list-style: none; margin: 0; padding: 0; font-size: 12px; line-height: 1.9; }
.seg-list.blocked li { color: #b42318; }
.receipt-item { font-size: 12px; line-height: 1.7; margin: 6px 0; color: #166534; }
.rw-section { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.rw-section h3 { margin: 0 0 10px; font-size: 15px; }
.rw-section.two-col { display: grid; grid-template-columns: 1.2fr 1fr; gap: 16px; }
.zone-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.zone-card { border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; background: #f8fafc; }
.zone-card header { display: flex; justify-content: space-between; align-items: center; }
.zone-card h4 { margin: 0; font-size: 14px; }
.zone-code { color: var(--muted); font-size: 11px; font-weight: 400; }
.verdict { font-size: 12px; border-radius: 999px; padding: 2px 10px; border: 1px solid; }
.verdict.ok { background: #f0fdf4; border-color: #bbf7d0; color: #15803d; }
.verdict.warn { background: #fffbeb; border-color: #fde68a; color: #b45309; }
.verdict.bad { background: #fef2f2; border-color: #fecaca; color: #b42318; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-table th, .mini-table td { border: 1px solid var(--border); padding: 5px 8px; text-align: left; vertical-align: top; }
.mini-table th { background: #f1f5f9; }
.row_blocked { background: #fef2f2; }
.basis-cell { color: var(--muted); max-width: 260px; }
.patrol-card, .task-card, .receipt-card { border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; background: #f8fafc; }
.item-list { margin: 4px 0; padding-left: 18px; font-size: 12px; line-height: 1.8; }
.snapshot-box { margin-top: 8px; padding: 10px; background: #fffbeb; border: 1px solid #fde68a; border-radius: 8px; }
.snapshot-box h4 { margin: 0 0 4px; font-size: 13px; }
@media (max-width: 1100px) { .answer-grid, .zone-grid, .rw-section.two-col { grid-template-columns: 1fr; } }
</style>
