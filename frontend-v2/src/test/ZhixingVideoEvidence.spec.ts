import {h} from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Evidence from '@/components/ZhixingVideoEvidence.vue'

const {get,released} = vi.hoisted(() => ({get:vi.fn(), released:vi.fn()}))
vi.mock('@/api/client', () => ({default:{get}}))
vi.mock('@/components/ZhixingStreamPlayer.vue', () => ({default:{
  name:'ZhixingStreamPlayer',
  props:{sha256:String,title:String,clipRuleId:String,durationMs:Number,initialMarker:Object,autoplay:Boolean},
  render:() => h('div',{class:'stream-stub'}),
  unmounted:released
}}))

const video = {
  title:'培训视频', span:'01:00–01:12', sha256:'a'.repeat(64), quote:'核对交付物',
  basis:'演示复核', check:'检查清单', project_name:'项目甲'
}
const metadata = {
  title:video.title, span:video.span, sha256:video.sha256, playable:true, duration_ms:90000,
  clip_duration_ms:12000, archived_at:'2026-12-20T00:00:00Z',
  report:[
    '# 完整分析', '', '## 原文', '', '第一段。', '', '第二段。', '',
    '| 依据 | 建议 |', '| --- | --- |', '| 核对 | **清单** |', '',
    '<img src="https://external.invalid/image" onerror="alert(1)">',
    '<script>alert(1)</script>', '![图片](https://external.invalid/test)',
    '[外部链接](https://external.invalid) <https://external.invalid>'
  ].join('\n')
}
const url = '/api/v3/command-center/zhixing/rules/r-1/video'
const stream = {name:'ZhixingStreamPlayer'}

let cleanup:() => void
function setup(source = video) {
  const w = mount(Evidence,{props:{video:source,ruleId:'r-1',reason:'提议原因'}})
  cleanup = () => w.unmount()
  return w
}

