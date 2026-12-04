<template>
  <div class="history-panel">
    <div v-if="!store.sessions.length" class="history-empty">暂无会话，发送第一条目标后自动创建。</div>
    <button
      v-for="session in store.sessions"
      :key="session.id"
      type="button"
      class="history-item"
      :class="{ 'is-active': session.id === store.activeSessionId }"
      :data-session-id="session.id"
      @click="emit('select', session)"
    >
      <span class="history-title">{{ session.title }}</span>
      <span class="history-meta">{{ formatTime(session.updated_at) }}</span>
    </button>
  </div>
</template>

<script setup lang="ts">
import { onMounted, watch } from 'vue'
import type { WorkspaceSession } from '@/api/workspace'
import { useWorkspaceStore } from '@/stores/workspace'

const props = defineProps<{ workspaceId: number }>()

const emit = defineEmits<{
  (event: 'select', session: WorkspaceSession): void
}>()

const store = useWorkspaceStore()

async function reload() {
  if (!props.workspaceId) return
  try {
    await store.fetchSessions(props.workspaceId)
  } catch {
    // 错误提示由 API 客户端统一处理
  }
}

onMounted(reload)
watch(() => props.workspaceId, reload)

function formatTime(value: string | null): string {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '' : parsed.toLocaleString()
}
</script>

<style scoped>
.history-panel {
  padding: 4px 0;
}

.history-empty {
  padding: 16px 8px;
  color: var(--text-secondary, #8b949e);
  font-size: 12px;
  line-height: 1.6;
}

.history-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 8px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--text-primary, #c9d1d9);
  text-align: left;
  cursor: pointer;
}

.history-item:hover {
  background: var(--view-color-soft, rgba(88, 166, 255, 0.08));
}

.history-item.is-active {
  background: var(--view-color-panel, rgba(88, 166, 255, 0.14));
}

.history-title {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-meta {
  font-size: 11px;
  color: var(--text-secondary, #8b949e);
}
</style>
