import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import DeliveryDeck from '@/components/DeliveryDeck.vue'
import { defaultProject, projectMetrics } from '@/composables/useDeliveryOverview'
import type { Project } from '@/api/projects'

const alpha = {id:'alpha', name:'甲', tasks:[
  {id:'a',status:'in_progress',context:{next_follow_up_on:'2026-01-15'}},
  {id:'b',status:'blocked',context:{acceptance_due_on:'2026-01-01'}},
  {id:'c',status:'review',context:{}}
]} as unknown as Project
const beta = {id:'beta',name:'乙',tasks:[]} as unknown as Project

describe('指挥中心交付总览',()=>{
  it('keeps project scope on duplicate keys and merges confirmed follow-up fields',()=>{
    expect(defaultProject([beta,alpha])).toBe(alpha)
    const rows = [
      {project_id:'alpha',task_id:'a',mission_ids:[],next_follow_up_on:'2026-01-10'},
      {project_id:'beta',task_id:'a',mission_ids:[],next_follow_up_on:'2026-02-15'}]
    expect(projectMetrics(alpha,rows,'2026-01-10')).toEqual({follow:1,review:1,risk:1})
    expect(projectMetrics(beta,rows,'2026-01-10')).toEqual({follow:0,review:0,risk:0})
    expect(projectMetrics(alpha,[],'2026-01-10').follow).toBe(0)
  })
  it('opens the real inbox, scopes follow-up and never decides on a proposal', async()=>{
    const open = vi.fn()
    const w=mount(DeliveryDeck,{props:{
      projectsOpen:false,canProject:true,project:alpha,projects:[alpha,beta],
      metrics:{follow:1,risk:1,review:1},failed:false,summaryError:false,running:3
    },global:{provide:{'zhixing-inbox':ref({available:true,count:9,problem:false,open})},stubs:{'el-icon':true,'router-link':true}}})
    await w.get('.pending').trigger('click')
    expect(open).toHaveBeenCalledOnce()
    await w.get('[data-delivery=review]').trigger('click')
    expect(w.emitted('projects')).toEqual([['review']])
    await w.get('.running').trigger('click')
    expect(w.emitted('execute')).toEqual([[true]])
    await w.get('select').setValue('beta')
    expect(w.emitted('project')).toEqual([['beta']])
    await w.setProps({summaryError:true})
    expect(w.get('.risk b').text()).toBe('—')
    await w.setProps({canProject:false})
    expect(w.find('.risk').exists()).toBe(false)
    w.unmount()
  })
})
