<template>
  <section class="side-panel">
    <el-tabs v-model="activeTab" class="side-tabs">
      <el-tab-pane label="文件" name="files">
        <div v-if="!workspaceId" class="side-empty">先添加一个工作区</div>
        <FileTree
          v-else
          :workspace-id="workspaceId"
          :selected-path="selectedPath"
          @select="onSelect"
        />
      </el-tab-pane>
      <el-tab-pane label="历史" name="history">
        <div v-if="!workspaceId" class="side-empty">先添加一个工作区</div>
        <HistoryPanel v-else :workspace-id="workspaceId" @select="onSelectSession" />
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import type { FileTreeEntry, WorkspaceSession } from '@/api/workspace'
import FileTree from './FileTree.vue'
import HistoryPanel from './HistoryPanel.vue'

defineProps<{
  workspaceId: number
  selectedPath?: string
}>()

const emit = defineEmits<{
  (event: 'select', entry: FileTreeEntry): void
  (event: 'select-session', session: WorkspaceSession): void
}>()

const activeTab = ref('files')

function onSelect(entry: FileTreeEntry) {
  emit('select', entry)
}

function onSelectSession(session: WorkspaceSession) {
  emit('select-session', session)
}
</script>

<style scoped>
.side-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--panel-bg, #161b22);
  border-right: 1px solid var(--line-color, #30363d);
}

.side-tabs {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 0 8px;
}

.side-tabs :deep(.el-tabs__header) {
  margin: 0 0 4px;
}

.side-tabs :deep(.el-tabs__content) {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.side-empty {
  padding: 16px 8px;
  color: var(--text-secondary, #8b949e);
  font-size: 12px;
  line-height: 1.6;
}
</style>