describe('视频片段、原片定位和完整分析',() => {
  beforeEach(() => {
    cleanup = () => {}
    localStorage.setItem('jwt_token','private-session')
    get.mockResolvedValue({data:metadata})
  })
  afterEach(() => {
    cleanup()
    localStorage.removeItem('jwt_token')
    released.mockClear()
    get.mockReset()
  })

  it('mounts a rule-scoped clip only after the metadata check, with no Blob download',async () => {
    const w = setup()
    expect(w.get('.play-clip').text()).toBe('播放片段')
    expect(w.get('.play-original').text()).toBe('原片定位')
    expect(w.get('.read-report').text()).toBe('查看完整分析')
    expect(w.get('.span').text()).toContain(video.span)
    expect(get).not.toHaveBeenCalled()
    expect(w.findComponent(stream).exists()).toBe(false)
    await w.get('.play-clip').trigger('click')
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    expect(get).toHaveBeenCalledWith(url,expect.objectContaining({suppressErrorToast:true,signal:expect.anything()}))
    expect(w.getComponent(stream).props()).toMatchObject({
      sha256:video.sha256,title:video.title,clipRuleId:'r-1',durationMs:12000,autoplay:true,initialMarker:undefined
    })
    expect(w.get('.archive-info').text()).toContain('片段 12 秒')
    expect(w.html()).not.toContain('private-session')
    await w.get('.play-clip').trigger('click')
    expect(released).toHaveBeenCalledTimes(1)
    expect(w.findComponent(stream).exists()).toBe(false)
    expect(w.find('.media-panel').exists()).toBe(false)
  })

  it('switches to the full-length source at fractional seconds and unmounts each previous player',async () => {
    const source = {...video,span:'00:02.8–00:04.8'}
    get.mockResolvedValue({data:{...metadata,span:source.span,clip_duration_ms:2000}})
    const w = setup(source)
    await w.get('.play-clip').trigger('click')
    await flushPromises()
    expect(w.getComponent(stream).props('durationMs')).toBe(2000)
    await w.get('.play-original').trigger('click')
    await flushPromises()
    expect(released).toHaveBeenCalledTimes(1)
    expect(w.findAllComponents(stream)).toHaveLength(1)
    expect(w.getComponent(stream).props()).toMatchObject({
      sha256:video.sha256,title:video.title,clipRuleId:undefined,durationMs:90000,autoplay:true,
      initialMarker:{id:'r-1',title:source.title,span:source.span,start:2.8,end:4.8}
    })
    expect(w.get('.archive-info').text()).toContain('全片 90 秒')
    expect(w.get('.play-original').attributes('aria-expanded')).toBe('true')
    await w.get('.read-report').trigger('click')
    await flushPromises()
    expect(released).toHaveBeenCalledTimes(2)
    expect(w.findComponent(stream).exists()).toBe(false)
    expect(w.get('.full-analysis').text()).toContain('第一段')
    expect(get.mock.calls.map(call => call[0])).toEqual([url,url,url])
  })

  it('reads all sections and tables without loading resources or executable markup',async () => {
    const w = setup()
    await w.get('.read-report').trigger('click')
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    const report = w.get('.full-analysis')
    expect(report.get('h1').text()).toBe('完整分析')
    expect(report.get('h2').text()).toBe('原文')
    expect(report.text()).toContain('第二段。')
    expect(report.get('table td strong').text()).toBe('清单')
    expect(report.find('a,img,script,iframe,video,[src],[href],[onerror]').exists()).toBe(false)
    expect(w.findComponent(stream).exists()).toBe(false)
    await w.get('.read-report').trigger('click')
    expect(w.find('.full-analysis').exists()).toBe(false)
  })

  it.each([{sha256:'wrong'},{span:'03:15'}])('blocks mismatched archive metadata %o in all modes',async override => {
    get.mockResolvedValue({data:{...metadata,...override}})
    const w = setup()
    for (const action of ['.play-clip','.play-original','.read-report']) {
      await w.get(action).trigger('click')
      await flushPromises()
      expect(w.get('[role=alert]').text()).toContain('不一致')
      expect(w.find('.full-analysis').exists()).toBe(false)
      expect(w.findComponent(stream).exists()).toBe(false)
    }
  })

  it('distinguishes a missing clip from a missing original and retains independent report access',async () => {
    get.mockResolvedValue({data:{...metadata,playable:false,clip_duration_ms:0}})
    const w = setup()
    await w.get('.play-clip').trigger('click')
    await flushPromises()
    expect(w.get('[role=alert]').text()).toContain('暂不可播放')
    await w.get('.play-original').trigger('click')
    await flushPromises()
    expect(w.getComponent(stream).props('initialMarker')).toMatchObject({start:60,end:72})
    await w.get('.play-original').trigger('click')
    get.mockResolvedValue({data:{...metadata,playable:false,duration_ms:0,clip_duration_ms:0}})
    await w.get('.play-original').trigger('click')
    await flushPromises()
    expect(w.get('[role=alert]').text()).toContain('暂无可播放的原片')
    expect(w.findComponent(stream).exists()).toBe(false)
    await w.get('.read-report').trigger('click')
    await flushPromises()
    expect(w.get('.full-analysis').text()).toContain('第一段')
  })

  it('never starts the original at the wrong place when evidence has an invalid marker',async () => {
    const span = '未标注'
    get.mockResolvedValue({data:{...metadata,span}})
    const w = setup({...video,span})
    await w.get('.play-original').trigger('click')
    await flushPromises()
    expect(w.get('[role=alert]').text()).toContain('无法在原片中定位')
    expect(w.findComponent(stream).exists()).toBe(false)
  })

  it('aborts pending metadata on rule change and ignores late results',async () => {
    let resolve!:(data:{data:typeof metadata}) => void
    get.mockImplementationOnce(() => new Promise(done => { resolve = done }))
    const w = setup()
    await w.get('.play-original').trigger('click')
    expect(w.get('[role=status]').text()).toContain('正在定位')
    const signal = get.mock.calls[0]![1].signal
    await w.setProps({ruleId:'r-2'})
    expect(signal.aborted).toBe(true)
    await w.get('.play-clip').trigger('click')
    await flushPromises()
    resolve({data:metadata})
    await flushPromises()
    expect(get.mock.calls[1]![0]).toBe(url.replace('r-1','r-2'))
    expect(w.getComponent(stream).props('clipRuleId')).toBe('r-2')
    await w.setProps({video:{...video,span:'00:01–00:02'}})
    expect(w.findComponent(stream).exists()).toBe(false)
  })

  it('clears active and pending media when the authenticated session changes',async () => {
    const w = setup()
    await w.get('.play-original').trigger('click')
    await flushPromises()
    window.dispatchEvent(new Event('auth-session-updated'))
    await flushPromises()
    expect(released).toHaveBeenCalledTimes(1)
    expect(w.find('.media-panel').exists()).toBe(false)
    get.mockImplementationOnce(async () => {
      localStorage.setItem('jwt_token','different-account')
      return {data:metadata}
    })
    await w.get('.play-clip').trigger('click')
    await flushPromises()
    expect(w.find('.media-panel').exists()).toBe(false)
    localStorage.removeItem('jwt_token')
    await w.get('.read-report').trigger('click')
    expect(w.get('[role=alert]').text()).toContain('重新登录')
    expect(get).toHaveBeenCalledTimes(2)
  })

  it.each([[403,'无权'],[404,'暂无对应存档'],[500,'暂时无法读取']] as const)(
    'hides private metadata errors (%i) and retries the same panel',async (status,message) => {
      get.mockRejectedValueOnce({response:{status,data:'private detail'}})
      const w = setup()
      await w.get('.play-original').trigger('click')
      await flushPromises()
      expect(w.text()).not.toContain('private detail')
      expect(w.get('.failure').text()).toContain(message)
      expect(w.findComponent(stream).exists()).toBe(false)
      await w.get('.failure button').trigger('click')
      await flushPromises()
      expect(w.getComponent(stream).props('initialMarker')).toMatchObject({id:'r-1',start:60,end:72})
      cleanup()
      cleanup = () => {}
      expect(released).toHaveBeenCalledTimes(1)
    }
  )
})

