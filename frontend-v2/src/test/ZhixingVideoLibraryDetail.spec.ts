import {h} from 'vue'
import {enableAutoUnmount,flushPromises,mount} from '@vue/test-utils'
import {createMemoryHistory,createRouter} from 'vue-router'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import Detail from '@/components/ZhixingVideoLibraryDetail.vue'

const api = vi.hoisted(() => ({get:vi.fn(),post:vi.fn()}))
vi.mock('@/api/client',() => ({default:api}))
vi.mock('@/components/ZhixingVideoPlayer.vue',() => ({default:{
  name:'ZhixingVideoPlayer',props:['sha256','mediaSize','durationMs','title','markers','initialRule'],
  emits:['select-rule'],
  render:() => h('div',{class:'player-stub'})
}}))
enableAutoUnmount(afterEach)

const sha = 'a'.repeat(64)
const timestamp = '2026-12-20T00:00:00Z'
const video = {title:'团队交付培训',sha256:sha,span:'01:04–01:12',quote:'逐项核对',basis:'复核流程',check:'检查清单',project_name:'项目甲'}
const empty = {n:0,completed:0,verified:0,retried:0,blocked:0,issue:0,comparable:0,pass_count:0,sources:[]}
const source = {mission_id:'mission-a',plan_version:2,verdict:'verified',evidence_count:2,artifact_count:1}
const preview = {status:'preview',recommendation:'observe',reason:'观察后续任务',started_at:'',ended_at:'',
  excluded:0,prior_id:'',successor_id:'',focus:'缺证率',change:'',proposed_content:'',before:empty,after:empty}
const impact = {...preview,status:'sufficient',recommendation:'keep',started_at:timestamp,started_revision:3,
  before:{...empty,n:4,completed:3,comparable:2,pass_count:1,sources:[source]},
  after:{...empty,n:4,completed:4,comparable:4,pass_count:3,sources:[{...source,mission_id:'mission-b',plan_version:4}]}}
const pending = {id:'pending',title:'候选项目清单',state:'pending',content:'列明责任人。',domain:'project',project_name:'项目甲',
  project_id:'p1',mission_type:'document',revision:0,video,reason:'补充复核依据',impact:preview}
const active = {...pending,id:'active',title:'按计划核验',state:'active',content:'检查 QA 复核记录。',revision:3,impact}
const revoked = {...active,id:'revoked',title:'历史验收规则',state:'revoked',revision:4,
  impact:{...impact,status:'archived',ended_at:timestamp,recommendation:'archived'}}
const archive = {
  sha256:sha,title:video.title,archived_at:timestamp,duration_ms:90000,media_size:1234567,
  domains:['project'],projects:[{id:'p1',name:'项目甲'}],summary:'核对项目',status:'ready',
  rule_count:3,active_count:1,report_count:2,rules:[pending,active,revoked],
  reports:[{id:'new',content:[
    '# 最新分析','','## 项目核对','','| 建议 | 验证 |','| --- | --- |','| 记录 | **核验** |','',
    '<script>alert(1)</script>','<img src="https://external.invalid/image" onerror="alert(1)">',
    '[外部链接](https://external.invalid)','![外部图片](https://external.invalid/image)'
  ].join('\n')},{id:'old',content:'# 早期版本'}]
}
async function setup(rule = '') {
  const router = createRouter({history:createMemoryHistory(),routes:
    ['/','/zhixing-receipts'].map(path => ({path,component:{render:() => null}}))})
  await router.push('/')
  const w = mount(Detail,{props:{sha256:sha,rule},global:{plugins:[router]}})
  await flushPromises()
  return w
}

