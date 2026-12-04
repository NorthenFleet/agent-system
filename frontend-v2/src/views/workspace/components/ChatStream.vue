<template>
  <section class="chat-stream">
    <div ref="scrollEl" class="chat-scroll">
      <div v-if="!store.messages.length && !store.steps.length" class="chat-empty">
        <p>{{ store.activeSessionId ? '继续描述目标，或从左侧选择历史会话。' : '描述一个目标，AI 会拆解步骤并执行。' }}</p>
        <p class="chat-hint">AI 会拆解步骤并调用工具，过程实时显示在下方。</p>
      </div>

      <div
        v-for="(message, index) in store.messages"
        :key="`${message.role}-${index}`"
        class="chat-message"
        :class="message.role"
      >
        <div class="chat-bubble">{{ message.content }}</div>
      </div>

      <StepTimeline v-if="store.steps.length" :steps="store.steps" />
    </div>

    <div class="chat-composer">
      <el-input
        v-model="draft"
        type="textarea"
        :rows="2"
        resize="none"
        placeholder="描述目标，例如：跑测试并修复失败用例"
        @keydown.enter.exact.prevent="send"
      />
      <div class="composer-actions">
        <span v-if="store.runStatus !== 'idle'" class="run-status" :data-status="store.runStatus">
          {{ statusText }}
        </span>
        <el-button v-if="running" size="small" @click="stop">停止</el-button>
        <el-button type="primary" size="small" :loading="sending" @click="send">发送</el-button>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { cancelRun, createRun, streamRunEvents } from '@/api/workspace'
import { useWorkspaceStore } from '@/stores/workspace'
import StepTimeline from './StepTimeline.vue'

const props = defineProps<{ workspaceId: number }>()

const store = useWorkspaceStore()
const draft = ref('')
const sending = ref(false)
const currentRunId = ref<string | null>(null)
const scrollEl = ref<HTMLElement | null>(null)
let controller: AbortController | null = null

const running = computed(() => store.runStatus === 'running')
const statusText = computed(() => {
  const labels = {
    idle: '',
    running: '执行中',
    succeeded: '已完成',
    failed: '失败',
    cancelled: '已取消'
  }
  return labels[store.runStatus]
})

async function scrollToBottom() {
  await nextTick()
  if (scrollEl.value) scrollEl.value.scrollTop = scrollEl.value.scrollHeight
}

function isAbort(error: unknown): boolean {
  return typeof error === 'object' && error !== null && (error as { name?: string }).name === 'AbortError'
}

async function send() {
  const goal = draft.value.trim()
  if (!goal || running.value || !props.workspaceId) return

  draft.value = ''
  sending.value = true
  try {
    let sessionId = store.activeSessionId
    if (!sessionId) {
      sessionId = (await store.createChatSession(props.workspaceId)).id
    }
    store.appendMessage({ role: 'user', content: goal })
    store.beginRun()
    await scrollToBottom()

    const run = await createRun(sessionId, goal)
    currentRunId.value = run.id
    controller = new AbortController()
    await streamRunEvents(
      run.id,
      0,
      event => {
        store.handleRunEvent(event)
        void scrollToBottom()
      },
      controller.signal
    )
  } catch (error) {
    if (!isAbort(error)) {
      store.failStream(error instanceof Error ? error.message : '步骤流中断')
    }
  } finally {
    currentRunId.value = null
    sending.value = false
    controller = null
    try {
      await store.fetchSessions(props.workspaceId)
    } catch {
      // 刷新失败不影响当前对话
    }
  }
}

async function stop() {
  if (!currentRunId.value) return
  try {
    await cancelRun(currentRunId.value)
  } catch {
    // 错误提示由 API 客户端统一处理
  }
}

watch(
  () => props.workspaceId,
  () => {
    store.resetConversation()
    draft.value = ''
  }
)

onUnmounted(() => {
  controller?.abort()
})
</script>

<style scoped>
.chat-stream {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--app-bg, #0d1117);
}

.chat-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 20px;
}

.chat-empty {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  color: var(--text-secondary, #8b949e);
  font-size: 13px;
  text-align: center;
}

.chat-hint {
  font-size: 12px;
  opacity: 0.8;
}

.chat-message {
  display: flex;
  margin: 10px 0;
}

.chat-message.user {
  justify-content: flex-end;
}

.chat-bubble {
  max-width: 78%;
  padding: 9px 12px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--panel-bg, #161b22);
  border: 1px solid var(--line-color, #30363d);
  color: var(--text-primary, #c9d1d9);
}

.chat-message.user .chat-bubble {
  background: rgba(88, 166, 255, 0.14);
  border-color: rgba(88, 166, 255, 0.3);
}

.chat-composer {
  border-top: 1px solid var(--line-color, #30363d);
  padding: 10px 16px 12px;
  background: var(--panel-bg, #161b22);
}

.composer-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}

.run-status {
  margin-right: auto;
  font-size: 12px;
  color: var(--text-secondary, #8b949e);
}

.run-status[data-status='running'] {
  color: #58a6ff;
}

.run-status[data-status='succeeded'] {
  color: #3fb950;
}

.run-status[data-status='failed'] {
  color: #f85149;
}
</style>
