<template>
  <section class="flow-panel" data-testid="archive-flow-panel" :data-module="moduleKey">
    <header class="flow-head">
      <h3>复核撤回归档联 · 流程核对</h3>
      <p>
        新发起的复核只领取当前有效依据；更正解释后旧材料撤回归档、历史留存。
        重新进入人工复核时，用归档联核对办理资格（<b>可继续</b> / <b>要重核</b>）。
      </p>
    </header>

    <div class="flow-grid">
      <!-- 办理资格核验（review / review_link / 通用） -->
      <article class="flow-card" data-testid="flow-qualify-card">
        <h4>① 按复核单核对办理资格</h4>
        <label class="flow-field">
          <span>复核单 ID</span>
          <input v-model="qualifyId" data-testid="flow-qualify-input" placeholder="例如：4" />
        </label>
        <button class="btn primary" type="button" data-testid="flow-qualify-btn" @click="loadQualification">
          用归档联核对资格
        </button>
        <div v-if="qualifyResult" class="flow-result" data-testid="flow-qualify-result">
          <p class="flow-message" :class="{ bad: qualifyResult.qualification?.资格状态 === '要重核' }">
            资格状态：<strong data-testid="flow-qualify-state">{{ qualifyResult.qualification?.资格状态 }}</strong>
          </p>
          <p class="flow-note">{{ qualifyResult.qualification?.说明 }}</p>
          <dl v-if="qualifyResult.archive_link" class="flow-kv">
            <dt>归档联</dt><dd>{{ qualifyResult.archive_link.联号 }}</dd>
            <dt>旧依据</dt><dd>{{ qualifyResult.archive_link.旧依据编号 }} V{{ qualifyResult.archive_link.旧版本 }}</dd>
            <dt>新依据</dt><dd>{{ qualifyResult.archive_link.新依据编号 }} V{{ qualifyResult.archive_link.新版本 }}</dd>
          </dl>
          <details v-if="qualifyResult.claimed_basis">
            <summary>查看本单冻结的领用依据快照</summary>
            <pre class="flow-json">{{ JSON.stringify(qualifyResult.claimed_basis, null, 2) }}</pre>
          </details>
        </div>
        <p v-if="qualifyError" class="error-text" data-testid="flow-qualify-error">{{ qualifyError }}</p>
      </article>

      <!-- 预测结果模块：领取 / 更正 / 历史 -->
      <article v-if="moduleKey === 'prediction' || moduleKey === 'basis'" class="flow-card" data-testid="flow-pred-card">
        <h4>② 从预测领取依据 / 更正解释</h4>
        <label class="flow-field">
          <span>预测编号 / 预测 ID</span>
          <input v-model="claimRef" data-testid="flow-claim-ref" placeholder="例如：4 或 PRED-0001" />
        </label>
        <label class="flow-field">
          <span>复核人（甲 / 乙 …）</span>
          <input v-model="claimReviewer" data-testid="flow-claim-reviewer" placeholder="例如：甲" />
        </label>
        <button class="btn primary" type="button" data-testid="flow-claim-btn" @click="claimFromPrediction">
          发起复核并领取当前依据
        </button>
        <hr />
        <label class="flow-field">
          <span>更正目标预测编号 / ID</span>
          <input v-model="correctRef" data-testid="flow-correct-ref" placeholder="与领取相同的预测" />
        </label>
        <label class="flow-field">
          <span>管理员 / 质检员</span>
          <input v-model="operator" data-testid="flow-operator" placeholder="例如：管理员-质检" />
        </label>
        <label class="flow-field">
          <span>新解释（发布后只领新依据）</span>
          <textarea v-model="newExplanation" rows="3" data-testid="flow-new-explanation" placeholder="更正后的预测解释原文"></textarea>
        </label>
        <label class="flow-field">
          <span>更正说明</span>
          <input v-model="reason" data-testid="flow-correct-reason" placeholder="旧材料为何撤下" />
        </label>
        <button class="btn" type="button" data-testid="flow-correct-btn" @click="correctExplanation">
          更正解释并撤回归档旧材料
        </button>
        <hr />
        <label class="flow-field">
          <span>依据历史查询（含已归档旧依据）</span>
          <input v-model="historyRef" data-testid="flow-history-ref" placeholder="预测编号 / ID" />
        </label>
        <button class="btn ghost" type="button" data-testid="flow-history-btn" @click="loadBasisHistory">
          刷新返回全部依据版本
        </button>
      </article>

      <!-- 归档联模块：对账 -->
      <article v-if="moduleKey === 'review_link'" class="flow-card" data-testid="flow-link-card">
        <h4>② 发布新解释时的领用对账</h4>
        <label class="flow-field">
          <span>预测编号 / ID</span>
          <input v-model="reconcileRef" data-testid="flow-reconcile-ref" placeholder="例如：4" />
        </label>
        <button class="btn primary" type="button" data-testid="flow-reconcile-btn" @click="loadReconcile">
          核对已领取依据与失格旧材料
        </button>
        <div v-if="reconcileResult" class="flow-result" data-testid="flow-reconcile-result">
          <p class="flow-message">{{ reconcileResult.message }}</p>
          <h5>领用单资格</h5>
          <table class="mini-table">
            <thead><tr><th>复核单</th><th>领取人</th><th>依据</th><th>状态</th><th>资格</th></tr></thead>
            <tbody>
              <tr v-for="c in reconcileResult.claimed ?? []" :key="c.复核ID">
                <td>{{ c.复核单号 }}</td><td>{{ c.领取人 }}</td>
                <td>{{ c.依据编号 }} V{{ c.依据版本 }}</td><td>{{ c.复核状态 }}</td>
                <td><span class="qual-badge" :class="qualClass(c.资格状态)">{{ c.资格状态 }}</span></td>
              </tr>
            </tbody>
          </table>
          <h5>已失去新办资格的旧材料</h5>
          <ul class="flow-list">
            <li v-for="m in reconcileResult.archived_materials ?? []" :key="m.依据编号">
              {{ m.依据编号 }} V{{ m.版本号 }}：{{ m.解释内容 }}
            </li>
          </ul>
        </div>
        <p v-if="reconcileError" class="error-text">{{ reconcileError }}</p>
      </article>

      <!-- 审计模块：重开旧材料 -->
      <article v-if="moduleKey === 'audit'" class="flow-card" data-testid="flow-audit-card">
        <h4>② 办结后从审计重开旧材料</h4>
        <label class="flow-field">
          <span>审计记录 ID（更正归档那条）</span>
          <input v-model="reopenAuditId" data-testid="flow-reopen-audit-id" placeholder="例如：7" />
        </label>
        <button class="btn primary" type="button" data-testid="flow-reopen-btn" @click="reopenOldMaterial">
          重开旧材料并核对办结状态
        </button>
        <div v-if="reopenResult" class="flow-result" data-testid="flow-reopen-result">
          <p class="flow-message">{{ reopenResult.message }}</p>
          <p>原解释：<strong data-testid="flow-reopen-original">{{ reopenResult.original_explanation }}</strong></p>
          <p>实际办结状态：<strong data-testid="flow-reopen-status">{{ reopenResult.completion_check?.实际办结状态 }}</strong></p>
          <p>一致性：<span :class="reopenResult.consistent ? 'ok-text' : 'error-text'">{{ reopenResult.claim_consistency }}</span></p>
          <details>
            <summary>查看办结核对明细</summary>
            <pre class="flow-json">{{ JSON.stringify(reopenResult.completion_check, null, 2) }}</pre>
          </details>
        </div>
        <p v-if="reopenError" class="error-text" data-testid="flow-reopen-error">{{ reopenError }}</p>
      </article>
    </div>

    <div v-if="lastMutation" class="flow-result flow-mutation" data-testid="flow-mutation">
      <p class="flow-message" :class="{ bad: !lastMutation.ok }">{{ lastMutation.message }}</p>
      <details>
        <summary>查看返回数据</summary>
        <pre class="flow-json">{{ JSON.stringify(lastMutation.raw, null, 2) }}</pre>
      </details>
    </div>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import { workflowGet, workflowPost, type WorkflowResult } from '@/api/backend-service'

