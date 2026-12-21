import { defineComponent, nextTick, reactive } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import Inbox from '@/components/ZhixingInbox.vue'

const api = vi.hoisted(()=>({get:vi.fn()}))
const auth = reactive({isAdmin:true,user:{id:1},token:'owner',authMode:'authenticated'})
vi.mock('@/api/client',()=>({default:api}))
vi.mock('@/stores/auth',()=>({useAuthStore:()=>auth}))
const demo=defineComponent({props:['item'],emits:['busy','stale','done'],template:'<div class="fixture">{{ item.title }}</div>'})
const item=(letter:string,kind:string)=>({id:letter,kind,key:letter.repeat(64),token:letter.repeat(64),title:'待确认 '+letter,scope:'隐私字段',summary:'测试依据'})
const start=[item('a','sync'),item('b','candidate'),item('c','optimize'),item('d','retire')]
const feed=(items=start,warnings:string[]=[])=>({data:{items,warnings}})
const showModal=function(this:HTMLDialogElement) {this.setAttribute('open','')}
const close=function(this:HTMLDialogElement) {this.removeAttribute('open')}
let unmount:()=>void
async function setup(path='/') {
  const router=createRouter({history:createMemoryHistory(),routes:[{path:'/',component:{template:'<main/>'}}]})
  await router.push(path)
  const wrapper=mount(Inbox,{global:{plugins:[router],stubs:{ZhixingInboxDetail:demo}}})
  unmount=()=>wrapper.unmount()
  await flushPromises()
  return wrapper
}
beforeEach(()=>{
  vi.useFakeTimers({toFake:['setInterval','clearInterval','setTimeout','clearTimeout']})
  Object.assign(HTMLDialogElement.prototype,{showModal,close})
  Object.assign(auth,{isAdmin:true,user:{id:1},token:'owner'})
  localStorage.clear()
  localStorage.setItem('jwt_token','owner')
  api.get.mockResolvedValue(feed())
})
afterEach(()=>{unmount?.();vi.useRealTimers();vi.resetAllMocks();localStorage.clear()})

describe('首页待我确认',()=>{
  it('shows just the video proposals on the dedicated link, keeping other items unread',async()=>{
    const clip={...item('e','candidate'),origin:'video'}
    api.get.mockResolvedValue(feed([...start,clip]))
    const w=await setup('/?confirm=zhixing&source=video')
    expect(w.findAll('.zx-row')).toHaveLength(1)
    expect(w.get('.fixture').text()).toBe(clip.title)
    expect(JSON.parse(localStorage.getItem('zhixing-inbox:v1:1:opened')!)).toEqual([clip.key])
    await w.findAll('nav button')[2].trigger('click')
    expect(w.findAll('.zx-row')).toHaveLength(2)
    await w.findAll('nav button')[0].trigger('click')
    expect(w.findAll('.zx-row')).toHaveLength(5)
  })
  it('announces once across visits and shows only new fingerprints after the next poll',async()=>{
    const first=await setup()
    expect(first.get('.zx-alert').text()).toContain('新增 4 项')
    expect(localStorage.getItem('zhixing-inbox:v1:1:notified')).not.toContain('隐私字段')
    first.unmount()
    const second=await setup()
    expect(second.find('.zx-alert').exists()).toBe(false)
    api.get.mockResolvedValue(feed([...start,item('e','candidate')]))
    await vi.advanceTimersByTimeAsync(30000)
    await flushPromises()
    expect(second.get('.zx-alert').text()).toContain('新增 1 项')
    expect(second.get('.zx-alert').text()).not.toContain('淘汰')
    expect(api.get.mock.calls.every(c=>c[0].endsWith('/zhixing/inbox'))).toBe(true)
  })
  it('opens the home dialog, filters every kind and never selects by title',async()=>{
    const w=await setup()
    await w.get('.alert-link').trigger('click')
    await flushPromises()
    expect(w.get('dialog').attributes('open')).toBeDefined()
    expect(w.findAll('.zx-row')).toHaveLength(4)
    for (const [i,row] of start.entries()) {
      await w.findAll('nav button')[i+1].trigger('click')
      expect(w.findAll('.zx-row')).toHaveLength(1)
      expect(w.get('.fixture').text()).toBe(row.title)
    }
    await w.get('button[aria-label="关闭待我确认"]').trigger('click')
    expect(w.find('.zx-content').exists()).toBe(false)
  })
  it('freezes review during confirmation, removes exactly the handled item, and refreshes the revision',async()=>{
    const w=await setup('/?confirm=zhixing')
    const d=w.getComponent(demo)
    d.vm.$emit('busy',true)
    await nextTick()
    expect(w.get('.reload').attributes('disabled')).toBeDefined()
    expect(w.get('.zx-row').attributes('disabled')).toBeDefined()
    await vi.advanceTimersByTimeAsync(30000)
    expect(api.get).toHaveBeenCalledTimes(1)
    api.get.mockResolvedValue(feed(start.slice(1)))
    d.vm.$emit('done','已处理版本')
    await flushPromises()
    expect(w.text()).toContain('已处理版本')
    expect(w.findAll('.zx-row')).toHaveLength(3)
    expect(w.get('.fixture').text()).toBe(start[1].title)
  })
  it('withdraws a conflicted detail and never permits confirmation from it',async()=>{
    const w=await setup('/?confirm=zhixing')
    w.getComponent(demo).vm.$emit('stale')
    await nextTick()
    expect(w.text()).toContain('事项或依据已变化')
    expect(w.find('.fixture').exists()).toBe(false)
    api.get.mockResolvedValue(feed([]))
    await w.get('.reload').trigger('click')
    await flushPromises()
    expect(w.text()).toContain('当前没有待确认事项')
  })
  it('keeps usable rules visible when guidance is unavailable',async()=>{
    api.get.mockResolvedValue(feed([start[1]],['图谱检查延迟']))
    const w=await setup('/?confirm=zhixing')
    expect(w.get('[role=alert]').text()).toContain('图谱检查延迟')
    expect(w.get('.fixture').text()).toBe(start[1].title)
  })
  it('drops a late response after logout',async()=>{
    let release!:(x:unknown)=>void
    api.get.mockImplementation(()=>new Promise(r=>{release=r}))
    const w=await setup('/?confirm=zhixing')
    auth.token=''
    release(feed())
    await flushPromises()
    expect(w.text()).not.toContain('测试依据')
    expect(w.find('.zx-alert').exists()).toBe(false)
  })
  it('does not query or show owner data under another account',async()=>{
    auth.user={id:2}
    const w=await setup('/?confirm=zhixing')
    expect(api.get).not.toHaveBeenCalled()
    expect(w.text()).not.toContain('待我确认')
  })
  it('handles a failed refresh without claiming completion, then recovers',async()=>{
    api.get.mockRejectedValueOnce(new Error('offline'))
    const w=await setup('/?confirm=zhixing')
    expect(w.text()).toContain('暂时无法更新')
    expect(w.text()).not.toContain('当前没有待确认事项')
    await w.get('.reload').trigger('click')
    await flushPromises()
    expect(w.findAll('.zx-row')).toHaveLength(4)
  })
})
