<template>
  <div class="workspace-view">
    <RuntimeBanner />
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
        @select-session="selectSession"
      />

      <div class="workspace-center">
        <ChatStream :key="activeId" :workspace-id="activeId" />
      </div>

      <aside v-if="previewVisible" class="workspace-preview">
        <div class="preview-header">
          <span class="file-path">{{ previewPath }}</span>
          <span v-if="fileContent" class="file-meta">
            {{ formatSize(fileContent.size) }} · {{ fileContent.encoding }}
          </span>
          <el-button text size="small" @click="closePreview">关闭</el-button>
        </div>
        <div v-if="fileLoading" class="main-placeholder">读取中…</div>
        <div v-else-if="fileError" class="main-placeholder is-error">{{ fileError }}</div>
        <pre v-else-if="fileContent" class="file-content">{{ fileContent.content }}</pre>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  readFile,
  type FileContentResponse,
  type FileTreeEntry,
  type WorkspaceSession
} from '@/api/workspace'
import { useWorkspaceStore } from '@/stores/workspace'
import ChatStream from './components/ChatStream.vue'
import RuntimeBanner from './components/RuntimeBanner.vue'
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
const previewVisible = computed(() => fileEntry.value !== null || fileLoading.value || !!fileError.value)
const previewPath = computed(() => fileContent.value?.path || fileEntry.value?.path || '')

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

function closePreview() {
  fileEntry.value = null
  fileContent.value = null
  fileError.value = ''
  fileLoading.value = false
}

async function selectSession(session: WorkspaceSession) {
  await store.selectSession(session.id)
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

.workspace-center {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.workspace-preview {
  width: 480px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  border-left: 1px solid var(--line-color, #30363d);
  background: var(--app-bg, #0d1117);
}

.preview-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--line-color, #30363d);
  font-size: 12px;
  color: var(--text-secondary, #8b949e);
}

.file-path {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

@media (max-width: 1180px) {
  .workspace-preview {
    position: absolute;
    right: 0;
    top: 0;
    bottom: 0;
    z-index: 5;
    width: min(480px, 90vw);
    box-shadow: -8px 0 24px rgba(0, 0, 0, 0.35);
  }

  .workspace-body {
    position: relative;
  }
}
</style>
