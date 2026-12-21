import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {enableAutoUnmount,flushPromises,mount} from '@vue/test-utils'
import {createMemoryHistory,createRouter} from 'vue-router'
import Videos from '@/views/ZhixingVideos.vue'
import Player from '@/components/ZhixingVideoPlayer.vue'

const api=vi.hoisted(()=>({get:vi.fn()}))
vi.mock('@/api/client',()=>({default:api}))
enableAutoUnmount(afterEach)
const sha='d'.repeat(64)
const item={sha256:sha,title:'交付流程',archived_at:'2026-12-20T00:00:00Z',duration_ms:62000,media_size:512,
  domains:['project','planning'],summary:'先明确依据',projects:[{id:'p',name:'示例'}],rule_count:2,active_count:1,report_count:1}
const data={items:[item],projects:[{id:'p',name:'示例',count:1}],rules:[{id:'r',title:'复核原件',state:'active'}],
  domains:[{id:'project',name:'项目',count:1},{id:'planning',name:'筹划',count:1}],total:1,status:'ready',offset:0,warnings:[]}
const stubs={ZhixingVideoCover:true,ZhixingVideoLibraryDetail:{props:['rule','sha256'],template:'<div class="test">{{sha256}} {{rule}}</div>'}}
async function setup(link=''){
  const router=createRouter({history:createMemoryHistory(),routes:['/','/zhixing-videos'].map(path=>({path,component:{render:()=>null}}))})
  await router.push('/zhixing-videos'+link)
  const w=mount(Videos,{global:{plugins:[router],stubs}})
  await flushPromises()
  return w
}
describe('视频库查询与原片',()=>{
  beforeEach(()=>{
    localStorage.setItem('jwt_token','private')
    api.get.mockResolvedValue({data})
  })
  afterEach(()=>{
    localStorage.removeItem('jwt_token')
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.resetAllMocks()
  })
  it('combines project, domain, keyword and rule without dropping an existing active filter',async()=>{
    const w=await setup()
    expect(w.get('.card').text()).toContain('01:02')
    expect(w.get('.scope').text()).toContain('示例')
    await w.get('.keywords input').setValue('交付')
    await w.get('.rule input').setValue('原件')
    await w.get('select').setValue('p')
    await w.findAll('.domains button')[2]!.trigger('click')
    await flushPromises()
    expect(api.get).toHaveBeenLastCalledWith('/api/v3/command-center/zhixing/videos',expect.objectContaining({
      params:{domain:'planning',project:'p',q:'交付',rule:'原件',offset:0,limit:30}
    }))
    expect(w.get('.test').text()).toContain('原件')
    await w.get('.clear').trigger('click')
    await flushPromises()
    expect(w.find('.clear').exists()).toBe(false)
    expect(w.get('.test').text()).toBe(sha)
  })
  it('supports a direct archive URL and never displays the wrong video',async()=>{
    const w=await setup('?video='+'e'.repeat(64))
    expect(w.text()).toContain('未找到指定视频')
    expect(w.find('.test').exists()).toBe(false)
    await w.get('.pinned button').trigger('click')
    await flushPromises()
    expect(w.get('.test').text()).toBe(sha)
  })
  it('does not let an obsolete request overwrite a newer result',async()=>{
    let complete:(value:unknown)=>void=()=>{}
    api.get.mockReturnValueOnce(new Promise(resolve=>{complete=resolve}))
    const w=await setup()
    await w.get('.search').trigger('submit')
    await flushPromises()
    complete({data:{...data,total:0,items:[]}})
    await flushPromises()
    expect(w.get('.test').text()).toBe(sha)
    localStorage.removeItem('jwt_token')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.find('.test').exists()).toBe(false)
    expect(w.text()).not.toContain(item.title)
  })
  it('denies access on a non-owner response',async()=>{
    api.get.mockRejectedValue({response:{status:403}})
    const w=await setup()
    expect(w.text()).toContain('仅图谱所有者')
    expect(w.find('.card').exists()).toBe(false)
  })
  it('passes the selected rule to the native player and keeps original downloads separate',async()=>{
    const marker={id:'r',start:4,end:7,span:'00:04–00:07',title:'复核'}
    const w=mount(Player,{props:{sha256:sha,title:item.title,mediaSize:512,durationMs:62000,markers:[marker],initialRule:'r'},
      global:{stubs:{ZhixingStreamPlayer:{props:['initialMarker'],template:'<p class="start">{{ initialMarker?.span }}</p>'}}}})
    expect(w.get('.start').text()).toBe(marker.span)
    expect(api.get).not.toHaveBeenCalled()
    expect(w.text()).toContain('下载原文件')
    await w.setProps({sha256:'a'.repeat(64),mediaSize:0})
    expect(w.find('.start').exists()).toBe(false)
    expect(w.text()).toContain('尚未取得原视频')
  })
})