describe('视频知识库详情',() => {
  beforeEach(() => {
    localStorage.setItem('jwt_token','session')
    api.get.mockResolvedValue({data:archive})
  })
  afterEach(() => {
    localStorage.removeItem('jwt_token')
    vi.resetAllMocks()
  })

  it('opens the latest safe report and changes versions without reloading the video',async () => {
    const w = await setup()
    expect(api.get).toHaveBeenCalledWith('/api/v3/command-center/zhixing/videos/'+sha,
      expect.objectContaining({suppressErrorToast:true,signal:expect.anything()}))
    expect(w.get('.heading').text()).toContain(video.title)
    expect(w.get('.markdown h1').text()).toBe('最新分析')
    expect(w.get('.markdown table td strong').text()).toBe('核验')
    expect(w.get('.markdown').find('a,img,script,iframe,[src],[href],[onerror]').exists()).toBe(false)
    expect(w.get('.chapters').text()).toContain('项目核对')
    expect(w.find('.player-stub').exists()).toBe(false)
    await w.get('select[aria-label="选择分析版本"]').setValue('old')
    expect(w.get('.markdown h1').text()).toBe('早期版本')
    expect(api.get).toHaveBeenCalledTimes(1)
  })

  it('mounts the original player only in its tab and switches to the selected clip on rule search',async () => {
    const w = await setup()
    await w.get('[data-view="video"]').trigger('click')
    expect(w.getComponent({name:'ZhixingVideoPlayer'}).props()).toMatchObject({
      sha256:sha,title:video.title,mediaSize:archive.media_size,durationMs:archive.duration_ms
    })
    await w.setProps({rule:'  ｑＡ  '})
    expect(w.find('.player-stub').exists()).toBe(false)
    expect(w.get('article h3').text()).toBe(active.title)
    expect(w.get('.play-clip').text()).toBe('播放片段')
    expect(w.get('.video-evidence').text()).toContain(video.quote)
    await w.setProps({rule:'revoked'})
    expect(w.get('article h3').text()).toBe(revoked.title)
    expect(api.get).toHaveBeenCalledTimes(1)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('links to the inbox and never treats a pending candidate as an observed result',async () => {
    const w = await setup('候选项目')
    expect(w.get('.rule-meta a').attributes('href')).toBe('/?confirm=zhixing&source=video')
    await w.get('[data-view="impact"]').trigger('click')
    expect(w.get('article').text()).toContain('规则尚未生效')
    expect(w.get('article').text()).not.toContain('0%')
    expect(w.find('.impact').exists()).toBe(false)
    expect(w.find('.confirm').exists()).toBe(false)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('opens the selected marker from rules or results, scrolls to the player and clears jumps on manual viewing',async () => {
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype,'scrollIntoView')
    const scroll = vi.fn()
    Object.defineProperty(HTMLElement.prototype,'scrollIntoView',{configurable:true,value:scroll})
    try {
      const w = await setup('pending')
      expect(w.get('.jump-original').text()).toContain('跳到原片 ' + video.span)
      await w.get('.jump-original').trigger('click')
      await flushPromises()
      const player = w.getComponent({name:'ZhixingVideoPlayer'})
      expect(player.props('initialRule')).toBe(pending.id)
      expect((w.get('.original').element as HTMLElement).style.scrollMarginBlockStart).toBe('48px')
      expect(scroll).toHaveBeenCalledWith(expect.objectContaining({block:'start'}))
      player.vm.$emit('select-rule', active.id)
      await w.get('[data-view="impact"]').trigger('click')
      expect(w.get('article h3').text()).toBe(active.title)
      await w.get('.jump-original').trigger('click')
      expect(w.getComponent({name:'ZhixingVideoPlayer'}).props('initialRule')).toBe(active.id)
      await w.get('[data-view="report"]').trigger('click')
      await w.get('[data-view="video"]').trigger('click')
      expect(w.getComponent({name:'ZhixingVideoPlayer'}).props('initialRule')).toBe('')
      expect(api.get).toHaveBeenCalledTimes(1)
      expect(api.post).not.toHaveBeenCalled()
    } finally {
      if (original) Object.defineProperty(HTMLElement.prototype,'scrollIntoView',original)
      else Reflect.deleteProperty(HTMLElement.prototype,'scrollIntoView')
    }
  })

  it('sorts all matching intervals, preserving rules with identical bounds and ignoring foreign or invalid times',async () => {
    const first = {...active,video:{...video,span:'00:01.050-00:02'}}
    const wrongVideo = {...pending,id:'foreign',video:{...video,sha256:'b'.repeat(64)}}
    const tooLong = {...active,id:'overrun',video:{...video,span:'00:07-01:30.101'}}
    api.get.mockResolvedValueOnce({data:{...archive,rules:[pending,wrongVideo,revoked,tooLong,first]}})
    const w = await setup('foreign')
    expect(w.find('.jump-original').exists()).toBe(false)
    await w.setProps({rule:'overrun'})
    expect(w.find('.jump-original').exists()).toBe(false)
    await w.setProps({rule:'revoked'})
    await w.get('.jump-original').trigger('click')
    const props = w.getComponent({name:'ZhixingVideoPlayer'}).props()
    expect(props.initialRule).toBe('revoked')
    expect(props.markers).toEqual([
      {id:first.id,title:first.title,span:first.video.span,start:1.05,end:2},
      {id:pending.id,title:pending.title,span:video.span,start:64,end:72},
      {id:revoked.id,title:revoked.title,span:video.span,start:64,end:72}
    ])
  })

  it('does not offer a jump without the original video, keeping the evidence available',async () => {
    api.get.mockResolvedValueOnce({data:{...archive,media_size:0}})
    const w = await setup('active')
    expect(w.find('.jump-original').exists()).toBe(false)
    expect(w.get('.video-evidence').text()).toContain(video.quote)
    await w.get('[data-view="video"]').trigger('click')
    expect(w.getComponent({name:'ZhixingVideoPlayer'}).props('markers')).toEqual([])
  })

  it('preserves the rule selection, receipt versions, denominators and archived comparisons',async () => {
    const w = await setup('active')
    await w.get('.compare').trigger('click')
    expect(w.get('article h3').text()).toBe(active.title)
    expect(w.get('.impact').text()).toContain('强制验收通过率')
    expect(w.get('.impact').text()).toContain('3/4')
    expect(w.get('.impact').text()).toContain('+25')
    expect(w.findAll('.group a').map(link => link.attributes('href'))).toEqual([
      '/zhixing-receipts?mission_id=mission-a&plan_version=2',
      '/zhixing-receipts?mission_id=mission-b&plan_version=4'
    ])
    const historical = w.findAll('.rule-row').find(row => row.text().includes(revoked.title))
    expect(historical).toBeDefined()
    await historical!.trigger('click')
    expect(w.get('.rule-meta').text()).toContain('已撤回')
    expect(w.get('.impact').text()).toContain('历史版本')
    expect(w.get('.rule-meta').text()).toContain('V3')
    expect(w.find('.rule-meta a').exists()).toBe(false)
  })

  it('distinguishes incomplete data from an empty rule history',async () => {
    api.get.mockResolvedValueOnce({data:{...archive,status:'partial',rules:[],rule_count:0,active_count:0}})
    const w = await setup()
    await w.get('[data-view="rules"]').trigger('click')
    expect(w.get('.warning').text()).toContain('可能不完整')
    expect(w.text()).not.toContain('尚未关联')
    await w.get('[data-view="report"]').trigger('click')
    expect(w.get('.markdown h1').text()).toBe('最新分析')
  })

  it('aborts on selection changes, ignores late responses and clears account-specific data',async () => {
    let finish!:(value:{data:typeof archive}) => void
    api.get.mockImplementationOnce(() => new Promise(resolve => {finish = resolve}))
    const w = await setup()
    const signal = api.get.mock.calls[0]![1].signal
    const next = 'b'.repeat(64)
    api.get.mockResolvedValueOnce({data:{...archive,sha256:next,title:'第二段视频'}})
    await w.setProps({sha256:next})
    await flushPromises()
    finish({data:archive})
    await flushPromises()
    expect(signal.aborted).toBe(true)
    expect(w.get('.heading h2').text()).toBe('第二段视频')
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(w.find('.markdown').exists()).toBe(false)
    expect(w.text()).not.toContain('第二段视频')
  })

  it('rejects mismatched archives and never exposes raw response errors',async () => {
    api.get.mockResolvedValueOnce({data:{...archive,sha256:'wrong'}})
    const w = await setup()
    expect(w.find('.markdown').exists()).toBe(false)
    api.get.mockRejectedValueOnce({response:{status:403,data:'private error text'}})
    await w.get('.reload').trigger('click')
    await flushPromises()
    expect(w.get('[role=alert]').text()).toContain('无权')
    expect(w.text()).not.toContain('private error text')
  })
})
