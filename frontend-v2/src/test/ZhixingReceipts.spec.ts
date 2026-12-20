import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ZhixingReceipts from '@/views/ZhixingReceipts.vue'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/api/client', () => ({ default: { get } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ authMode: 'development', user: { id: 1 } }) }))

const gate = {id:'g', status:'pass', mode:'strict', accepted:true, enforced:true, blockers:[], score:100}
const receipt = {
  mission_id:'mission-a', project_id:'p', project_name:'演示', title:'编写测试报告', mission_type:'document',
  plan_version:2, current:true, status:'completed', approval_status:'approved', verdict:'verified',
  graph:{bound:true, domains:['project'], version:'2.2.1', rules_revision:5, rules:['abcdefabcdef1234']}, reasons:[], delivery:gate,
  steps:[{id:'s', title:'独立复核', status:'completed', gate, summary:'<img src="bad">',
    artifacts:[{id:'a', title:'报告', matched:true}],
    evidence:[{id:'e', artifact_id:'a', summary:'使用 /Users/private/source.txt', matched:true}]}]
}
const data = (status='ready') => ({data:{ status, synced_at:'2026-12-20T00:00:00Z', items:[
  receipt,
  {...receipt, plan_version:1, current:false, verdict:'superseded', title:'已归档', graph:{bound:false, domains:[]}},
  {...receipt, mission_id:'mission-b', project_id:'b', title:'未通过检查', verdict:'blocked', project_name:'演示乙'}
]}})
async function setup(path='/zhixing-receipts') {
  const router = createRouter({ history:createMemoryHistory(), routes:[
    {path:'/zhixing-receipts',component:ZhixingReceipts}, {path:'/',component:ZhixingReceipts},
    {path:'/zhixing-rules',component:ZhixingReceipts},
    {path:'/command-center',component:ZhixingReceipts}
  ]})
  await router.push(path)
  const w = mount(ZhixingReceipts, {global:{plugins:[router]}})
  await flushPromises()
  return w
}

describe('图谱实例与证据', () => {
  beforeEach(() => {
    localStorage.setItem('jwt_token','fixture')
    get.mockResolvedValue(data())
  })
  afterEach(() => {
    get.mockReset()
    localStorage.removeItem('jwt_token')
  })

  it('follows a mission to prior versions and renders no raw path or markup', async () => {
    const w = await setup('/zhixing-receipts?mission_id=mission-a')
    expect(w.get('article').text()).toContain('已核验')
    expect(w.get('article').text()).toContain('第 5 版图谱中的 1 条已确认项目规则')
    expect(w.get('article').text()).toContain('关联产物 1')
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).not.toContain('/Users/')
    await w.get('article select').setValue('1')
    await flushPromises()
    expect(w.get('article').text()).toContain('已替代')
    expect(w.get('article').text()).toContain('未绑定图谱')
    expect(w.get('article').text()).not.toContain('已核验')
    w.unmount()
  })

  it('filters by domain and project, and never upgrades stale records', async () => {
    get.mockResolvedValueOnce(data('stale'))
    const w = await setup('/zhixing-receipts?domain=project')
    expect(w.findAll('.row-btn')).toHaveLength(2)
    expect(w.get('article').text()).toContain('待核验')
    await w.get('.filters select').setValue('b')
    await flushPromises()
    expect(w.findAll('.row-btn')).toHaveLength(1)
    expect(w.get('article').text()).toContain('未通过')
    w.unmount()
  })

  it('clears prior records on account change and ignores late responses', async () => {
    const w = await setup()
    let resolve!: (value: ReturnType<typeof data>) => void
    get.mockReturnValueOnce(new Promise(done => { resolve = done }))
    await w.get('.sync button').trigger('click')
    localStorage.removeItem('jwt_token')
    window.dispatchEvent(new Event('auth-session-updated'))
    resolve(data())
    await flushPromises()
    expect(w.find('article').exists()).toBe(false)
    expect(w.text()).not.toContain('编写测试报告')
    expect(w.text()).toContain('重新登录')
    w.unmount()
  })

  it('rejects permissive observation gates despite a completed task', async () => {
    const response = data()
    response.data.items[0].delivery = {...gate, enforced:false, mode:'shadow'}
    get.mockResolvedValueOnce(response)
    const w = await setup()
    expect(w.get('article').text()).toContain('观察')
    expect(w.get('article').text()).toContain('待核验')
    w.unmount()
  })
})

