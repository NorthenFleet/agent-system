import apiClient, { type ApiRequestError } from '@/api/client'
import type { ProjectTask } from '@/api/projects'
import { contextText, dateOnly, matchesFollowup, type FollowupFilter } from '@/utils/projectFollowup'

export interface ProjectExecution {
  mission_id: string
  plan_version: number
  title: string
  status: string
  agent: string
  step: string
}
export interface TaskDelivery {
  deadline?: string
  milestone?: string
  next_follow_up_on: string
  next: string
  blocker: string
  start_on: string
  end_on: string
  owner: string
  missions: ProjectExecution[]
  baseline_start_on: string
  baseline_end_on: string
  forecast_start_on: string
  forecast_end_on: string
  delay_days: number | null
  forecast_reason: string
  depends_on: string[]
  affects: string[]
  revisions: { start_on: string; end_on: string; reason: string; at: string }[]
  actual_on: string
}
export interface TaskPatch {
  next_follow_up_on?: string
  next?: string
  blocker?: string
  owner?: string
  mission_ids?: string[]
  depends_on?: string[]
  start_on?: string
  end_on?: string
  reason?: string
}

export interface FollowupAction {
  id: string
  task_id: string
  issue: string
  action: string
  owner: string
  reviewer: string
  due_on: string
  status: 'open' | 'failed' | 'verified'
  evidence: string
  created_at: string
  verified_at: string
  reviews?: {id:number; verified_at:string; evidence:string; passed:boolean}[]
}
export interface Delivery {
  can_edit: boolean
  tasks: Record<string, TaskDelivery>
  weekly: {
    week_start: string; week_end: string; captured_at: string; baseline_kind: 'monday' | 'late' | 'missing'
    planned: string[]; accepted: string[]; planned_accepted: string[]; added: string[]
    version_changed?: string[]
    carryover: string[]; missing_evidence: string[]; rate: number | null
  }
  actions: FollowupAction[]
  missions: ProjectExecution[]
}

export function withDelivery(task: ProjectTask, extra?: TaskDelivery): ProjectTask {
  if (!extra) return task
  const context = { ...task.context }
  for (const key of ['next', 'blocker', 'next_follow_up_on'] as const) {
    if (extra[key] != null) context[key] = extra[key]
  }
  return { ...task, context }
}

export type DeliveryFilter = FollowupFilter | 'risk' | 'blocked' | 'incomplete'
export const complete = (task: ProjectTask) => ['done', 'completed', 'accepted', 'archived', 'cancelled'].includes(task.status)
export const agentName = (task: ProjectTask, extra?: TaskDelivery) =>
  task.assignee_agent || task.assignee_agent_id || [...new Set(extra?.missions?.map(m => m.agent).filter(Boolean))].join('、') || '未分配'

export function visible(task: ProjectTask, extra: TaskDelivery | undefined, filter: DeliveryFilter, today: string) {
  if (filter === 'blocked') return task.status === 'blocked'
  if (filter === 'risk') {
    const due = dateOnly(task.context?.milestone_on) || dateOnly(task.context?.deadline) || dateOnly(extra?.deadline)
    return task.status === 'blocked' || matchesFollowup(task, 'overdue', today) ||
      (!complete(task) && task.status !== 'paused' && !!due && due < today)
  }
  if (filter === 'incomplete') return !complete(task) && (!(extra?.owner || contextText(task,'owner')) || !dateOnly(task.context?.next_follow_up_on))
  return matchesFollowup(task, filter, today)
}
const DAY = 86400000
export const day = (d: string) => Date.parse(d + 'T00:00:00Z') / DAY
export const shift = (d: string, amount: number) => dateOnly(d) ? new Date((day(d) + amount) * DAY).toISOString().slice(0, 10) : ''
export const monday = (d: string) => shift(d, -((new Date(d + 'T00:00:00Z').getUTCDay() + 6) % 7))

const path = (project: string) => '/api/v3/projects/' + encodeURIComponent(project) + '/delivery'
export const loadDelivery = (project: string, week: string, signal: AbortSignal) =>
  apiClient.get<Delivery>(path(project), { params: { week_start: week }, signal, suppressErrorToast: true })
export const patchTask = (project: string, id: string, values: TaskPatch) =>
  apiClient.put(path(project) + '/tasks/' + encodeURIComponent(id), values, { suppressErrorToast: true })
export function errorMessage(e: unknown) {
  const d = (e as ApiRequestError)?.response?.data?.detail
  return typeof d === 'string' && d.length <= 220 ? d : '请求未完成，请检查填写内容、权限或网络。'
}

export type NewAction = Pick<FollowupAction, 'task_id' | 'issue' | 'action' | 'owner' | 'reviewer' | 'due_on'>
export const createAction = (project: string, action: NewAction) =>
  apiClient.post(path(project) + '/actions', action, { suppressErrorToast: true })
export const verifyAction = (project: string, id: string, passed: boolean, evidence: string) =>
  apiClient.post(path(project) + '/actions/' + encodeURIComponent(id) + '/verify', { passed, evidence }, { suppressErrorToast: true })
