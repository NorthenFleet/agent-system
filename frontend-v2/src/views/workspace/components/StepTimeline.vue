<template>
  <div class="step-timeline" data-test="step-timeline">
    <div
      v-for="step in steps"
      :key="step.key"
      class="step-row"
      :class="[`is-${step.status}`, { 'has-detail': !!step.detail }]"
      :data-status="step.status"
      :data-error="step.isError ? 'true' : 'false'"
    >
      <span class="step-dot" />
      <span class="step-label">{{ step.label }}</span>
      <span class="step-status">{{ statusText(step.status) }}</span>
      <pre v-if="step.detail" class="step-detail" :class="{ 'is-error': step.isError }">{{ step.detail }}</pre>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { ChatStep, StepStatus } from '@/stores/workspace'

defineProps<{ steps: ChatStep[] }>()

const STATUS_TEXT: Record<StepStatus, string> = {
  waiting: '等待',
  running: '进行中',
  done: '完成',
  failed: '失败'
}

function statusText(status: StepStatus): string {
  return STATUS_TEXT[status]
}
</script>

<style scoped>
.step-timeline {
  margin: 12px 0 4px;
  padding: 10px 12px;
  border: 1px solid var(--line-color, #30363d);
  border-radius: 8px;
  background: var(--panel-bg, #161b22);
}

.step-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 4px 0;
  font-size: 12px;
  color: var(--text-secondary, #8b949e);
}

/* 工具结果单独占一行，排在标签与状态之后 */
.step-row.has-detail {
  align-items: flex-start;
}

.step-detail {
  flex-basis: 100%;
  margin: 2px 0 4px;
  padding: 6px 8px;
  max-height: 140px;
  overflow: auto;
  border-radius: 4px;
  background: rgba(110, 118, 129, 0.12);
  color: var(--text-secondary, #8b949e);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}

.step-detail.is-error {
  background: rgba(248, 81, 73, 0.12);
  color: #f85149;
}

.step-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #6e7681;
}

.step-label {
  color: var(--text-primary, #c9d1d9);
}

.step-status {
  margin-left: auto;
  font-size: 11px;
}

.step-row.is-running .step-dot {
  background: #58a6ff;
  animation: step-pulse 1s ease-in-out infinite;
}

.step-row.is-running .step-status {
  color: #58a6ff;
}

.step-row.is-done .step-dot {
  background: #3fb950;
}

.step-row.is-done .step-status {
  color: #3fb950;
}

.step-row.is-failed .step-dot {
  background: #f85149;
}

.step-row.is-failed .step-status {
  color: #f85149;
}

@keyframes step-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

@media (prefers-reduced-motion: reduce) {
  .step-row.is-running .step-dot {
    animation: none;
  }
}
</style>
