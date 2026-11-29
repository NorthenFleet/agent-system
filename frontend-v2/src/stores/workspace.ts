import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  createWorkspace as apiCreateWorkspace,
  deleteWorkspace as apiDeleteWorkspace,
  listWorkspaces as apiListWorkspaces,
  type Workspace
} from '@/api/workspace'

export const useWorkspaceStore = defineStore('workspace', () => {
  const workspaces = ref<Workspace[]>([])
  const activeId = ref<number | null>(null)
  const loading = ref(false)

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
    activeId.value = workspaceId
  }

  async function addWorkspace(name: string, rootPath: string): Promise<Workspace> {
    const created = await apiCreateWorkspace({ name, root_path: rootPath })
    workspaces.value = [created, ...workspaces.value]
    activeId.value = created.id
    return created
  }

  async function removeWorkspace(workspaceId: number) {
    await apiDeleteWorkspace(workspaceId)
    workspaces.value = workspaces.value.filter(item => item.id !== workspaceId)
    if (activeId.value === workspaceId) {
      activeId.value = workspaces.value[0]?.id ?? null
    }
  }

  return {
    workspaces,
    activeId,
    activeWorkspace,
    loading,
    fetchWorkspaces,
    selectWorkspace,
    addWorkspace,
    removeWorkspace
  }
})
