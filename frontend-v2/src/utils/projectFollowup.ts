export type FollowupFilter = 'all' | 'follow' | 'overdue' | 'review' | 'paused'
type FollowupTask = { status: string; context?: Record<string, unknown> }
const active = new Set(['todo', 'pending', 'ready', 'in_progress', 'doing', 'active', 'blocked'])
const progressing = new Set(['in_progress', 'doing', 'active', 'blocked'])
const review = new Set(['review', 'in_review', 'pending_review', 'awaiting_review'])
const labels: Record<string, string> = {
  todo:'待开始', pending:'待开始', ready:'待开始', in_progress:'进行中', doing:'进行中', active:'进行中',
  blocked:'受阻', review:'待验收', in_review:'待验收', pending_review:'待验收', awaiting_review:'待验收',
  paused:'暂停', done:'已完成', completed:'已完成', accepted:'已验收', archived:'已归档', cancelled:'已取消'
}
export const statusLabel = (s: string) => labels[s] || s || '未登记'
export const contextText = (task: FollowupTask, field: string): string => {
  const value = task.context?.[field]
  return typeof value === 'string' ? value.trim() : ''
}
export function dateOnly(value: unknown): string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return ''
  const date = new Date(value + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value ? value : ''
}
export function isVerified(task: FollowupTask): boolean {
  return task.status === 'accepted' && Boolean(contextText(task, 'acceptance_evidence'))
}
export function matchesFollowup(task: FollowupTask, filter: FollowupFilter, today: string): boolean {
  const follow = dateOnly(task.context?.next_follow_up_on)
  const due = dateOnly(task.context?.acceptance_due_on)
  switch (filter) {
    case 'follow': return active.has(task.status) && Boolean(follow) && follow <= today
    case 'overdue': return progressing.has(task.status) && Boolean(due) && due < today
    case 'review': return review.has(task.status)
    case 'paused': return task.status === 'paused'
    default: return true
  }
}
export function beijingDate(): string {
  const parts = new Intl.DateTimeFormat('en', { timeZone:'Asia/Shanghai', year:'numeric', month:'2-digit', day:'2-digit' }).formatToParts(new Date())
  return ['year','month','day'].map(type => parts.find(part => part.type === type)?.value).join('-')
}
