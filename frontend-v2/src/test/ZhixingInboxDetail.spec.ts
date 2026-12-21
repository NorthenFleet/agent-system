import {mount,flushPromises,enableAutoUnmount} from '@vue/test-utils'
import {createMemoryHistory,createRouter} from 'vue-router'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import Detail from '@/components/ZhixingInboxDetail.vue'

const api = vi.hoisted(() => ({get:vi.fn(),post:vi.fn()}))
const auth = vi.hoisted(() => ({authMode:'authenticated',user:{id:1}}))
vi.mock('@/api/client',() => ({default:api}))
vi.mock('@/stores/auth',() => ({useAuthStore:() => auth}))
enableAutoUnmount(afterEach)
const base = '/api/v3/command-center/zhixing'
const network = vi.fn()
type Kind = 'candidate'|'sync'|'optimize'|'retire'
const owner = {requires_login:false,username:'owner'}
const sync = {...owner,status:'pending',token:'sync-token',active:{version:'2.6',sha256:'old'},
  latest:{version:'2.7',sha256:'new'},changes:[
    {category:'rule',path:'规则',before:'旧内容',after:'新内容'},
    {category:'permission',path:'权限',before:'只读',after:'<b>提交</b>'}
  ]}
const rule = {id:'r',token:'candidate-token',state:'pending',title:'原始规则',content:'逐项检查。',
  domain:'project',mission_type:'document',project_name:'示例项目',reason:'复核不足',count:3,total:6,revision:2,
  sources:[{mission_id:'m1',plan_version:4,verdict:'pending',evidence_count:1,artifact_count:1}]}
const metrics = {n:0,completed:0,verified:0,blocked:0,retried:0,comparable:0,pass_count:0,issue:0,sources:[]}
const feed = (kind:Kind) => kind === 'sync' ? sync : {...owner,status:'ready',revision:9,items:[
  kind==='candidate' ? rule : {...rule,state:'active',impact:{status:'sufficient',token:kind+'-token',
    recommendation:kind,reason:'建议依据',proposed_content:'优化后逐项复核。',before:metrics,after:metrics}}
]}
async function setup(kind:Kind,data:unknown=feed(kind),extra={}) {
  api.get.mockResolvedValueOnce({data})
  const router = createRouter({history:createMemoryHistory(),routes:[
    {path:'/',component:Detail},{path:'/zhixing-receipts',component:Detail}]})
  await router.push('/')
  const item = {key:kind,kind,id:kind==='sync'?'guidance':'r',token:kind+'-token',title:'事项',summary:'摘要',scope:'项目',...extra}
  const w = mount(Detail,{props:{item},global:{plugins:[router]}})
  await flushPromises()
  return w
}

