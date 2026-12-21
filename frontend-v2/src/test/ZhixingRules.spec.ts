import { flushPromises, mount, enableAutoUnmount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ZhixingRules from '@/views/ZhixingRules.vue'

const api = vi.hoisted(() => ({get:vi.fn(), post:vi.fn()}))
const auth = vi.hoisted(() => ({authMode:'production', user:{id:1}}))
vi.mock('@/api/client', () => ({default:api}))
vi.mock('@/stores/auth', () => ({useAuthStore:() => auth}))
enableAutoUnmount(afterEach)

const path = '/api/v3/command-center/zhixing/rules'
const rule = {
  id:'rule-a', state:'pending', title:'文稿复核', content:'根据需求逐项复核。', domain:'project',
  project_id:'p', project_name:'示例项目', mission_type:'document', revision:2, token:'snapshot-token',
  reason:'多次缺少复核', count:3, total:4, created_at:'2026-12-20T00:00:00Z',
  sources:[{mission_id:'m-1',plan_version:3,verdict:'pending',evidence_count:3,artifact_count:2}]
}
const feed = (extra = {}) => ({data:{status:'ready', revision:7, items:[rule],
  synced_at:'2026-12-20T00:00:00Z', requires_login:false, username:'fixture', ...extra}})
const network = vi.fn()
const before = {n:4, completed:3, verified:2, blocked:1, retried:2, issue:3, comparable:2, pass_count:1, sources:rule.sources}
const after = {n:5, completed:4, verified:3, blocked:1, retried:2, issue:3, comparable:4, pass_count:3,
  sources:[{...rule.sources[0],mission_id:'later',plan_version:8}]}
const impact = {
  status:'sufficient', started_at:'2026-12-21T00:00:00Z', ended_at:'', before, after, excluded:2,
  recommendation:'optimize', reason:'仍有任务未复核', proposed_content:'交付前提交复核依据。', token:'batch',
  prior_id:'', successor_id:'', change:'', focus:'缺证率'
}
const active = {...rule,state:'active',impact}
const preview = {...rule,impact:{...impact,status:'preview',recommendation:'observe',
  before:{...before,comparable:0,pass_count:0}}}
async function setup(impactMode = false) {
  const router = createRouter({history:createMemoryHistory(), routes:
    ['/zhixing-receipts','/zhixing-rules','/'].map(path => ({path,component:ZhixingRules}))})
  await router.push(impactMode ? '/zhixing-rules?view=impact' : '/zhixing-rules')
  const w = mount(ZhixingRules,{global:{plugins:[router]}})
  await flushPromises()
  return w
}

describe('知行图谱规则审核', () => {
  beforeEach(() => {
    localStorage.setItem('jwt_token','main-session')
    auth.authMode = 'production'
    api.get.mockResolvedValue(feed())
    vi.stubGlobal('fetch',network)
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.resetAllMocks()
    localStorage.removeItem('jwt_token')
  })
  it('shows video provenance instead of empty task samples and keeps review and revocation available', async () => {
    const video = {title:'交付培训',span:'00:01–00:08',quote:'逐项核验',sha256:'b'.repeat(64),
      basis:'步骤与交付清单一一对应。',check:'检查清单是否逐项签收。',project_name:'培训项目'}
    const candidate = {...rule,video,project_name:'',reason:'降低漏检风险',count:0,total:0,sources:[]}
    api.get.mockResolvedValueOnce(feed({items:[candidate]}))
    const w = await setup()
    for (const value of Object.values(video)) expect(w.get('.video-evidence').text()).toContain(value)
    expect(w.get('.video-evidence').text()).toContain(candidate.reason)
    expect(w.get('aside').text()).toContain('视频来源')
    expect(w.text()).not.toContain('0 项依据')
    expect(w.text()).not.toContain('样本 0')
    expect(w.find('.sources').exists()).toBe(false)
    await w.get('.publish').trigger('click')
    expect(w.get('.review').text()).toContain('视频原文')
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(api.post).not.toHaveBeenCalled()
    api.get.mockResolvedValueOnce(feed({revision:8,items:[{...candidate,state:'active'}]}))
    await w.get('input[type=checkbox]').setValue(true)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(w.get('.actions').text()).toContain('撤回这条规则')
    await w.get('.actions button').trigger('click')
    expect(api.post).toHaveBeenCalledTimes(1)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenLastCalledWith(path+'/rule-a/decision',
      {action:'revoke',token:rule.token,revision:8},expect.anything())
  })
  it('shows the original and exact evidence version, freezes review and posts only one explicit approval', async () => {
    const w = await setup()
    expect(w.get('.original').text()).toContain(rule.content)
    expect(w.get('.sources a').attributes('href')).toBe('/zhixing-receipts?mission_id=m-1&plan_version=3')
    expect(w.get('.sources').text()).toContain('待核验')
    expect(w.text()).not.toContain(rule.token)
    await w.get('.publish').trigger('click')
    expect(w.get('.heading button').attributes('disabled')).toBeDefined()
    expect(w.get('.tabs button').attributes('disabled')).toBeDefined()
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(api.post).not.toHaveBeenCalled()
    await w.get('input[type=checkbox]').setValue(true)
    api.get.mockResolvedValueOnce(feed({revision:8,items:[{...rule,state:'active'}]}))
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith(path+'/rule-a/decision',
      {action:'approve',token:rule.token,revision:7},expect.anything())
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(w.get('.status').text()).toContain('已生效')
    expect(network).not.toHaveBeenCalled()
  })

  it('requires a private login for each development decision and preserves the original session', async () => {
    auth.authMode = 'development'
    api.get.mockResolvedValue(feed({requires_login:true}))
    network.mockResolvedValueOnce({ok:true,json:async () => ({access_token:'one-time'})}).mockResolvedValueOnce({ok:true})
    const w = await setup()
    await w.get('.actions button').trigger('click')
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    await w.get('input[type=password]').setValue('example')
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(network).toHaveBeenCalledTimes(2)
    expect(network.mock.calls[0][0]).toBe('/api/v2/auth/login')
    expect(JSON.parse(network.mock.calls[0][1].body)).toEqual({username:'fixture',password:'example'})
    expect(network.mock.calls[1][0]).toBe(path+'/rule-a/decision')
    expect(network.mock.calls[1][1].headers.Authorization).toBe('Bearer one-time')
    expect(JSON.parse(network.mock.calls[1][1].body)).toEqual({action:'reject',token:rule.token,revision:7})
    expect(api.post).not.toHaveBeenCalled()
    expect(localStorage.getItem('jwt_token')).toBe('main-session')
    expect(w.find('.review').exists()).toBe(false)
  })

  it('stops at a failed login and never uses a development token to write', async () => {
    auth.authMode = 'development'
    api.get.mockResolvedValueOnce(feed({requires_login:true}))
    network.mockResolvedValueOnce({ok:false,status:401})
    const w = await setup()
    await w.get('.actions button').trigger('click')
    await w.get('input[type=password]').setValue('invalid')
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('核验未通过')
    expect(w.find('input[type=password]').exists()).toBe(false)
    expect(w.get('.publish').attributes('disabled')).toBeDefined()
    expect(network).toHaveBeenCalledTimes(1)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('blocks stale approvals but lets the user revoke a previously published rule', async () => {
    api.get.mockResolvedValueOnce(feed({status:'stale',items:[rule,{...rule,id:'b',state:'active'}]}))
    const w = await setup()
    expect(w.get('.publish').attributes('disabled')).toBeDefined()
    await w.findAll('.tabs button')[1].trigger('click')
    await w.get('.actions button').trigger('click')
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledWith(path+'/b/decision',{action:'revoke',token:rule.token,revision:7},expect.anything())
  })

  it.each([409,503])('reloads on %i without retrying a write or exposing error details', async status => {
    api.post.mockRejectedValueOnce({response:{status,data:'private'}})
    const w = await setup()
    await w.get('.actions button').trigger('click')
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(w.text()).not.toContain('private')
    expect(w.find('.review').exists()).toBe(false)
    if (status === 503) expect(w.get('.publish').attributes('disabled')).toBeDefined()
    else expect(w.text()).toContain('已变更')
  })

  it('clears an open review on account change and handles a forbidden response', async () => {
    const w = await setup()
    await w.get('.publish').trigger('click')
    api.get.mockRejectedValueOnce({response:{status:403,data:'private'}})
    localStorage.setItem('jwt_token','different')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.text()).toContain('无权')
    expect(w.text()).not.toContain('private')
    expect(w.find('article').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('shows only actual candidate baselines when there are no active rules', async () => {
    api.get.mockResolvedValueOnce(feed({items:[preview]}))
    const w = await setup(true)
    expect(w.get('h1').text()).toBe('规则效果')
    expect(w.text()).toContain('目前没有在用规则')
    expect(w.get('.impact').text()).toContain('尚未生效')
    expect(w.get('.impact').text()).not.toContain('启用后')
    expect(w.get('.impact').text()).not.toContain('NaN')
    expect(w.findAll('tbody tr')[4].text()).toContain('—')
    expect(w.findAll('.group')).toHaveLength(1)
    expect(w.find('.adopt').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('compares the exact cohorts with distinct denominators and links then switches to the archived version', async () => {
    const previous = {...active,id:'old',state:'revoked',
      impact:{...impact,status:'archived',recommendation:'archived',successor_id:rule.id}}
    api.get.mockResolvedValueOnce(feed({items:[preview,active,previous]}))
    const w = await setup(true)
    expect(w.get('.original').text()).toContain(active.content)
    expect(w.get('.advice').text()).toContain(impact.proposed_content)
    expect(w.get('.advice').text()).toContain(impact.reason)
    expect(w.get('.impact').text()).toContain('不能证明因果关系')
    const rows = w.findAll('tbody tr')
    expect(rows[0].findAll('td')[2].text()).toBe('+5')
    expect(rows[3].text()).toContain('缺证率')
    expect(rows[3].findAll('td')[2].text()).toBe('-15')
    expect(rows[4].findAll('td')[1].text()).toContain('3/4')
    expect(rows[4].findAll('td')[2].text()).toBe('+25')
    expect(w.findAll('.group a')[1].attributes('href')).toBe('/zhixing-receipts?mission_id=later&plan_version=8')
    await w.findAll('.tabs button')[1].trigger('click')
    expect(w.get('.lineage').text()).toContain(rule.id)
    expect(w.find('.actions').exists()).toBe(false)
  })

  it.each(['optimize','retire','dismiss'])('checks each %s decision before sending its batch token', async action => {
    const recommendation = action === 'dismiss' ? 'optimize' : action
    api.get.mockResolvedValueOnce(feed({items:[{...active,impact:{...impact,recommendation}}]}))
    const w = await setup()
    await w.findAll('.tabs button')[1].trigger('click')
    expect(w.find('.impact').exists()).toBe(true)
    const control = action === 'dismiss' ? '.dismiss' : '.adopt'
    await w.get(control).trigger('click')
    if (action === 'optimize') expect(w.get('.review').text()).toContain(impact.proposed_content)
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(api.post).not.toHaveBeenCalled()
    await w.get('input[type=checkbox]').setValue(true)
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith(path+'/rule-a/decision',{action,token:impact.token,revision:7},expect.anything())
  })

  it('disables stale suggestions and hides dismissed ones without affecting ordinary revocation', async () => {
    api.get.mockResolvedValueOnce(feed({status:'stale',items:[active]}))
    const w = await setup(true)
    expect(w.get('.adopt').attributes('disabled')).toBeDefined()
    expect(w.get('.dismiss').attributes('disabled')).toBeDefined()
    expect(w.get('.actions button').attributes('disabled')).toBeUndefined()
    api.get.mockResolvedValueOnce(feed({items:[{...active,impact:{...impact,recommendation:'dismissed'}}]}))
    await w.get('.heading button').trigger('click')
    await flushPromises()
    expect(w.get('.advice').text()).toContain('本批建议已忽略')
    expect(w.find('.adopt').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('requires owner login for a suggestion and never uses the main development session for it', async () => {
    auth.authMode = 'development'
    api.get.mockResolvedValueOnce(feed({requires_login:true,items:[active]}))
    network.mockResolvedValueOnce({ok:true,json:async () => ({access_token:'single-use'})}).mockResolvedValueOnce({ok:true})
    const w = await setup(true)
    await w.get('.adopt').trigger('click')
    await w.get('input[type=checkbox]').setValue(true)
    expect(w.get('.confirm').attributes('disabled')).toBeDefined()
    expect(network).not.toHaveBeenCalled()
    await w.get('input[type=password]').setValue('fixture-pass')
    await w.get('.confirm').trigger('click')
    await flushPromises()
    expect(network.mock.calls[1][1].headers.Authorization).toBe('Bearer single-use')
    expect(JSON.parse(network.mock.calls[1][1].body)).toEqual({action:'optimize',token:impact.token,revision:7})
    expect(localStorage.getItem('jwt_token')).toBe('main-session')
    expect(api.post).not.toHaveBeenCalled()
  })
})
