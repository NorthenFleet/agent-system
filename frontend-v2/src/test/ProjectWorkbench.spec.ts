import { mount } from '@vue/test-utils'
import { describe, it, expect } from 'vitest'
import Workbench from '@/components/ProjectWorkbench.vue'
import type { Project, ProjectTask } from '@/api/projects'
const base = { progress:0, development_points:[] }
const tasks: ProjectTask[] = [
  { ...base, id:'p', title:'知行图谱样例', status:'paused', context:{ acceptance_due_on:'2020-01-01', blocker:'等待资料' }, acceptance_criteria:['定义清晰'] },
  { ...base, id:'k', title:'科小研样例', status:'in_progress', context:{ acceptance_due_on:'2020-01-01', next_follow_up_on:'2099-01-01', planned_start_on:'2026-12-15', planned_end_on:'2026-12-22' } },
  { ...base, id:'j', title:'贾维斯样例', status:'review', context:{ goal:'只读演示' } },
  { ...base, id:'v', title:'有凭据样例', status:'accepted', context:{ accepted_on:'2026-12-20', acceptance_evidence:'回执 A' } },
  { ...base, id:'u', title:'无凭据样例', status:'accepted', context:{ accepted_on:'2026-12-20' } },
]
const project: Project = { id:'proj-b098ac3dbf', name:'OpenClaw 团队信息看板', progress:0, status:'active', tasks }
const second: Project = { ...project, id:'other', name:'另外一个项目', tasks:[{...base,id:'k',title:'另一项目的同 ID',status:'todo'}] }
const panel = () => mount(Workbench, { props:{projects:[second,project],today:'2026-12-20'},global:{stubs:{ElDrawer:{props:['modelValue'],template:'<aside v-if="modelValue"><slot/></aside>'}}} })
describe('项目管理工作台', () => {
  it('默认打开团队项目；逾期不包含暂停，仅打开当前任务详情', async () => {
    const w=panel()
    expect(w.get('[data-testid=project-choice]').element).toHaveProperty('value',project.id)
    expect(w.get('[data-testid=metric-overdue]').text()).toContain('1')
    await w.get('[data-testid=metric-overdue]').trigger('click')
    expect(w.findAll('.task-title').map(x=>x.text())).toEqual(['科小研样例'])
    await w.get('.task-title').trigger('click')
    expect(w.get('aside').text()).toContain('2020-01-01')
    expect(w.get('aside').text()).toContain('2099-01-01')
    await w.get('[data-testid=project-choice]').setValue(second.id)
    expect(w.find('aside').exists()).toBe(false)
    expect(w.findAll('.task-title').map(x=>x.text())).toEqual(['另一项目的同 ID'])
  })
  it('搜索按当前项目，清空重置', async () => {
    const w=panel()
    await w.get('[data-testid=task-search]').setValue('只读演示')
    expect(w.findAll('.task-title').map(x=>x.text())).toEqual(['贾维斯样例'])
  })
  it('周报已验收只统计本周期有回执的记录', async () => {
    const w=panel()
    await w.get('[data-testid=view-weekly]').trigger('click')
    expect(w.get('[data-testid=weekly-accepted]').text()).toContain('有凭据样例')
    expect(w.get('[data-testid=weekly-accepted]').text()).not.toContain('无凭据样例')
  })
  it('甘特不会用跟进日代替排期，无排期单列', async () => {
    const w=panel()
    await w.get('[data-testid=view-gantt]').trigger('click')
    expect(w.get('[data-testid=gantt-scheduled]').text()).toContain('科小研样例')
    expect(w.get('[data-testid=gantt-scheduled]').text()).not.toContain('贾维斯样例')
    expect(w.get('[data-testid=gantt-unscheduled]').text()).toContain('贾维斯样例')
  })
})
