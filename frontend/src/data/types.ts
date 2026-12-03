/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type DialogField = {
  key: string
  label: string
  placeholder?: string
  required?: boolean
  multiline?: boolean
  defaultValue?: string
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 统计卡片第二、第三张分别对应的状态；缺省沿用旧规则。 */
  metricStatuses?: [string, string]
  /** 需要弹框补参数的动作（其余动作直接调用）。 */
  dialogActions?: Record<string, DialogField[]>
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  review?: EntryRow
  link?: EntryRow
  [key: string]: unknown
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
