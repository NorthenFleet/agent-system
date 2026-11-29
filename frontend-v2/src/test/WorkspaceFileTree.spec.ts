import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

vi.mock('@/api/workspace', () => ({
  listTree: vi.fn()
}))

import { listTree } from '@/api/workspace'
import FileTree from '@/views/workspace/components/FileTree.vue'

const mockedListTree = vi.mocked(listTree)

function treeEntry(name: string, path: string, isDir: boolean) {
  return { name, path, is_dir: isDir, size: isDir ? null : 10, mtime: null }
}

describe('FileTree 工作区文件树', () => {
  beforeEach(() => {
    mockedListTree.mockReset()
    mockedListTree.mockImplementation(async (_workspaceId, path = '') => {
      if (path === '') {
        return {
          path: '',
          truncated: false,
          entries: [
            treeEntry('.wbsnap', '.wbsnap', true),
            treeEntry('src', 'src', true),
            treeEntry('README.md', 'README.md', false)
          ]
        }
      }
      return {
        path,
        truncated: false,
        entries: [treeEntry('main.py', 'src/main.py', false)]
      }
    })
  })

  it('首屏隐藏 .wbsnap，目录点击后惰性加载子项', async () => {
    const wrapper = mount(FileTree, { props: { workspaceId: 1 } })
    await flushPromises()

    expect(wrapper.text()).toContain('src')
    expect(wrapper.text()).toContain('README.md')
    expect(wrapper.text()).not.toContain('.wbsnap')
    expect(mockedListTree).toHaveBeenCalledTimes(1)

    await wrapper.find('[data-path="src"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('main.py')
    expect(mockedListTree).toHaveBeenCalledTimes(2)

    await wrapper.find('[data-path="src"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('main.py')

    await wrapper.find('[data-path="src"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('main.py')
    // 再次展开命中缓存，不重复请求
    expect(mockedListTree).toHaveBeenCalledTimes(2)
  })

  it('点击文件派发 select 事件', async () => {
    const wrapper = mount(FileTree, { props: { workspaceId: 1 } })
    await flushPromises()

    await wrapper.find('[data-path="README.md"]').trigger('click')
    const events = wrapper.emitted('select')
    expect(events).toHaveLength(1)
    expect((events?.[0]?.[0] as { path: string }).path).toBe('README.md')
  })

  it('切换工作区时重新加载根目录', async () => {
    const wrapper = mount(FileTree, { props: { workspaceId: 1 } })
    await flushPromises()

    await wrapper.setProps({ workspaceId: 2 })
    await flushPromises()

    expect(mockedListTree).toHaveBeenCalledTimes(2)
    expect(mockedListTree).toHaveBeenLastCalledWith(2, '')
  })
})
