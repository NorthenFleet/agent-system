import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Project } from '@/api/projects'
import Workbench from '@/components/ProjectWorkbench.vue'
import { monday, shift } from '@/components/projectDelivery'

const api = vi.hoisted(()=>({ get:vi.fn(), put:vi.fn(), post:vi.fn() }))
vi.mock('@/api/client',()=>({ default:api }))
vi.mock('@/components/GuidanceEvidence.vue',()=>({default:{
  props:['projectId','missionId','planVersion'],
  template:'<div data-testid="guidance">{{ projectId }}/{{ missionId }}/v{{ planVersion }}</div>'
}}))
const projects:Project[] = [{
  id:'p',name:'项目 A',status:'active',progress:0,tasks:[
    {id:'a',title:'受阻任务',status:'blocked',progress:10,assignee_agent:'执行智能体',development_points:[],context:{deadline:'2026-12-18'}},
    {id:'b',title:'复验事项',status:'review',progress:100,development_points:[]}
  ]
}]
const mission={mission_id:'m',plan_version:3,agent:'执行智能体',title:'联调',status:'active',step:'等待输入'}
const row={start_on:'',end_on:'',baseline_start_on:'',baseline_end_on:'',forecast_start_on:'',forecast_end_on:'',
  actual_on:'',depends_on:[],affects:[],missions:[],revisions:[],owner:'',blocker:'',next:'',next_follow_up_on:''}
function report(){
  return { can_edit:true,missions:[mission],actions:[],tasks:{
    a:{...row,missions:[mission],next_follow_up_on:'2026-12-20',owner:'项目经理'},b:{...row,depends_on:['a']}
  },weekly:{week_start:'2026-12-14',week_end:'2026-12-20',planned:[],planned_accepted:[],added:['a'],carryover:[],
    missing_evidence:[],accepted:[],rate:null,captured_at:'',baseline_kind:'missing'}}
}
function mountBoard() {
  return mount(Workbench,{props:{projects,embedded:true,initialProject:'p',today:'2026-12-20'},global:{
    stubs:{ElDrawer:{props:['modelValue'],template:'<aside v-if="modelValue"><slot/></aside>'}}
  }})
}
beforeEach(()=>{api.get.mockReset().mockResolvedValue({data:report()});api.put.mockReset().mockResolvedValue({data:{}})})
describe('项目交付与复验',()=>{
  it('每周以北京时间周一为起点，跨年时保持七天',()=>{
    expect(monday('2027-01-01')).toBe('2026-12-28')
    expect(shift('2026-12-28',6)).toBe('2027-01-03')
  })
  it('负责人和执行方分别显示，筛选、跨视图选中和来源版本正确',async()=>{
    const w=mountBoard()
    await flushPromises()
    expect(w.get('.task-list').text()).toContain('项目经理')
    expect(w.get('.task-list').text()).toContain('执行智能体')
    await w.get('[data-testid=metric-incomplete]').trigger('click')
    expect(w.findAll('.task-title').map(x=>x.text())).toEqual(['复验事项'])
    await w.setProps({initialFilter:'risk'})
    expect(w.findAll('.task-title').map(x=>x.text())).toEqual(['受阻任务'])
    await w.get('.task-title').trigger('click')
    expect(w.get('[data-testid=guidance]').text()).toBe('p/m/v3')
    expect(w.get('aside a').attributes('href')).toContain('mission_id=m&project_id=p&task_id=a')
    await w.get('[data-testid=view-weekly]').trigger('click')
    expect(w.get('.selected-line').text()).toContain('受阻任务')
    expect(w.get('.totals').text()).toContain('无法计算')
    await w.get('[data-testid=view-gantt]').trigger('click')
    expect(w.get('.timeline').text()).toContain('已过截止日 2 天')
    expect(w.find('[data-testid=gantt-scheduled] .track').exists()).toBe(false)
    expect(api.put).not.toHaveBeenCalled()
    w.unmount()
  })
  it('只保存实际修改的字段，成功后重读项目交付记录', async()=>{
    const w=mountBoard()
    await flushPromises()
    await w.get('.task-title').trigger('click')
    await w.get('.record .action').trigger('click')
    await w.get('.record input').setValue('复验负责人')
    await w.get('.record form').trigger('submit')
    await flushPromises()
    expect(api.put).toHaveBeenCalledWith('/api/v3/projects/p/delivery/tasks/a',{owner:'复验负责人'},expect.anything())
    expect(api.get).toHaveBeenCalledTimes(2)
    expect(w.emitted('delivery-change')).toEqual([['p']])
    w.unmount()
  })
  it('只读账号无法打开排期编辑或新增复盘表单', async()=>{
    api.get.mockResolvedValue({data:{...report(),can_edit:false}})
    const w=mountBoard()
    await flushPromises()
    await w.get('.task-title').trigger('click')
    expect(w.find('.record').exists()).toBe(false)
    await w.get('[data-testid=view-weekly]').trigger('click')
    expect(w.find('.review-box button').exists()).toBe(false)
    w.unmount()
  })
})
