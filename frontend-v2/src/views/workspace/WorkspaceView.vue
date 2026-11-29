<template>
  <div class="workspace-view">
    <header class="workspace-header">
      <WorkspaceSwitcher />
      <span v-if="store.activeWorkspace" class="workspace-path">
        {{ store.activeWorkspace.root_path }}
      </span>
    </header>

    <div class="workspace-body">
      <SidePanel
        class="workspace-side"
        :workspace-id="activeId"
        :selected-path="selectedPath"
        @select="openFile"
      />

      <main class="workspace-main">
        <div v-if="fileLoading" class="main-placeholder">读取中…</div>
        <div v-else-if="fileError" class="main-placeholder is-error">{{ fileError }}</div>
        <template v-else-if="fileContent">
          <div class="file-header">
            <span class="file-path">{{ fileContent.path }}</span>
            <span class="file-meta">{{ formatSize(fileContent.size) }} · {{ fileContent.encoding }}</span>
          </div>
          <pre class="file-content">{{ fileContent.content }}</pre>
        </template>
        <div v-else class="main-placeholder">
          <p v-if="!store.workspaces.length">还没有工作区，点击左上角「添加目录」开始。</p>
          <p v-else>从左侧文件树选择一个文件查看内容。</p>
        </div>
      </main>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { readFile, type FileContentResponse, type FileTreeEntry } from '@/api/workspace'
import { useWorkspaceStore } from '@/stores/workspace'
import SidePanel from './components/SidePanel.vue'
import WorkspaceSwitcher from './components/WorkspaceSwitcher.vue'

const route = useRoute()
const router = useRouter()
const store = useWorkspaceStore()

const fileEntry = ref<FileTreeEntry | null>(null)
const fileContent = ref<FileContentResponse | null>(null)
const fileError = ref('')
const fileLoading = ref(false)

const activeId = computed(() => store.activeId ?? 0)
const selectedPath = computed(() => fileEntry.value?.path ?? '')

function parseWorkspaceId(value: unknown): number | null {
  const raw = Array.isArray(value) ? value[0] : value
  const parsed = Number(raw)
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

async function openFile(entry: FileTreeEntry) {
  fileEntry.value = entry
  fileContent.value = null
  fileError.value = ''
  fileLoading.value = true
  try {
    fileContent.value = await readFile(activeId.value, entry.path)
  } catch (error) {
    const detail = (error as { response?: { data?: { detail?: string } } }).response?.data?.detail
    fileError.value = detail || '文件读取失败'
  } finally {
    fileLoading.value = false
  }
}

onMounted(async () => {
  try {
    await store.fetchWorkspaces()
  } catch {
    return
  }
  const requested = parseWorkspaceId(route.params.workspaceId)
  const target = requested ?? store.workspaces[0]?.id ?? null
  if (target) {
    store.selectWorkspace(target)
    if (requested !== target) {
      await router.replace({ name: 'Workspace', params: { workspaceId: String(target) } })
    }
  }
})

watch(
  () => route.params.workspaceId,
  value => {
    const workspaceId = parseWorkspaceId(value)
    if (workspaceId) store.selectWorkspace(workspaceId)
  }
)

watch(
  () => store.activeId,
  () => {
    fileEntry.value = null
    fileContent.value = null
    fileError.value = ''
  }
)
</script>

<style scoped>
.workspace-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--app-bg, #0d1117);
}

.workspace-header {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 16px;
  border-bottom: 1px solid var(--line-color, #30363d);
  background: var(--panel-bg, #161b22);
}

.workspace-path {
  color: var(--text-secondary, #8b949e);
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.workspace-body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.workspace-side {
  width: 280px;
  flex-shrink: 0;
}

.workspace-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.file-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 16px;
  border-bottom: 1px solid var(--line-color, #30363d);
  font-size: 12px;
  color: var(--text-secondary, #8b949e);
}

.file-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--text-primary, #c9d1d9);
}

.file-content {
  flex: 1;
  margin: 0;
  padding: 16px;
  overflow: auto;
  font-size: 13px;
  line-height: 1.6;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--text-primary, #c9d1d9);
  white-space: pre;
}

.main-placeholder {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary, #8b949e);
  font-size: 13px;
}

.main-placeholder.is-error {
  color: #f56c6c;
}
</style>