const props = defineProps<{ moduleKey: string }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const qualifyId = ref('')
const qualifyResult = ref<WorkflowResult | null>(null)
const qualifyError = ref('')

const claimRef = ref('')
const claimReviewer = ref('')
const correctRef = ref('')
const operator = ref('管理员')
const newExplanation = ref('')
const reason = ref('')
const historyRef = ref('')
const reconcileRef = ref('')
const reconcileResult = ref<WorkflowResult | null>(null)
const reconcileError = ref('')
const reopenAuditId = ref('')
const reopenResult = ref<WorkflowResult | null>(null)
const reopenError = ref('')
const lastMutation = ref<{ ok: boolean; message: string; raw: WorkflowResult } | null>(null)

function qualClass(state: unknown): string {
  if (state === '要重核') return 'qual-recheck'
  if (state === '可继续') return 'qual-continue'
  if (state === '已重办') return 'qual-rehandled'
  if (state === '已撤回') return 'qual-withdrawn'
  return 'qual-other'
}

async function loadQualification() {
  qualifyError.value = ''
  qualifyResult.value = null
  const id = Number(qualifyId.value.trim())
  if (!id) {
    qualifyError.value = '请输入复核单 ID'
    return
  }
  try {
    qualifyResult.value = await workflowGet(`/api/review/${id}/qualification`)
  } catch (error) {
    qualifyError.value = error instanceof Error ? error.message : '资格核对失败'
  }
}

async function claimFromPrediction() {
  lastMutation.value = null
  const ref = claimRef.value.trim()
  const reviewer = claimReviewer.value.trim()
  if (!ref || !reviewer) {
    lastMutation.value = { ok: false, message: '请填写预测编号和复核人', raw: {} }
    return
  }
  try {
    const result = await workflowPost(`/api/prediction/${encodeURIComponent(ref)}/claim`, { 复核人员: reviewer })
    lastMutation.value = { ok: Boolean(result.ok), message: result.message || '已领取', raw: result }
    if (result.ok) emit('changed')
  } catch (error) {
    lastMutation.value = { ok: false, message: error instanceof Error ? error.message : '领取失败', raw: {} }
  }
}

