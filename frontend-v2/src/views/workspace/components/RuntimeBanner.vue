<template>
  <!-- 只在降级或读取失败时出现；正常运行时保持零噪音 -->
  <div v-if="status?.degraded" class="runtime-banner is-degraded" role="status">
    <span class="banner-icon" aria-hidden="true">⚠</span>
    <span class="banner-text">
      <strong>降级模式</strong>
      配置的运行时 <code>{{ status.configured }}</code> 不可用，当前由
      <code>{{ status.active }}</code> 接管，回复<strong>不是真实模型输出</strong>。
      <template v-if="status.reason">原因：{{ status.reason }}</template>
    </span>
    <button class="banner-retry" :disabled="loading" @click="reload">重新检测</button>
  </div>

  <div v-else-if="loadFailed" class="runtime-banner is-unknown" role="status">
    <span class="banner-icon" aria-hidden="true">?</span>
    <span class="banner-text">无法确认 AI 运行时状态，无法判断回复是否为真实模型输出。</span>
    <button class="banner-retry" :disabled="loading" @click="reload">重试</button>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { fetchRuntimeStatus, type RuntimeStatus } from '@/api/workspace'

const status = ref<RuntimeStatus | null>(null)
const loadFailed = ref(false)
const loading = ref(false)

async function reload() {
  loading.value = true
  try {
    const result = await fetchRuntimeStatus()
    status.value = result
    // fetchRuntimeStatus 吞掉异常返回 null，这里据此区分「读不到」与「正常」
    loadFailed.value = result === null
  } finally {
    loading.value = false
  }
}

onMounted(reload)

// 暴露给父组件，便于测试与手动刷新
defineExpose({ status, loadFailed, reload })
</script>

<style scoped>
.runtime-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  font-size: 13px;
  line-height: 1.5;
  border-bottom: 1px solid transparent;
}

.runtime-banner.is-degraded {
  background: #fff4e5;
  color: #8a4b00;
  border-bottom-color: #ffd8a8;
}

.runtime-banner.is-unknown {
  background: #f4f4f5;
  color: #5a5a5a;
  border-bottom-color: #e0e0e0;
}

.banner-icon {
  flex: none;
  font-weight: 700;
}

.banner-text {
  flex: 1;
  min-width: 0;
}

.banner-text code {
  padding: 1px 5px;
  border-radius: 3px;
  background: rgba(0, 0, 0, 0.07);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}

.banner-retry {
  flex: none;
  padding: 3px 10px;
  border: 1px solid currentColor;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font-size: 12px;
  cursor: pointer;
}

.banner-retry:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>
