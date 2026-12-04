import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  createSession as apiCreateSession,
  createWorkspace as apiCreateWorkspace,
  deleteWorkspace as apiDeleteWorkspace,
  listMessages as apiListMessages,
  listSessions as apiListSessions,
  listWorkspaces as apiListWorkspaces,
  type ChatMessage,
  type RunEvent,
  type Workspace,
  type WorkspaceSession
} from '@/api/workspace'

export type RunStatus = 'idle' | 'running' | 'succeeded' | 'failed' | 'cancelled'
export type StepStatus = 'waiting' | 'running' | 'done' | 'failed'

export interface ChatStep {
  key: string
  label: string
  status: StepStatus
  /** 工具执行结果摘要；仅工具步骤有值。用于让用户看到调用是否成功。 */
  detail?: string
  /** 工具是否报错。渲染时用于区分成功/失败。 */
  isError?: boolean
}

export const useWorkspaceStore = defineStore('workspace', () => {
  // 工作区（P0）
  const workspaces = ref<Workspace[]>([])
  const activeId = ref<number | null>(null)
  const loading = ref(false)

  // 会话与步骤流（P1）
  const sessions = ref<WorkspaceSession[]>([])
  const activeSessionId = ref<string | null>(null)
  const messages = ref<ChatMessage[]>([])
  const steps = ref<ChatStep[]>([])
  const runStatus = ref<RunStatus>('idle')

  const activeWorkspace = computed(
    () => workspaces.value.find(item => item.id === activeId.value) ?? null
  )

  async function fetchWorkspaces() {
    loading.value = true
    try {
      workspaces.value = await apiListWorkspaces()
      if (activeId.value !== null && !workspaces.value.some(item => item.id === activeId.value)) {
        activeId.value = workspaces.value[0]?.id ?? null
      }
    } finally {
      loading.value = false
    }
  }

  function selectWorkspace(workspaceId: number | null) {
    if (activeId.value === workspaceId) return
    activeId.value = workspaceId
    resetConversation()
    sessions.value = []
  }

  async function addWorkspace(name: string, rootPath: string): Promise<Workspace> {
    const created = await apiCreateWorkspace({ name, root_path: rootPath })
    workspaces.value = [created, ...workspaces.value]
    selectWorkspace(created.id)
    return created
  }

  async function removeWorkspace(workspaceId: number) {
    await apiDeleteWorkspace(workspaceId)
    workspaces.value = workspaces.value.filter(item => item.id !== workspaceId)
    if (activeId.value === workspaceId) {
      selectWorkspace(workspaces.value[0]?.id ?? null)
    }
  }

  // ─── 会话 ───

  async function fetchSessions(workspaceId: number) {
    if (!workspaceId) {
      sessions.value = []
      return
    }
    sessions.value = await apiListSessions(workspaceId)
  }

  async function createChatSession(workspaceId: number, title?: string): Promise<WorkspaceSession> {
    const created = await apiCreateSession(workspaceId, title)
    sessions.value = [created, ...sessions.value]
    activeSessionId.value = created.id
    messages.value = []
    steps.value = []
    runStatus.value = 'idle'
    return created
  }

  async function selectSession(sessionId: string) {
    if (activeSessionId.value === sessionId) return
    activeSessionId.value = sessionId
    steps.value = []
    runStatus.value = 'idle'
    messages.value = await apiListMessages(sessionId)
  }

  function resetConversation() {
    activeSessionId.value = null
    messages.value = []
    steps.value = []
    runStatus.value = 'idle'
  }

  function appendMessage(message: ChatMessage) {
    messages.value = [...messages.value, message]
  }

  function beginRun() {
    steps.value = []
    runStatus.value = 'running'
  }

  function upsertStep(label: string, status: StepStatus) {
    const key = `step:${label}`
    const existing = steps.value.find(item => item.key === key)
    if (existing) {
      existing.status = status
      steps.value = [...steps.value]
      return
    }
    steps.value = [...steps.value, { key, label, status }]
  }

  function handleRunEvent(event: RunEvent) {
    const type = String(event.type || '')
    const seq = typeof event.seq === 'number' ? event.seq : undefined

    if (type === 'step_started') {
      upsertStep(String(event.step || '执行步骤'), 'running')
      return
    }
    if (type === 'step_finished') {
      upsertStep(String(event.step || '执行步骤'), 'done')
      return
    }
    if (type === 'tool_call') {
      const name = String(event.name || 'tool')
      const callId = typeof event.call_id === 'string' ? event.call_id : undefined
      steps.value = [
        ...steps.value,
        {
          key: `tool:${callId ?? seq ?? name}:${steps.value.length}`,
          label: `调用工具 ${name}`,
          status: 'running'
        }
      ]
      return
    }
    if (type === 'tool_result') {
      // 工具结果此前被静默丢弃，用户只能看到"调用工具"却不知道成败。
      // 这里按 call_id 找回对应步骤并补上结果；找不到时追加一条独立条目，
      // 保证结果不会凭空消失。
      const callId = typeof event.call_id === 'string' ? event.call_id : undefined
      const isError = Boolean(event.is_error)
      const output = String(event.output || '').trim()
      const detail = output.length > 400 ? `${output.slice(0, 400)}…` : output
      const index = callId
        ? steps.value.findIndex(item => item.key.startsWith(`tool:${callId}:`))
        : -1

      if (index >= 0) {
        steps.value = steps.value.map((item, i) =>
          i === index
            ? { ...item, status: isError ? 'failed' : 'done', detail, isError }
            : item
        )
      } else {
        const name = String(event.name || 'tool')
        steps.value = [
          ...steps.value,
          {
            key: `tool-result:${callId ?? seq ?? name}:${steps.value.length}`,
            label: `${name} 返回`,
            status: isError ? 'failed' : 'done',
            detail,
            isError
          }
        ]
      }
      return
    }
    if (type === 'message') {
      const role = event.role === 'user' ? 'user' : 'assistant'
      appendMessage({ role, content: String(event.content || ''), created_at: new Date().toISOString() })
      return
    }
    if (type === 'error') {
      runStatus.value = 'failed'
      appendMessage({
        role: 'assistant',
        content: `执行失败：${String(event.message || '未知错误')}`,
        created_at: new Date().toISOString()
      })
      return
    }
    if (type === 'finished') {
      const raw = String(event.status || '')
      const status: RunStatus = raw === 'succeeded' || raw === 'cancelled' ? raw : 'failed'
      runStatus.value = status
      steps.value = steps.value.map(item =>
        item.status === 'running' ? { ...item, status: status === 'succeeded' ? 'done' : 'failed' } : item
      )
    }
  }

  function failStream(message: string) {
    runStatus.value = 'failed'
    appendMessage({
      role: 'assistant',
      content: `执行失败：${message}`,
      created_at: new Date().toISOString()
    })
  }

  return {
    // 工作区
    workspaces,
    activeId,
    activeWorkspace,
    loading,
    fetchWorkspaces,
    selectWorkspace,
    addWorkspace,
    removeWorkspace,
    // 会话
    sessions,
    activeSessionId,
    messages,
    steps,
    runStatus,
    fetchSessions,
    createChatSession,
    selectSession,
    resetConversation,
    appendMessage,
    beginRun,
    handleRunEvent,
    failStream
  }
})