async function correctExplanation() {
  lastMutation.value = null
  const ref = correctRef.value.trim()
  if (!ref || !newExplanation.value.trim()) {
    lastMutation.value = { ok: false, message: '请填写预测编号和新解释原文', raw: {} }
    return
  }
  try {
    const result = await workflowPost(`/api/prediction/${encodeURIComponent(ref)}/correct`, {
      操作人员: operator.value.trim() || '管理员',
      新解释: newExplanation.value.trim(),
      更正说明: reason.value.trim(),
    })
    lastMutation.value = { ok: Boolean(result.ok), message: result.message || '更正完成', raw: result }
    if (result.ok) emit('changed')
  } catch (error) {
    lastMutation.value = { ok: false, message: error instanceof Error ? error.message : '更正失败', raw: {} }
  }
}

async function loadBasisHistory() {
  const ref = historyRef.value.trim() || correctRef.value.trim() || claimRef.value.trim()
  if (!ref) {
    lastMutation.value = { ok: false, message: '请填写预测编号 / ID', raw: {} }
    return
  }
  try {
    const result = await workflowGet(`/api/prediction/${encodeURIComponent(ref)}/basis`)
    lastMutation.value = { ok: true, message: result.message || '依据历史已返回', raw: result }
  } catch (error) {
    lastMutation.value = { ok: false, message: error instanceof Error ? error.message : '历史查询失败', raw: {} }
  }
}

async function loadReconcile() {
  reconcileError.value = ''
  reconcileResult.value = null
  const ref = reconcileRef.value.trim()
  if (!ref) {
    reconcileError.value = '请输入预测编号 / ID'
    return
  }
  try {
    reconcileResult.value = await workflowGet(`/api/prediction/${encodeURIComponent(ref)}/reconcile`)
  } catch (error) {
    reconcileError.value = error instanceof Error ? error.message : '对账失败'
  }
}

async function reopenOldMaterial() {
  reopenError.value = ''
  reopenResult.value = null
  const id = Number(reopenAuditId.value.trim())
  if (!id) {
    reopenError.value = '请输入审计记录 ID'
    return
  }
  try {
    reopenResult.value = await workflowPost(`/api/audit/${id}/reopen`, { 操作人员: '审计员' })
    if (reopenResult.value?.ok === false) reopenError.value = String(reopenResult.value.message || '重开失败')
    emit('changed')
  } catch (error) {
    reopenError.value = error instanceof Error ? error.message : '重开失败'
  }
}

// 供模板使用：当前模块键（props 在 script setup 中需显式引用以免未使用告警）
void props
</script>

<style scoped>
.flow-panel {
  margin: 14px 0;
  padding: 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
}
.flow-head h3 { margin: 0 0 6px; font-size: 17px; }
.flow-head p { margin: 0 0 12px; color: var(--muted); font-size: 13px; line-height: 1.7; }
.flow-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }
.flow-card { border: 1px solid var(--border); border-radius: 8px; padding: 12px; background: #fbfdfc; }
.flow-card h4 { margin: 0 0 10px; font-size: 14px; }
.flow-card h5 { margin: 12px 0 6px; font-size: 13px; }
.flow-field { display: block; margin-bottom: 8px; font-size: 12px; color: var(--muted); }
.flow-field span { display: block; margin-bottom: 4px; }
.flow-field input, .flow-field textarea {
  width: 100%; box-sizing: border-box; border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit;
}
.flow-card hr { border: none; border-top: 1px dashed var(--border); margin: 12px 0; }
.flow-result { margin-top: 10px; font-size: 13px; }
.flow-message { margin: 4px 0; line-height: 1.7; }
.flow-message.bad { color: #b42318; }
.flow-note { color: var(--muted); line-height: 1.7; margin: 4px 0; }
.flow-kv { display: grid; grid-template-columns: 72px 1fr; gap: 2px 8px; margin: 8px 0; }
.flow-kv dt { color: var(--muted); }
.flow-kv dd { margin: 0; word-break: break-all; }
.flow-json {
  max-height: 260px; overflow: auto; background: #1e293b; color: #e2e8f0; border-radius: 6px;
  padding: 10px; font-size: 12px; white-space: pre-wrap; word-break: break-all;
}
.flow-mutation { margin-top: 12px; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.mini-table th, .mini-table td { border: 1px solid var(--border); padding: 5px 7px; text-align: left; }
.flow-list { margin: 6px 0; padding-left: 18px; line-height: 1.8; }
.ok-text { color: #15803d; font-weight: 700; }
.error-text { color: #b42318; }
.qual-badge { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.qual-continue { background: #dcfce7; color: #166534; }
.qual-recheck { background: #fee2e2; color: #991b1b; }
.qual-rehandled { background: #e0e7ff; color: #3730a3; }
.qual-withdrawn { background: #e5e7eb; color: #374151; }
.qual-other { background: #fef3c7; color: #92400e; }
</style>
