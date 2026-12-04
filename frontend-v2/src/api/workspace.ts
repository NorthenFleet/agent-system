import apiClient from './client'

const BASE = '/api/v1/workspace'

export interface Workspace {
  id: number
  name: string
  root_path: string
  is_git: boolean
  created_at: string | null
  last_opened_at: string | null
}

export interface FileTreeEntry {
  name: string
  path: string
  is_dir: boolean
  size: number | null
  mtime: string | null
}

export interface FileTreeResponse {
  path: string
  entries: FileTreeEntry[]
  truncated: boolean
}

export interface FileContentResponse {
  path: string
  name: string
  ext: string
  size: number
  mtime: string | null
  encoding: string
  content: string
}

/** 当前 AI 运行时及其降级状态。
 *
 * `degraded` 为 true 时表示配置的运行时不可用、已回退到 mock。此时工作台
 * 仍能对话，但回复是脚本化的假数据——界面必须显著提示，否则用户会把
 * mock 输出当成真实模型结果。
 */
export interface RuntimeStatus {
  /** .env 里配置的运行时：dsh | openclaw | mock */
  configured: string
  /** 实际生效的运行时 */
  active: string
  degraded: boolean
  /** 降级原因；未降级时为空串 */
  reason: string
}

export async function listWorkspaces(): Promise<Workspace[]> {
  const { data } = await apiClient.get<Workspace[]>(`${BASE}/workspaces`)
  return data
}

/** 读取运行时状态。失败时返回 null——状态条只是提示，不应阻塞工作台。 */
export async function fetchRuntimeStatus(): Promise<RuntimeStatus | null> {
  try {
    const { data } = await apiClient.get<RuntimeStatus>(`${BASE}/runtime`)
    return data
  } catch {
    return null
  }
}

export async function createWorkspace(payload: { name: string; root_path: string }): Promise<Workspace> {
  const { data } = await apiClient.post<Workspace>(`${BASE}/workspaces`, payload)
  return data
}

export async function deleteWorkspace(workspaceId: number): Promise<void> {
  await apiClient.delete(`${BASE}/workspaces/${workspaceId}`)
}

export async function listTree(workspaceId: number, path = ''): Promise<FileTreeResponse> {
  const { data } = await apiClient.get<FileTreeResponse>(`${BASE}/workspaces/${workspaceId}/tree`, {
    params: path ? { path } : {}
  })
  return data
}

export async function readFile(workspaceId: number, path: string): Promise<FileContentResponse> {
  const { data } = await apiClient.get<FileContentResponse>(`${BASE}/workspaces/${workspaceId}/file`, {
    params: { path }
  })
  return data
}

// ─── 会话与执行（P1） ───

export interface WorkspaceSession {
  id: string
  workspace_id: number
  title: string
  status: string
  created_at: string | null
  updated_at: string | null
}

export interface ChatMessage {
  id?: number
  session_id?: string
  run_id?: string | null
  role: 'user' | 'assistant' | 'system'
  content: string
  created_at?: string | null
}

export interface TaskRun {
  id: string
  session_id: string
  goal: string
  status: string
  snapshot_ref?: string | null
  started_at?: string | null
  finished_at?: string | null
  error?: string | null
}

export interface RunEvent {
  type: string
  seq?: number
  [key: string]: unknown
}

export async function listSessions(workspaceId: number): Promise<WorkspaceSession[]> {
  const { data } = await apiClient.get<WorkspaceSession[]>(`${BASE}/sessions`, {
    params: { workspace_id: workspaceId }
  })
  return data
}

export async function createSession(workspaceId: number, title?: string): Promise<WorkspaceSession> {
  const { data } = await apiClient.post<WorkspaceSession>(`${BASE}/sessions`, {
    workspace_id: workspaceId,
    title
  })
  return data
}

export async function listMessages(sessionId: string): Promise<ChatMessage[]> {
  const { data } = await apiClient.get<ChatMessage[]>(`${BASE}/sessions/${sessionId}/messages`)
  return data
}

export async function createRun(sessionId: string, goal: string): Promise<TaskRun> {
  const { data } = await apiClient.post<TaskRun>(`${BASE}/sessions/${sessionId}/runs`, { goal })
  return data
}

export async function cancelRun(runId: string): Promise<TaskRun> {
  const { data } = await apiClient.post<TaskRun>(`${BASE}/runs/${runId}/cancel`)
  return data
}

/** 解析一个 SSE 事件块中的 data 行；心跳（{}）返回 null。 */
export function parseSseBlock(block: string): RunEvent | null {
  const payload = block
    .split('\n')
    .filter(line => line.startsWith('data:'))
    .map(line => line.slice(5).trimStart())
    .join('\n')
  if (!payload || payload === '{}') return null
  try {
    return JSON.parse(payload) as RunEvent
  } catch {
    return null
  }
}

/**
 * 通过 fetch 流读取 SSE 步骤流（EventSource 无法携带 Authorization 头）。
 * 服务端每 15s 发送一次 ping 心跳，这里会忽略非事件数据。
 */
export async function streamRunEvents(
  runId: string,
  afterSeq: number,
  onEvent: (event: RunEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const token = localStorage.getItem('jwt_token')
  const response = await fetch(`${BASE}/runs/${runId}/events?after_seq=${afterSeq}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    signal
  })
  if (!response.ok || !response.body) {
    throw new Error(`步骤流连接失败（${response.status}）`)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let boundary = buffer.indexOf('\n\n')
    while (boundary >= 0) {
      const event = parseSseBlock(buffer.slice(0, boundary))
      buffer = buffer.slice(boundary + 2)
      if (event) onEvent(event)
      boundary = buffer.indexOf('\n\n')
    }
  }
}