describe('首页待确认详情',() => {
  beforeEach(() => {
    localStorage.setItem('jwt_token','main')
    auth.authMode = 'authenticated'
    vi.stubGlobal('fetch',network)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetAllMocks()
    localStorage.removeItem('jwt_token')
  })
  it('reviews a video candidate as a clip and keeps approval bound to its original token',async()=>{
    const video = {title:'项目交付培训',span:'01:15–01:30',quote:'<b>核对</b>版本',sha256:'a'.repeat(64),
      basis:'画面中展示版本核对步骤。',check:'抽查后续交付清单。',project_name:'培训项目'}
    const candidate = {...rule,video,sources:[],count:0,total:0,project_name:'',reason:'减少版本混用'}
    const w = await setup('candidate',{...owner,status:'ready',revision:11,items:[candidate]})
    const evidence = w.get('.video-evidence')
    for (const value of Object.values(video)) expect(evidence.text()).toContain(value)
    expect(evidence.text()).toContain(candidate.reason)
    expect(evidence.find('b').exists()).toBe(false)
    expect(w.text()).not.toContain('0/0')
    expect(w.find('.sources').exists()).toBe(false)
    await w.get('.primary').trigger('click')
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(api.post).not.toHaveBeenCalled()
    await w.get('input[type=checkbox]').setValue(true)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith(base+'/rules/r/decision',
      {action:'approve',token:rule.token,revision:11},expect.anything())
  })
  it('keeps the comparison and proposed revision visible alongside the original video',async()=>{
    const model = feed('optimize')
    if (!('items' in model)) throw new Error('missing fixture')
    const video={title:'周报',span:'00:03',quote:'下周计划',sha256:'c'.repeat(64),basis:'跟踪',check:'复核',project_name:'示例项目'}
    const w=await setup('optimize',{...model,items:[{...model.items[0],video,sources:[],count:0,total:0}]})
    expect(w.get('.video-evidence').text()).toContain(video.quote)
    expect(w.get('.impact').text()).toContain('优化后逐项复核。')
    expect(api.post).not.toHaveBeenCalled()
  })
  it('groups long version differences without dropping values or hiding permission headings',async()=>{
    const changes=Array.from({length:50},(_,i)=>({category:i%2?'rule':'permission',path:'项目 · 条目 '+i,before:'原文 '+i,after:'改动 '+i}))
    const w=await setup('sync',{...sync,changes})
    expect(w.findAll('.bundle')).toHaveLength(2)
    expect(w.get('.bundle summary').text()).toContain('权限')
    expect(w.findAll('.change')).toHaveLength(50)
    expect(w.text()).toContain('改动 49')
    expect(api.post).not.toHaveBeenCalled()
  })
  it('checks both sync versions, escapes differences and never submits on cancel',async () => {
    const w = await setup('sync')
    expect(w.get('.versions').text()).toContain('2.7')
    expect(w.findAll('.change')).toHaveLength(2)
    expect(w.get('.change').text()).toContain('旧内容')
    expect(w.get('.change').text()).toContain('新内容')
    expect(w.find('.change b').exists()).toBe(false)
    await w.get('.primary').trigger('click')
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    await w.get('.cancel').trigger('click')
    expect(w.emitted('busy')).toEqual([[true],[false]])
    expect(api.post).not.toHaveBeenCalled()
  })
  it.each([
    ['sync','approve'],['sync','reject'],['candidate','approve'],['candidate','reject'],
    ['optimize','optimize'],['retire','retire'],['optimize','dismiss']
  ] as const)('confirms %s / %s exactly once',async (kind,action) => {
    const w = await setup(kind)
    if (kind !== 'sync') {
      expect(w.get('.original').text()).toContain(rule.content)
      expect(w.get('.receipts a').attributes('href')).toBe('/zhixing-receipts?mission_id=m1&plan_version=4')
    }
    if (kind==='optimize') expect(w.text()).toContain('优化后逐项复核。')
    await w.get(action==='dismiss'||action==='reject'?'.secondary':'.primary').trigger('click')
    expect(api.post).not.toHaveBeenCalled()
    await w.get('input[type=checkbox]').setValue(true)
    const button = w.get('.confirm')
    await Promise.all([button.trigger('click'),button.trigger('click')])
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith(base+(kind==='sync'?'/sync':'/rules/r')+'/decision',
      {action,token:kind+'-token',...(kind==='sync'?{}:{revision:9})},expect.anything())
    expect(w.emitted('done')).toHaveLength(1)
    expect(w.emitted('busy')).toEqual([[true],[false]])
  })
  it.each(['sync','candidate','retire','optimize'] as const)('discards %s when the token changes',async kind => {
    const w = await setup(kind,feed(kind),{token:'expired'})
    expect(w.emitted('stale')).toHaveLength(1)
    expect(w.find('.actions').exists()).toBe(false)
    expect(w.text()).not.toContain(rule.content)
  })
  it('does not substitute a different recommendation or rule',async () => {
    const a = await setup('retire',feed('optimize'),{token:'optimize-token'})
    const b = await setup('candidate',feed('candidate'),{id:'other'})
    expect(a.emitted('stale')).toHaveLength(1)
    expect(b.emitted('stale')).toHaveLength(1)
  })
  it('requires temporary authentication without replacing the original session',async () => {
    auth.authMode = 'development'
    network.mockResolvedValueOnce({ok:true,json:async () => ({access_token:'temporary'})}).mockResolvedValueOnce({ok:true})
    const w = await setup('sync',{...sync,requires_login:true})
    await w.get('.primary').trigger('click')
    await w.get('input[type=checkbox]').setValue(true)
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    await w.get('input[type=password]').setValue('example')
    expect(network).not.toHaveBeenCalled()
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(network.mock.calls[0][0]).toBe('/api/v2/auth/login')
    expect(network.mock.calls[1][1].headers.Authorization).toBe('Bearer temporary')
    expect(localStorage.getItem('jwt_token')).toBe('main')
    expect(api.post).not.toHaveBeenCalled()
    expect(w.emitted('done')).toHaveLength(1)
  })
  it('releases the panel on conflict without retrying or displaying server details',async () => {
    api.post.mockRejectedValueOnce({response:{status:409,data:'private'}})
    const w = await setup('candidate')
    await w.get('.primary').trigger('click')
    await w.get('input[type=checkbox]').setValue(true)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(w.emitted('stale')).toHaveLength(1)
    expect(w.emitted('busy')).toEqual([[true],[false]])
    expect(w.text()).not.toContain('private')
    expect(api.post).toHaveBeenCalledTimes(1)
  })
  it('clears pending details on session changes',async () => {
    const w = await setup('candidate')
    await w.get('.primary').trigger('click')
    localStorage.setItem('jwt_token','another')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.emitted('stale')).toHaveLength(1)
    expect(w.find('.original').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })
})
