import { visible } from '@/components/projectDelivery'
import { computed, ref, shallowRef, type Ref } from 'vue'
import apiClient from '@/api/client'
import type { Project } from '@/api/projects'
import { beijingDate, matchesFollowup } from '@/utils/projectFollowup'

export interface DeliveryLink {
  project_id: string
  task_id: string
  owner?: string
  next_follow_up_on?: string
  mission_ids: string[]
}
export interface DeliverySummary {
  tasks: DeliveryLink[]
  open_actions: Record<string, number>
}
export type DeliveryFilter = 'all' | 'risk' | 'follow' | 'review' | 'incomplete'
export function projectMetrics(project: Project | undefined, links: DeliveryLink[], today: string) {
  const byTask = new Map(links.filter(t => t.project_id === project?.id).map(t => [t.task_id, t]))
  const rows = (project?.tasks || []).map(t => {
    const link = byTask.get(t.id)
    return link ? { ...t, context: { ...t.context, next_follow_up_on: link.next_follow_up_on ?? t.context?.next_follow_up_on } } : t
  })
  return {
    follow: rows.filter(t => matchesFollowup(t, 'follow', today)).length,
    risk: rows.filter(t => visible(t, undefined, 'risk', today)).length,
    review: rows.filter(t => matchesFollowup(t, 'review', today)).length
  }
}

export function defaultProject(projects: Project[]) {
  const count = (p: Project) => (p.tasks || []).filter(t => !['accepted','completed','done','archived','cancelled'].includes(t.status)).length
  return [...projects].sort((a,b) => count(b) - count(a) || (b.tasks?.length || 0) - (a.tasks?.length || 0))[0]
}
export function useDeliveryOverview(project: Ref<Project | undefined>) {
  const data = shallowRef<DeliverySummary>()
  const error = ref(false)
  const today = ref(beijingDate())
  let nextRead = 0
  let requestNumber = 0
  async function readDelivery(force = false) {
    if (!force && Date.now() < nextRead) return
    today.value = beijingDate()
    nextRead = Date.now() + 60000
    const number = ++requestNumber
    try {
      const response = await apiClient.get<DeliverySummary>('/api/v3/projects/delivery/summary', { suppressErrorToast: true })
      if (number !== requestNumber) return
      if (!Array.isArray(response.data?.tasks)) throw Error('invalid summary')
      data.value = response.data
      error.value = false
    } catch {
      if (number === requestNumber) {
        data.value = undefined
        error.value = true
      }
    }
  }
  const metrics = computed(() => projectMetrics(project.value, data.value?.tasks || [], today.value))
  return { data, metrics, error, readDelivery }
}
