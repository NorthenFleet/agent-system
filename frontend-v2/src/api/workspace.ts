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

export async function listWorkspaces(): Promise<Workspace[]> {
  const { data } = await apiClient.get<Workspace[]>(`${BASE}/workspaces`)
  return data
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
