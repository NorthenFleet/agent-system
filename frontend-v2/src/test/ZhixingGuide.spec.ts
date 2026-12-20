import { flushPromises, mount } from '@vue/test-utils'
import { reactive, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { emptyMissionDraft, useMissionDraft } from '@/composables/useMissionDraft'
import { asDomain, domainTitles, missionGuidance, zhixingContext } from '@/utils/zhixing'
import ZhixingGuide from '@/components/ZhixingGuide.vue'
import AgentSpace from '@/views/AgentSpace.vue'

const api = vi.hoisted(() => ({ get: vi.fn(), create: vi.fn() }))
vi.mock('@/api/client', () => ({ default: { get: api.get } }))
vi.mock('@/api/commandCenter', () => ({
  getCommandCenterSummary: async () => ({ active: 0 }),
  createCommandCenterMission: api.create
}))
vi.mock('@/api/projects', () => ({
  getProjects: async () => ({ projects: [{ id: 'p1', name: '示例', project_type: 'document' }] })
}))
vi.mock('element-plus', () => ({ ElMessage: { error: vi.fn(), info: vi.fn(), success: vi.fn() } }))

const catalog = {
  status: 'live', version: '2.2.0', sha256: 'a'.repeat(64),
  governance: ['缺少证据时不能通过验收'],
  families: Object.entries(domainTitles).map(([id, title]) => ({
    id, title, focus: title + '定义', question: '如何核验？', boundary: '按版本核验。',
    objects: [{ name: '记录', constraint: '保留历史', permission: '由获准主体验收' }]
  })),
  modes: { document: ['project', 'planning', 'person'], software: ['software', 'project', 'planning'] }
}

describe('知行图谱任务指导', () => {
  beforeEach(() => {
    api.get.mockResolvedValue({ data: catalog })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetAllMocks()
    sessionStorage.removeItem('agent-space-draft')
    localStorage.removeItem('command-center:draft:v1:zhixing-test')
  })

  it('opens an incoming domain without changing the draft and only submits an explicit addition', async () => {
    const router = createRouter({
      history: createMemoryHistory(), routes: [{ path: '/', component: AgentSpace }]
    })
    await router.push('/?zhixing=software')
    sessionStorage.setItem('agent-space-draft', JSON.stringify({ mode: 'document', projectId: 'p1', objective: '保留原始目标' }))
    const wrapper = mount(AgentSpace, { global: { plugins: [router] } })
    await flushPromises()
    expect(api.get).toHaveBeenCalledWith('/api/v3/command-center/zhixing', { suppressErrorToast: true })
    expect(wrapper.get('textarea').element.value).toBe('保留原始目标')
    expect(wrapper.get('.guide-toggle').attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('.guide-toggle').text()).toContain('项目 · 筹划 · 人')
    expect(wrapper.get('.family-header').text()).toContain('程序定义')
    expect(api.create).not.toHaveBeenCalled()
    api.create.mockRejectedValue(new Error('模拟提交失败'))
    await wrapper.get('.submit-button').trigger('click')
    await flushPromises()
    expect(api.create.mock.calls[0][0]).not.toHaveProperty('context')
    await wrapper.get('.change-focus').trigger('click')
    await wrapper.get('.submit-button').trigger('click')
    await flushPromises()
    expect(api.create.mock.calls[1][0]).toEqual({
      title: '保留原始目标', objective: '保留原始目标', project_id: 'p1',
      mission_type: 'document', context: { zhixing_focus: 'software' }
    })
    await wrapper.get('.mode-switch button').trigger('click')
    expect(wrapper.get('.guide-toggle').text()).toContain('程序 · 项目 · 筹划')
    expect(wrapper.get('.guide-toggle').text()).not.toContain('＋')
    wrapper.unmount()
  })

  it.each([
    ['software', '程序 · 项目 · 筹划', '程序定义', false],
    ['tactics', '项目 · 筹划 · 人', '战术定义', true]
  ])('uses %s on a new task without auto-submitting', async (id, defaults, family, extra) => {
    const router = createRouter({
      history: createMemoryHistory(), routes: [{ path: '/', component: AgentSpace }]
    })
    await router.push('/?zhixing=' + id)
    const wrapper = mount(AgentSpace, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('.guide-toggle').text()).toContain(defaults)
    expect(wrapper.get('.family-header').text()).toContain(family)
    expect(wrapper.get('.guide-source a').attributes('href')).toBe('http://127.0.0.1:9116/#/ontology/' + id)
    expect(wrapper.get('.guide-source a').attributes('rel')).toContain('noreferrer')
    expect(wrapper.get('.guide-toggle').text().includes('＋')).toBe(extra)
    expect(api.create).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('shows preview failure and labels a successful retry backed by a snapshot', async () => {
    api.get.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce({ data: { ...catalog, status: 'snapshot' } })
    const wrapper = mount(ZhixingGuide, { props: { mode: 'software', modelValue: '', preview: 'person' } })
    await flushPromises()
    expect(wrapper.text()).toContain('暂不可用')
    await wrapper.get('.change-focus').trigger('click')
    await flushPromises()
    expect(wrapper.get('.guide-toggle').text()).toContain('快照')
    expect(wrapper.get('.family-header').text()).toContain('人定义')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    wrapper.unmount()
  })

  it('uses only the stored task snapshot and ignores missing records and invalid query values', () => {
    expect(asDomain('__proto__')).toBe('')
    expect(asDomain(['planning'])).toBe('')
    expect(missionGuidance(undefined)).toBeNull()
    expect(missionGuidance({ status: 'unavailable' })).toBeNull()
    const saved = { status: 'live', version: '2.1.0', domains: ['software', 'planning'], sha256: 'b'.repeat(64), content: '创建时的规则' }
    expect(missionGuidance(saved)).toMatchObject({ version: '2.1.0', labels: '程序 · 筹划', content: saved.content })
  })

  it('preserves a focus and a stable HTTP retry key across restore, and clears both after discard', () => {
    let seed = 0
    vi.stubGlobal('crypto', { getRandomValues: (bytes: Uint8Array) => bytes.fill(++seed) })
    const owner = ref('zhixing-test')
    const first = reactive(emptyMissionDraft())
    const draft = useMissionDraft(first, owner)
    first.objective = '原始目标'
    first.zhixingFocus = 'tactics'
    const key = draft.submissionKey(zhixingContext(first.zhixingFocus))
    expect(key).toMatch(/^[0-9a-f]{32}$/)
    const form = reactive(emptyMissionDraft())
    const retry = useMissionDraft(form, owner)
    retry.restore()
    expect(form.zhixingFocus).toBe('tactics')
    expect(retry.submissionKey(zhixingContext(form.zhixingFocus!))).toBe(key)
    form.zhixingFocus = 'person'
    expect(retry.submissionKey(zhixingContext(form.zhixingFocus))).not.toBe(key)
    retry.discard()
    expect(form.zhixingFocus).toBe('')
  })
})
