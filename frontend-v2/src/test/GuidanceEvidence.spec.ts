import {flushPromises, mount} from '@vue/test-utils'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import GuidanceEvidence from '@/components/GuidanceEvidence.vue'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/api/client',() => ({default:{get}}))

const sample = {
  mission_id:'m',plan_version:3,current:true,project_id:'p',status:'ready',items:[{
    id:'rule-1',state:'pending',applied:false,mission_type:'software',title:'视频经验',
    content:'补齐证据',domain:'project',sources:[],reason:'来自历史记录'
  }],
  execution:{verdict:'pending',reasons:['缺证'],steps:[{id:'s',title:'验收',matched:1,proofs:2,passed:false}]}
}
describe('项目和执行的指导依据',() => {
  beforeEach(() => {get.mockReset();localStorage.setItem('jwt_token','unit-test')})
  afterEach(() => localStorage.removeItem('jwt_token'))
  it('仅按需请求同版信息，候选不能作为已应用依据',async()=>{
    get.mockResolvedValue({data:sample})
    const w = mount(GuidanceEvidence,{props:{projectId:'p',missionId:'m',planVersion:3}})
    expect(get).not.toHaveBeenCalled()
    await w.get('.trigger').trigger('click')
    await flushPromises()
    expect(get.mock.calls[0][1].params).toEqual({mission_id:'m',project_id:'p',plan_version:3})
    expect(w.text()).toContain('待确认 · 尚未生效')
    expect(w.text()).toContain('匹配 1/2 条')
    expect(w.text()).not.toContain('本版已引用')
    await w.get('.rule').trigger('click')
    expect(w.get('.detail a').attributes('href')).toContain('rule_id=rule-1')
    expect(w.text()).toContain('补齐证据')
    await w.setProps({planVersion:4})
    expect(w.text()).not.toContain('补齐证据')
    await w.get('.trigger').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('版本不匹配')
    w.unmount()
  })
  it('项目模式不冒充任务记录，切换账号即清除',async()=>{
    get.mockResolvedValue({data:{...sample,mission_id:'',plan_version:null,execution:null}})
    const w=mount(GuidanceEvidence,{props:{projectId:'p'}})
    await w.get('.trigger').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('仅展示本项目规则')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.text()).not.toContain('视频经验')
    w.unmount()
  })
})
