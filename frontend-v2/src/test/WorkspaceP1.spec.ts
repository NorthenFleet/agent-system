import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'

vi.mock('@/api/workspace', async () => {
  const actual = await vi.importActual<typeof import('@/api/workspace')>('@/api/workspace')
  return {
    ...actual,
    listWorkspaces: vi.fn(),
    createWorkspace: vi.fn(),
    deleteWorkspace: vi.fn(),
    listTree: vi.fn(),
    readFile: vi.fn(),
    listSessions: vi.fn(),
    createSession: vi.fn(),
    listMessages: vi.fn(),
    createRun: vi.fn(),
    cancelRun: vi.fn(),
    streamRunEvents: vi.fn()
  }
})

import {
  createRun,
  createSession,
  listMessages,
  listSessions,
  parseSseBlock,
  streamRunEvents,
  type WorkspaceSession
} from '@/api/workspace'
import { useWorkspaceStore } from '@/stores/workspace'
import ChatStream from '@/views/workspace/components/ChatStream.vue'
import HistoryPanel from '@/views/workspace/components/HistoryPanel.vue'
import StepTimeline from '@/views/workspace/components/StepTimeline.vue'

const mockedListSessions = vi.mocked(listSessions)
const mockedCreateSession = vi.mocked(createSession)
const mockedCreateRun = vi.mocked(createRun)
const mockedListMessages = vi.mocked(listMessages)
const mockedStream = vi.mocked(streamRunEvents)

const session: WorkspaceSession = {
  id: 's1',
  workspace_id: 7,
  title: '会话一',
  status: 'active',
  created_at: null,
  updated_at: '2026-12-04T10:00:00+00:00'
}

beforeEach(() => {
  vi.clearAllMocks()
  mockedListSessions.mockResolvedValue([])
  mockedListMessages.mockResolvedValue([])
  mockedCreateSession.mockResolvedValue({ ...session, id: 'new-session', title: '新会话' })
  mockedCreateRun.mockResolvedValue({
    id: 'r1',
    session_id: 'new-session',
    goal: '跑测试并修复失败用例',
    status: 'running'
  })
  mockedStream.mockResolvedValue(undefined)
})

describe('StepTimeline 步骤状态', () => {
  it('渲染等待/进行中/完成/失败四种状态', () => {
    const wrapper = mount(StepTimeline, {
      props: {
        steps: [
          { key: '1', label: '等待步骤', status: 'waiting' },
          { key: '2', label: '执行步骤', status: 'running' },
          { key: '3', label: '完成步骤', status: 'done' },
          { key: '4', label: '失败步骤', status: 'failed' }
        ]
      }
    })

    expect(wrapper.find('[data-status="waiting"]').text()).toContain('等待')
    expect(wrapper.find('[data-status="running"]').text()).toContain('进行中')
    expect(wrapper.find('[data-status="done"]').text()).toContain('完成')
    expect(wrapper.find('[data-status="failed"]').text()).toContain('失败')
  })
})

describe('ChatStream 对话与步骤流', () => {
  it('发送目标后渲染用户消息、步骤与助手回复', async () => {
    mockedStream.mockImplementation(async (_runId, _afterSeq, onEvent) => {
      onEvent({ type: 'step_started', step: '读取工作区结构', seq: 1 })
      onEvent({ type: 'message', role: 'assistant', content: '模拟回复', seq: 2 })
      onEvent({ type: 'finished', status: 'succeeded', seq: 3 })
    })

    const pinia = createPinia()
    const wrapper = mount(ChatStream, {
      props: { workspaceId: 7 },
      global: { plugins: [pinia, ElementPlus] }
    })
    const store = useWorkspaceStore(pinia)

    await wrapper.find('textarea').setValue('跑测试并修复失败用例')
    const sendButton = wrapper.findAll('button').find(button => button.text().includes('发送'))
    expect(sendButton).toBeTruthy()
    await sendButton!.trigger('click')
    await flushPromises()

    expect(mockedCreateSession).toHaveBeenCalledWith(7, undefined)
    expect(mockedCreateRun).toHaveBeenCalledWith('new-session', '跑测试并修复失败用例')
    expect(wrapper.text()).toContain('跑测试并修复失败用例')
    expect(wrapper.text()).toContain('读取工作区结构')
    expect(wrapper.text()).toContain('模拟回复')
    expect(store.runStatus).toBe('succeeded')
    expect(store.messages.map(item => item.role)).toEqual(['user', 'assistant'])
  })

  it('流中断时展示失败原因', async () => {
    mockedStream.mockRejectedValue(new Error('连接被重置'))

    const pinia = createPinia()
    const wrapper = mount(ChatStream, {
      props: { workspaceId: 7 },
      global: { plugins: [pinia, ElementPlus] }
    })

    await wrapper.find('textarea').setValue('检查依赖')
    const sendButton = wrapper.findAll('button').find(button => button.text().includes('发送'))
    await sendButton!.trigger('click')
    await flushPromises()

    const store = useWorkspaceStore(pinia)
    expect(store.runStatus).toBe('failed')
    expect(wrapper.text()).toContain('连接被重置')
  })
})

describe('HistoryPanel 会话历史', () => {
  it('按工作区加载并派发选择事件', async () => {
    mockedListSessions.mockResolvedValue([session, { ...session, id: 's2', title: '会话二' }])

    const wrapper = mount(HistoryPanel, {
      props: { workspaceId: 7 },
      global: { plugins: [createPinia(), ElementPlus] }
    })
    await flushPromises()

    expect(mockedListSessions).toHaveBeenCalledWith(7)
    expect(wrapper.text()).toContain('会话一')
    expect(wrapper.text()).toContain('会话二')

    await wrapper.find('[data-session-id="s2"]').trigger('click')
    const emitted = wrapper.emitted('select')
    expect(emitted).toHaveLength(1)
    expect((emitted?.[0]?.[0] as WorkspaceSession).id).toBe('s2')
  })
})

describe('parseSseBlock', () => {
  it('解析事件数据并忽略心跳', () => {
    expect(parseSseBlock('event: message\ndata: {"type":"message","content":"x"}')).toEqual({
      type: 'message',
      content: 'x'
    })
    expect(parseSseBlock('event: ping\ndata: {}')).toBeNull()
    expect(parseSseBlock('event: broken\ndata: not-json')).toBeNull()
  })
})
