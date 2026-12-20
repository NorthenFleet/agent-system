import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import Monitoring from '../views/Monitoring.vue'

const api = vi.hoisted(() => ({ live: vi.fn(), health: vi.fn(), devices: vi.fn() }))
vi.mock('@/api/monitoring', () => ({
  getMonitoringLive: api.live, getMemorySystemHealth: api.health,
  approveMemoryRelease: vi.fn(), revokeMemoryRelease: vi.fn(),
  createMonitoringWs: () => ({ close: vi.fn() })
}))
vi.mock('@/api/openclaw', () => ({ getDevices: api.devices }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { role: 'admin' } }) }))
vi.mock('echarts', () => ({ init: () => ({ setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() }) }))
vi.mock('@/components/monitoring/ClusterMonitoringPanel.vue', async () => {
  const { defineComponent } = await import('vue')
  return { default: defineComponent({ setup(_, context) {
    context.expose({ refresh: vi.fn() })
    return () => null
  } }) }
})

const passthrough = defineComponent({ template: '<div><slot /></div>' })
const button = defineComponent({ emits: ['click'], template: '<button @click="$emit(\'click\')"><slot /></button>' })
const stubs = Object.fromEntries(['ElRow','ElCol','ElSwitch','ElProgress','ElTag','ElEmpty','ElDrawer','ElTimeline','ElTimelineItem'].map(n => [n, passthrough]))
let wrapper: ReturnType<typeof mount> | undefined
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.clearAllMocks() })

function agent(status: string, heartbeat: string | null = null) {
  return { agent_id:'optimus', agent_name:'擎天柱', status, last_heartbeat:heartbeat,
    heartbeat_age_seconds:heartbeat ? 900 : null, cpu_usage:null, memory_usage:null, current_task:null }
}

async function show(row: ReturnType<typeof agent>) {
  api.live.mockResolvedValue([row]); api.health.mockResolvedValue(null); api.devices.mockResolvedValue({ devices:[] })
  wrapper = mount(Monitoring, { global: { stubs: {...stubs, ElButton:button}, directives:{loading:{}} } })
  await flushPromises()
  return wrapper
}

describe('monitoring runtime status', () => {
  it('keeps configured agents unknown and offline count zero when no heartbeat was reported', async () => {
    const view = await show(agent('unknown'))
    expect(view.get('.agent-card .status-badge').text()).toBe('未上报')
    expect(view.get('.stat-online .stat-value').text()).toBe('0')
    expect(view.get('.stat-offline .stat-value').text()).toBe('0')
    expect(view.get('.heartbeat-section').text()).toContain('--:--:--')
  })

  it('refreshing does not invent a heartbeat or turn unknown connectivity into online', async () => {
    const row = { ...agent('unknown'), current_task:'资料核验', execution_status:'running' }
    const view = await show(row)
    await view.get('.page-actions button').trigger('click'); await flushPromises()
    expect(api.live).toHaveBeenCalledTimes(2)
    expect(view.get('.agent-card .status-badge').text()).toBe('未上报')
    expect(view.get('.task-section').text()).toContain('执行中（任务记录）')
    expect(row.last_heartbeat).toBeNull()
  })

  it('preserves observed offline connectivity and its recorded heartbeat', async () => {
    const view = await show(agent('offline', '2026-11-07T00:00:00Z'))
    expect(view.get('.stat-offline .stat-value').text()).toBe('1')
    expect(view.get('.stat-online .stat-value').text()).toBe('0')
    expect(view.get('.heartbeat-section').text()).not.toContain('--:--:--')
  })
})
