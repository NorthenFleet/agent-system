import { flushPromises, mount, enableAutoUnmount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ZhixingRules from '@/views/ZhixingRules.vue'

const api = vi.hoisted(() => ({get:vi.fn(),post:vi.fn()}))
const auth = vi.hoisted(() => ({authMode:'authenticated',user:{id:1}}))
vi.mock('@/api/client', () => ({default:api}))
vi.mock('@/stores/auth', () => ({useAuthStore:() => auth}))
enableAutoUnmount(afterEach)
const network = vi.fn()
const path = '/api/v3/command-center/zhixing/sync'
const time = '2026-12-20T00:00:00Z'
const changes = [
  {category:'rule',path:'项目 / 审核',before:'旧规则',after:'新规则'},
  {category:'permission',path:'项目 / 权限',before:'只读',after:'<img src="fake">'},
  {category:'info',path:'说明',before:'',after:'新描述'}
]
const response = (extra={}) => ({data:{
  status:'pending',checked_at:time,active:{version:'2.1',sha256:'old-hash'},latest:{version:'2.2',sha256:'new-hash'},
  token:'snapshot-token',requires_login:false,username:'owner',changes,
  history:[{action:'auto',from_version:'2.0',to_version:'2.1',decided_at:time,changes:[changes[2]]}],...extra
}})
async function setup(query='?view=sync') {
  const router = createRouter({history:createMemoryHistory(),routes:
    ['/zhixing-rules','/zhixing-receipts','/'].map(path => ({path,component:ZhixingRules}))})
  await router.push('/zhixing-rules'+query)
  const w = mount(ZhixingRules,{global:{plugins:[router]}})
  await flushPromises()
  return w
}

describe('知行图谱基础指导同步', () => {
  beforeEach(() => {
    auth.authMode = 'authenticated'
    localStorage.setItem('jwt_token','main')
    api.get.mockResolvedValue(response())
    vi.stubGlobal('fetch',network)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetAllMocks()
    localStorage.removeItem('jwt_token')
  })

  it('only compares the two full versions and displays history without taking action', async () => {
    const w = await setup()
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(api.get).toHaveBeenCalledWith(path,expect.anything())
    expect(w.get('.versions').text()).toContain('old-hash')
    expect(w.get('.versions').text()).toContain('new-hash')
    expect(w.findAll('article .change')).toHaveLength(3)
    expect(w.get('article').text()).toContain('权限')
    expect(w.get('.pair').text()).toContain('旧规则')
    expect(w.get('.pair').text()).toContain('新规则')
    expect(w.get('.history').text()).toContain('自动同步')
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).not.toContain('snapshot-token')
    expect(api.post).not.toHaveBeenCalled()
  })

  it.each(['approve','reject'])('requires explicit confirmation of %s and submits once for the reviewed snapshot', async action => {
    const w = await setup()
    await w.get('.'+action).trigger('click')
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(w.get('.refresh').attributes('disabled')).toBeDefined()
    expect(api.post).not.toHaveBeenCalled()
    await w.get('input[type=checkbox]').setValue(true)
    api.get.mockResolvedValueOnce(response({status:action==='approve'?'ready':'rejected'}))
    const button = w.get('.confirm')
    await Promise.all([button.trigger('click'),button.trigger('click')])
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith(path+'/decision',{action,token:'snapshot-token'},expect.anything())
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(w.find('.actions').exists()).toBe(false)
  })

  it.each(['ready','rejected','unavailable'])('does not offer decisions when %s', async status => {
    api.get.mockResolvedValueOnce(response({status,latest:null}))
    const w = await setup()
    expect(w.find('.actions').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('rechecks the owner for a single decision in development, keeping the main session', async () => {
    auth.authMode = 'development'
    api.get.mockResolvedValueOnce(response({requires_login:true}))
    network.mockResolvedValueOnce({ok:true,json:async () => ({access_token:'temporary'})}).mockResolvedValueOnce({ok:true})
    const w = await setup()
    await w.get('.approve').trigger('click')
    await w.get('input[type=checkbox]').setValue(true)
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    await w.get('input[type=password]').setValue('fixture')
    expect(network).not.toHaveBeenCalled()
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(network).toHaveBeenCalledTimes(2)
    expect(network.mock.calls[0][0]).toBe('/api/v2/auth/login')
    expect(network.mock.calls[1][0]).toBe(path+'/decision')
    expect(network.mock.calls[1][1].headers.Authorization).toBe('Bearer temporary')
    expect(JSON.parse(network.mock.calls[1][1].body)).toEqual({action:'approve',token:'snapshot-token'})
    expect(api.post).not.toHaveBeenCalled()
    expect(localStorage.getItem('jwt_token')).toBe('main')
    expect(w.get('.approve').attributes('disabled')).toBeDefined()
  })

  it('discards confirmation on version conflict without retrying the post', async () => {
    api.post.mockRejectedValueOnce({response:{status:409,data:'private'}})
    const w = await setup()
    await w.get('.approve').trigger('click')
    await w.get('input[type=checkbox]').setValue(true)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('版本已变更')
    expect(w.text()).not.toContain('private')
    expect(w.find('.review').exists()).toBe(false)
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('clears sensitive content on account change', async () => {
    const w = await setup()
    await w.get('.reject').trigger('click')
    api.get.mockRejectedValueOnce({response:{status:403}})
    localStorage.setItem('jwt_token','another')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.text()).toContain('无权')
    expect(w.find('.versions').exists()).toBe(false)
    expect(w.find('.review').exists()).toBe(false)
  })

  it.each(['','?view=impact'])('shows a pending notice in %s without a second request', async query => {
    api.get.mockResolvedValueOnce({data:{status:'ready',items:[],revision:1,guidance_pending:true}})
    const w = await setup(query)
    expect(w.get('.sync-entry').text()).toContain('新版待审核')
    expect(w.get('.sync-entry').attributes('href')).toBe('/zhixing-rules?view=sync')
    expect(api.get).toHaveBeenCalledTimes(1)
  })
})
