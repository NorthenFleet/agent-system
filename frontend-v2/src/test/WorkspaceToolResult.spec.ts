import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/api/workspace', async () => {
  const actual = await vi.importActual<typeof import('@/api/workspace')>('@/api/workspace')
  return { ...actual, streamRunEvents: vi.fn() }
})

import { useWorkspaceStore } from '@/stores/workspace'
import StepTimeline from '@/views/workspace/components/StepTimeline.vue'

/**
 * 工具结果可见性回归测试。
 *
 * 背景：store 原先完全不处理 `tool_result` 事件，导致用户只看到
 * "调用工具 read" 却看不到成功/失败与输出内容。工具执行结果被静默丢弃。
 */
describe('workspace store · tool_result 处理', () => {
  let store: ReturnType<typeof useWorkspaceStore>

  beforeEach(() => {
    setActivePinia(createPinia())
    store = useWorkspaceStore()
  })

  it('tool_call 初始应为 running，而不是一发出就标完成', () => {
    store.handleRunEvent({ type: 'tool_call', name: 'read', call_id: 'c1', seq: 1 })

    expect(store.steps).toHaveLength(1)
    expect(store.steps[0].status).toBe('running')
    expect(store.steps[0].label).toContain('read')
  })

  it('tool_result 按 call_id 找回步骤并补上结果', () => {
    store.handleRunEvent({ type: 'tool_call', name: 'read', call_id: 'c1', seq: 1 })
    store.handleRunEvent({
      type: 'tool_result',
      name: 'read',
      call_id: 'c1',
      output: 'file contents here',
      is_error: false,
      seq: 2
    })

    // 不应新增条目，而是原地更新
    expect(store.steps).toHaveLength(1)
    expect(store.steps[0].status).toBe('done')
    expect(store.steps[0].detail).toBe('file contents here')
    expect(store.steps[0].isError).toBe(false)
  })

  it('工具失败必须标记为 failed 且保留错误输出', () => {
    store.handleRunEvent({ type: 'tool_call', name: 'bash', call_id: 'c2', seq: 1 })
    store.handleRunEvent({
      type: 'tool_result',
      name: 'bash',
      call_id: 'c2',
      output: 'command not found',
      is_error: true,
      seq: 2
    })

    expect(store.steps[0].status).toBe('failed')
    expect(store.steps[0].isError).toBe(true)
    expect(store.steps[0].detail).toBe('command not found')
  })

  it('超长输出被截断，避免撑爆界面', () => {
    const long = 'x'.repeat(1000)
    store.handleRunEvent({ type: 'tool_call', name: 'read', call_id: 'c3', seq: 1 })
    store.handleRunEvent({
      type: 'tool_result',
      name: 'read',
      call_id: 'c3',
      output: long,
      is_error: false,
      seq: 2
    })

    expect(store.steps[0].detail!.length).toBeLessThanOrEqual(401)
    expect(store.steps[0].detail!.endsWith('…')).toBe(true)
  })

  it('找不到对应 tool_call 时追加独立条目，结果不能凭空消失', () => {
    store.handleRunEvent({
      type: 'tool_result',
      name: 'read',
      call_id: 'orphan',
      output: 'late result',
      is_error: false,
      seq: 5
    })

    expect(store.steps).toHaveLength(1)
    expect(store.steps[0].detail).toBe('late result')
    expect(store.steps[0].status).toBe('done')
  })

  it('无 call_id 的 tool_result 也能落地', () => {
    store.handleRunEvent({
      type: 'tool_result',
      name: 'read',
      output: 'no id result',
      is_error: false,
      seq: 7
    })

    expect(store.steps).toHaveLength(1)
    expect(store.steps[0].detail).toBe('no id result')
  })

  it('多个并发工具调用各自配对，互不串台', () => {
    store.handleRunEvent({ type: 'tool_call', name: 'read', call_id: 'a', seq: 1 })
    store.handleRunEvent({ type: 'tool_call', name: 'grep', call_id: 'b', seq: 2 })
    store.handleRunEvent({
      type: 'tool_result',
      name: 'grep',
      call_id: 'b',
      output: 'grep out',
      is_error: false,
      seq: 3
    })

    expect(store.steps).toHaveLength(2)
    const readStep = store.steps.find(s => s.label.includes('read'))!
    const grepStep = store.steps.find(s => s.label.includes('grep'))!
    // read 还没返回，应仍是 running；grep 已完成
    expect(readStep.status).toBe('running')
    expect(readStep.detail).toBeUndefined()
    expect(grepStep.status).toBe('done')
    expect(grepStep.detail).toBe('grep out')
  })

  it('完整 ReAct 序列后状态一致', () => {
    store.handleRunEvent({ type: 'step_started', step: '第 1 步', seq: 1 })
    store.handleRunEvent({ type: 'tool_call', name: 'read', call_id: 'c1', seq: 2 })
    store.handleRunEvent({
      type: 'tool_result',
      name: 'read',
      call_id: 'c1',
      output: 'ok',
      is_error: false,
      seq: 3
    })
    store.handleRunEvent({ type: 'step_finished', step: '第 1 步', seq: 4 })
    store.handleRunEvent({ type: 'message', role: 'assistant', content: 'done', seq: 5 })
    store.handleRunEvent({ type: 'finished', status: 'succeeded', seq: 6 })

    expect(store.runStatus).toBe('succeeded')
    expect(store.messages.some(m => m.content === 'done')).toBe(true)
    // 不应残留 running 步骤
    expect(store.steps.every(s => s.status !== 'running')).toBe(true)
  })
})

describe('StepTimeline · 工具结果渲染', () => {
  it('有 detail 时渲染结果内容', () => {
    const wrapper = mount(StepTimeline, {
      props: {
        steps: [
          { key: 'k1', label: '调用工具 read', status: 'done', detail: 'file content', isError: false }
        ]
      }
    })

    expect(wrapper.find('.step-detail').exists()).toBe(true)
    expect(wrapper.find('.step-detail').text()).toContain('file content')
    expect(wrapper.find('.step-row').attributes('data-error')).toBe('false')
  })

  it('工具失败时结果区带错误样式', () => {
    const wrapper = mount(StepTimeline, {
      props: {
        steps: [
          { key: 'k1', label: '调用工具 bash', status: 'failed', detail: 'boom', isError: true }
        ]
      }
    })

    expect(wrapper.find('.step-detail.is-error').exists()).toBe(true)
    expect(wrapper.find('.step-row').attributes('data-error')).toBe('true')
  })

  it('无 detail 时不渲染结果区（普通步骤保持简洁）', () => {
    const wrapper = mount(StepTimeline, {
      props: { steps: [{ key: 'k1', label: '第 1 步', status: 'running' }] }
    })

    expect(wrapper.find('.step-detail').exists()).toBe(false)
  })
})
