import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('@/api/workspace', () => ({
  fetchRuntimeStatus: vi.fn()
}))

import { fetchRuntimeStatus } from '@/api/workspace'
import RuntimeBanner from '@/views/workspace/components/RuntimeBanner.vue'

const mockedFetch = vi.mocked(fetchRuntimeStatus)

describe('RuntimeBanner 运行时降级提示', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
  })

  it('运行时正常时不渲染任何内容（保持零噪音）', async () => {
    mockedFetch.mockResolvedValue({
      configured: 'dsh',
      active: 'dsh',
      degraded: false,
      reason: ''
    })

    const wrapper = mount(RuntimeBanner)
    await flushPromises()

    expect(wrapper.find('.runtime-banner').exists()).toBe(false)
  })

  it('降级时必须显著提示回复不是真实模型输出', async () => {
    mockedFetch.mockResolvedValue({
      configured: 'dsh',
      active: 'mock',
      degraded: true,
      reason: 'WORKSPACE_DSH_MODEL is not set'
    })

    const wrapper = mount(RuntimeBanner)
    await flushPromises()

    const banner = wrapper.find('.runtime-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.classes()).toContain('is-degraded')
    // 关键：必须点明"不是真实模型输出"，否则用户会把 mock 当真
    expect(banner.text()).toContain('不是真实模型输出')
    expect(banner.text()).toContain('dsh')
    expect(banner.text()).toContain('mock')
    // 降级原因必须可见，便于排查
    expect(banner.text()).toContain('WORKSPACE_DSH_MODEL is not set')
  })

  it('读取失败时提示状态未知，而不是假装正常', async () => {
    // fetchRuntimeStatus 吞掉异常返回 null
    mockedFetch.mockResolvedValue(null)

    const wrapper = mount(RuntimeBanner)
    await flushPromises()

    const banner = wrapper.find('.runtime-banner')
    expect(banner.exists()).toBe(true)
    expect(banner.classes()).toContain('is-unknown')
    expect(banner.text()).toContain('无法确认')
  })

  it('降级时无原因也不应崩溃', async () => {
    mockedFetch.mockResolvedValue({
      configured: 'openclaw',
      active: 'mock',
      degraded: true,
      reason: ''
    })

    const wrapper = mount(RuntimeBanner)
    await flushPromises()

    expect(wrapper.find('.runtime-banner.is-degraded').exists()).toBe(true)
  })

  it('重新检测按钮会再次请求', async () => {
    mockedFetch.mockResolvedValue({
      configured: 'dsh',
      active: 'mock',
      degraded: true,
      reason: 'x'
    })

    const wrapper = mount(RuntimeBanner)
    await flushPromises()
    expect(mockedFetch).toHaveBeenCalledTimes(1)

    await wrapper.find('.banner-retry').trigger('click')
    await flushPromises()

    expect(mockedFetch).toHaveBeenCalledTimes(2)
  })

  it('重新检测后恢复正常则横幅消失', async () => {
    mockedFetch.mockResolvedValueOnce({
      configured: 'dsh',
      active: 'mock',
      degraded: true,
      reason: 'starting'
    })
    mockedFetch.mockResolvedValueOnce({
      configured: 'dsh',
      active: 'dsh',
      degraded: false,
      reason: ''
    })

    const wrapper = mount(RuntimeBanner)
    await flushPromises()
    expect(wrapper.find('.runtime-banner').exists()).toBe(true)

    await wrapper.find('.banner-retry').trigger('click')
    await flushPromises()

    expect(wrapper.find('.runtime-banner').exists()).toBe(false)
  })
})
