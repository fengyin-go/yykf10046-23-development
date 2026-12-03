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

    <ArchiveFlowPanel
      v-if="flowPanelKeys.includes(meta.key)"
      :module-key="meta.key"
      @changed="reload"
    />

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
          <td v-for="column in meta.fields" :key="column" :class="{ 'cell-long': longColumns.includes(column) }">
            <span
              v-if="column === '办理资格' && row[column]"
              class="qual-badge"
              :class="qualClass(String(row[column]))"
              :data-testid="`qual-${row.id}`"
            >{{ row[column] }}</span>
            <template v-else>{{ row[column] ?? '—' }}</template>
          </td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="onRowAction(action, row)"
            >
              {{ action }}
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

    <div v-if="showActionDialog" class="modal-backdrop" data-testid="action-dialog">
      <form class="modal" @submit.prevent="submitActionDialog">
        <h3>{{ dialogTitle }}</h3>
        <p class="dialog-hint">记录 {{ dialogRow?.[meta.fields[0]] ?? `#${dialogRow?.id}` }} · 动作「{{ dialogAction }}」</p>
        <label v-for="field in dialogFields" :key="field.key" class="create-field">
          <span>{{ field.label }}{{ field.required ? ' *' : '' }}</span>
          <textarea
            v-if="field.multiline"
            v-model="dialogValues[field.key]"
            rows="3"
            :data-testid="`action-field-${field.key}`"
            :placeholder="field.placeholder"
            :required="field.required"
          ></textarea>
          <input
            v-else
            v-model="dialogValues[field.key]"
            :data-testid="`action-field-${field.key}`"
            :placeholder="field.placeholder"
            :required="field.required"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showActionDialog = false">取消</button>
          <button class="btn primary" data-testid="action-dialog-submit" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认执行' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import ArchiveFlowPanel from '@/components/ArchiveFlowPanel.vue'
import type { EntryRow } from '@/data/types'
import type { DialogField } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

const flowPanelKeys = ['review', 'prediction', 'review_link', 'audit', 'basis']
const longColumns = ['解释内容', '预测依据', '新解释', '旧解释', '处置结论', '资格核验说明', '附注']

function qualClass(state: string): string {
  if (state === '要重核') return 'qual-recheck'
  if (state === '可继续') return 'qual-continue'
  if (state === '已重办') return 'qual-rehandled'
  if (state === '已撤回') return 'qual-withdrawn'
  return 'qual-other'
}

const stats = computed(() => {
  const secondStatus = meta.metricStatuses?.[0] ?? meta.statuses[1]
  const thirdStatus = meta.metricStatuses?.[1]
    ?? (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])
  return [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === secondStatus).length },
    { label: meta.metrics[2], value: rows.value.filter((row) => row.status === thirdStatus).length },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// 带参数的动作弹框
const showActionDialog = ref(false)
const acting = ref(false)
const dialogAction = ref('')
const dialogRow = ref<EntryRow | null>(null)
const dialogFields = ref<DialogField[]>([])
const dialogValues = ref<Record<string, string>>({})
const dialogTitle = computed(() => `执行「${dialogAction.value}」`)

function onRowAction(action: string, row: EntryRow) {
  const fields = meta.dialogActions?.[action]
  if (fields && fields.length) {
    dialogAction.value = action
    dialogRow.value = row
    dialogFields.value = fields
    dialogValues.value = Object.fromEntries(
      fields.map((field) => [
        field.key,
        field.defaultValue
          ?? (field.key === '复核人员' || field.key === '查看人' || field.key === '确认人' || field.key === '退回人' || field.key === '办理人'
            ? String(row['复核人员'] ?? row['领取人'] ?? '')
            : ''),
      ]),
    )
    errorMessage.value = ''
    showActionDialog.value = true
    return
  }
  void executeAction(action, row, {})
}

async function submitActionDialog() {
  if (dialogRow.value == null) return
  const missing = dialogFields.value
    .filter((field) => field.required && !dialogValues.value[field.key]?.trim())
    .map((field) => field.label)
  if (missing.length) {
    errorMessage.value = `请填写：${missing.join('、')}`
    return
  }
  const values: Record<string, unknown> = {}
  for (const field of dialogFields.value) {
    const value = dialogValues.value[field.key]
    if (value !== undefined && value !== '') values[field.key] = value
  }
  showActionDialog.value = false
  await executeAction(dialogAction.value, dialogRow.value, values)
}

async function executeAction(action: string, row: EntryRow, values: Record<string, unknown>) {
  acting.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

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
.dialog-hint { margin: 0 0 12px; color: var(--muted); font-size: 12px; }
.cell-long {
  max-width: 340px;
  white-space: normal;
  word-break: break-word;
  line-height: 1.6;
}
.qual-badge {
  display: inline-block;
  padding: 1px 9px;
  border-radius: 999px;
  font-size: 12px;
  white-space: nowrap;
}
.qual-continue { background: #dcfce7; color: #166534; }
.qual-recheck { background: #fee2e2; color: #991b1b; font-weight: 700; }
.qual-rehandled { background: #e0e7ff; color: #3730a3; }
.qual-withdrawn { background: #e5e7eb; color: #374151; }
.qual-other { background: #fef3c7; color: #92400e; }
.modal textarea {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 8px;
  font: inherit;
}
</style>
