<template>
  <div ref="root" class="stream" :class="{embedded:autoplay}">
    <div class="screen">
      <video v-if="url" :key="url" ref="element" :src="url" :aria-label="title" controls playsinline preload="auto"
             @loadedmetadata="onReady" @timeupdate="track" @progress="buffers" @seeked="track"
             @waiting="stalled=true" @playing="playing" @canplay="stalled=false" @error="onError" />
      <button v-else class="start" type="button" :disabled="busy" @click="open(position)">
        <ZhixingVideoCover v-if="!clipRuleId && !autoplay" :key="sha256" :sha256="sha256"/>
        <span>
          <svg v-if="!busy" width="17" height="17" viewBox="0 0 18 18" fill="currentColor" aria-hidden="true"><path d="M4 2v14l12-7Z"/></svg>
          {{ busy ? '正在打开视频…' : error ? '重试播放' : clipRuleId ? '播放片段' : '播放原视频' }}
        </span>
      </button>
    </div>
    <div v-if="url || busy" class="timeline">
      <time>{{ format(position) }}</time>
      <div class="rail">
        <div class="line">
          <i v-for="(part,n) in ranges" :key="n" :style="bars(part[0],part[1])" />
          <i class="played" :style="bars(0,position)"/>
          <i v-if="active" class="marked" :style="bars(active.start,active.end)"/>
        </div>
        <input type="range" aria-label="播放进度" min="0" :max="duration" step="0.01" :value="position"
               :aria-valuetext="format(position)+' / '+format(duration)" @input="scrub" @change="commit" />
      </div>
      <time>{{ format(duration) }}</time>
    </div>
    <div class="options" v-if="!clipRuleId || error || busy || stalled || hint">
      <span v-if="error" class="error" role="alert">{{ error }}</span>
      <span v-else-if="hint" role="status">{{ hint }}</span>
      <span v-else-if="stalled || busy" role="status">{{ busy?'正在连接 mini…':'缓冲中…' }}</span>
      <span v-else-if="active" class="target">定位时段　{{ active.span }}</span>
      <span v-else>{{ url?'按需加载 · 可拖动进度条':markers?.length?'选择画质或直接跳转到规则时段':'选择播放画质' }}</span>
      <div v-if="!clipRuleId" class="qualities" role="group" aria-label="播放画质">
        <button type="button" :aria-pressed="quality==='smooth'" @click="switchQuality('smooth')">流畅</button>
        <button type="button" :aria-pressed="quality==='full'" @click="switchQuality('full')">高清</button>
      </div>
    </div>
    <div v-if="markers?.length" class="chapters" role="group" aria-label="关联规则时段">
      <strong>跳转到关联规则</strong>
      <button v-for="marker in markers" :key="marker.id" type="button" class="chapter"
              :aria-pressed="marker.id===active?.id" @click="jump(marker)">
        <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M3 2v12l11-6z"/></svg>
        <span>{{ marker.title }}</span>
        <time>{{ marker.span }}</time>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import {nextTick,onBeforeUnmount,onDeactivated,onMounted,ref,watch} from 'vue'
import apiClient from '@/api/client'
import ZhixingVideoCover from './ZhixingVideoCover.vue'
import type {VideoMarker} from '@/utils/zhixingVideoTime'

type Quality='smooth'|'full'
interface Grant {stream_id:string;expires_in:number;quality:Quality|'clip'}
const props=defineProps<{
  sha256:string;title:string;durationMs:number;clipRuleId?:string;autoplay?:boolean
  initialMarker?:VideoMarker;markers?:VideoMarker[]
}>()
const emit=defineEmits<{(e:'select-rule',id:string):void}>()
const base='/api/v3/command-center/zhixing/'
const root=ref<HTMLElement>()
const element=ref<HTMLVideoElement>()
const busy=ref(false), stalled=ref(false), quality=ref<Quality>('smooth')
const error=ref(''), hint=ref(''), url=ref('')
const active=ref<VideoMarker>()
const position=ref(0),duration=ref(props.durationMs/1000)
const ranges=ref<Array<[number,number]>>([])
let request:AbortController|undefined
let renewTimer:ReturnType<typeof setTimeout>|undefined
let target:number|undefined
let dragging=false
let stream=''
let resume=true
let lastUse=0
let expiresAt=0
const format=(seconds:number)=>{
  const whole=Math.max(0,Math.floor(seconds))
  const two=(x:number)=>String(x).padStart(2,'0')
  return (whole>=3600?Math.floor(whole/3600)+':':'')+two(Math.floor(whole/60)%60)+':'+two(whole%60)
}
function bars(a:number,b:number){
  const percent=(t:number)=>Math.min(100,100*Math.max(t,0)/(duration.value||1))
  return {left:percent(a)+'%',width:Math.max(0,percent(b)-percent(a))+'%'}
}
function closeStream(path:string){
  // No bearer in the URL, headers or beacon. The opaque cookie is limited to this player.
  if (path) void fetch(path,{method:'DELETE',credentials:'same-origin',keepalive:true}).catch(()=>{})
}
function release(){
  clearTimeout(renewTimer)
  request?.abort()
  request=undefined
  const v=element.value
  if (v && url.value) {
    v.pause()
    v.removeAttribute('src')
    v.load()
  }
  closeStream(stream)
  stream=url.value=hint.value=error.value=''
  ranges.value=[]
  busy.value=stalled.value=dragging=false
  expiresAt=0
  target=undefined
}
function reset(){
  release()
  active.value=undefined
  position.value=0
  duration.value=props.durationMs/1000
}
function sessionChanged(e:StorageEvent){
  if (!e.key || e.key==='jwt_token' || e.key==='jwt_auth_mode') reset()
}
function keepAlive(current:AbortController,ttl:number,session:string){
  expiresAt=Date.now()+ttl*1000
  renewTimer=setTimeout(async()=>{
    if (current!==request || !stream) return
    if (localStorage.getItem('jwt_token')!==session) {reset();return}
    if (element.value?.paused && Date.now()-lastUse>ttl*400) {
      expiresAt=0
      return
    }
    try {
      const {data}=await apiClient.post<Grant>(stream+'/renew',null,{
        suppressErrorToast:true,signal:current.signal,timeout:45000
      })
      if (current===request && stream===base+'streams/'+data.stream_id)
        keepAlive(current,data.expires_in,session)
    } catch {
      if (current===request) {
        release()
        error.value='播放连接已断开，请重新播放。'
      }
    }
  },ttl*500)
}
async function tryPlay(v:HTMLVideoElement){
  try { await v.play() }
  catch (e) {
    if (v===element.value && url.value && (e as Error)?.name!=='AbortError')
      hint.value='请点视频中的播放按钮继续。'
  }
}
async function open(at:number,play=true){
  release()
  const session=localStorage.getItem('jwt_token')
  if (!session) {error.value='请登录后播放。';return}
  const current=request=new AbortController()
  const mode=props.clipRuleId?'clip':quality.value
  const payload={quality:mode,...(props.clipRuleId?{rule_id:props.clipRuleId}:{})}
  position.value=target=at
  resume=play
  busy.value=true
  lastUse=Date.now()
  try {
    const {data}=await apiClient.post<Grant>(base+'videos/'+encodeURIComponent(props.sha256)+'/stream',
      payload,{suppressErrorToast:true,signal:current.signal,timeout:60000})
    if (!/^[0-9a-f]{32}$/.test(data.stream_id) || data.quality!==mode || !(data.expires_in>0)) throw Error()
    const path=base+'streams/'+data.stream_id
    if (current!==request || session!==localStorage.getItem('jwt_token')) {closeStream(path);return}
    stream=path
    keepAlive(current,data.expires_in,session)
    url.value=path+(target?'#t='+target:'')
    stalled.value=true
    busy.value=false
    await nextTick()
    if (current===request && element.value && resume) void tryPlay(element.value)
  } catch {
    if (current!==request) return
    release()
    error.value='无法连接播放器，请重试。'
  }
}
function onReady(){
  const v=element.value
  if (!v) return
  if (Number.isFinite(v.duration) && v.duration>0) duration.value=v.duration
  const at=target
  target=undefined
  if (at!==undefined && Math.abs(v.currentTime-at)>.01) v.currentTime=Math.min(at,duration.value)
  buffers()
}
function onError(event:Event){
  const v=element.value
  if (v!==event.currentTarget || !v?.getAttribute('src') || !url.value) return
  release()
  error.value=props.clipRuleId?'片段暂时无法播放，可尝试原片定位。':'播放中断，请重试或切换画质。'
}
function track(){
  const v=element.value
  if (v && !dragging && target===undefined && Number.isFinite(v.currentTime)) position.value=v.currentTime
}
function buffers(){
  const buffered=element.value?.buffered
  if (!buffered) return
  const parts:Array<[number,number]>=[]
  for(let i=0;i<buffered.length;i++) parts.push([buffered.start(i),buffered.end(i)])
  ranges.value=parts
}
function playing(){
  hint.value=''
  stalled.value=false
  lastUse=Date.now()
  if (url.value && Date.now()>=expiresAt) void open(position.value)
}
function seek(at:number,play:boolean){
  position.value=at
  lastUse=Date.now()
  const v=element.value
  if (busy.value) {target=at;resume=play;return}
  if (!v || !url.value || Date.now()>=expiresAt) {void open(at,play);return}
  if (!v.readyState) target=at
  else {
    target=undefined
    v.currentTime=at
  }
  if(play) void tryPlay(v)
}
function scrub(event:Event){
  dragging=true
  position.value=Number((event.target as HTMLInputElement).value)
}
function commit(event:Event){
  dragging=false
  seek(Number((event.target as HTMLInputElement).value),!element.value?.paused)
}
function jump(marker:VideoMarker){
  active.value=marker
  emit('select-rule',marker.id)
  seek(marker.start,true)
  root.value?.scrollIntoView?.({block:'start'})
}
function switchQuality(next:Quality){
  if (quality.value===next) return
  quality.value=next
  if (url.value || busy.value || error.value) void open(position.value,!!error.value || !element.value?.paused)
}
function start(){
  reset()
  active.value=props.initialMarker
  if (props.autoplay || props.initialMarker) void open(props.initialMarker?.start||0)
}
watch([()=>props.sha256,()=>props.clipRuleId,()=>props.initialMarker?.id],start)
onMounted(()=>{
  window.addEventListener('pagehide',reset)
  window.addEventListener('auth-session-updated',reset)
  window.addEventListener('storage',sessionChanged)
  start()
  // In a scrolled review drawer the video is often below the fold, especially for short clips.
  if (props.autoplay) void nextTick(()=>root.value?.scrollIntoView?.({block:'center',inline:'nearest'}))
})
onDeactivated(reset)
onBeforeUnmount(()=>{
  window.removeEventListener('pagehide',reset)
  window.removeEventListener('auth-session-updated',reset)
  window.removeEventListener('storage',sessionChanged)
  reset()
})
</script>

<style scoped>
.stream{--purple:var(--accent,#5943b7);--soft:#efebfc;min-width:0;scroll-margin-top:56px;line-height:1.5;color:#373650;container-type:inline-size}
button{border:0;background:none;color:inherit;cursor:pointer;font:inherit}
button:disabled{opacity:.75;cursor:wait}
button:focus-visible,input:focus-visible{outline:2px solid var(--purple);outline-offset:2px}
.screen{border-radius:11px;overflow:hidden;position:relative;background:#151420}
video,.start{width:100%;height:clamp(205px,min(75cqw,46vh),560px);display:block;background:#151420;object-fit:contain}
.embedded{scroll-margin-top:0}
.embedded video,.embedded .start{height:clamp(170px,min(72cqw,78dvh - 242px),395px)}
.start{position:relative;padding:0}
.start :deep(img){object-fit:contain;opacity:.7}
.start>span:last-child{position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);display:flex;align-items:center;gap:8px;white-space:nowrap;border-radius:30px;background:#fff;color:#392b73;font-size:15px;font-weight:650;padding:12px 20px;box-shadow:0 6px 25px #14122746}
.start:hover>span:last-child{background:#f1eaff}
.timeline,.options,.qualities,.chapter{display:flex;align-items:center}
.timeline{gap:12px;margin:7px 0 0}
time{font-variant-numeric:tabular-nums;font-size:12px;white-space:nowrap}
.rail{flex:1;position:relative;min-width:64px;height:30px}
.line{position:absolute;left:7px;right:7px;top:12px;height:6px;border-radius:3px;background:#e3e3ee;pointer-events:none}
.line i{position:absolute;top:0;height:100%;border-radius:3px;background:#bcb8da}
.line i.played{background:var(--purple)}
.line i.marked{height:4px;top:9px;background:#c17a22}
.rail input{position:absolute;inset:0;width:100%;height:30px;margin:0;appearance:none;-webkit-appearance:none;background:transparent;cursor:pointer;touch-action:pan-y}
.rail input::-webkit-slider-thumb{-webkit-appearance:none;background:var(--purple);width:14px;height:14px;border-radius:50%;box-shadow:0 1px 3px #23194236}
.rail input::-moz-range-thumb{background:var(--purple);border:none;width:14px;height:14px;border-radius:50%}
.options{margin:8px 0;justify-content:space-between;gap:6px 12px;color:#626178;flex-wrap:wrap;font-size:13px}
.target{color:#805314;font-variant-numeric:tabular-nums}
.error{color:#ab372b}
.qualities{gap:2px;background:#eeedf6;border-radius:8px;padding:3px;margin-left:auto}
.qualities button{border-radius:6px;padding:3px 11px}
.qualities button[aria-pressed=true]{background:white;color:var(--purple);font-weight:600;box-shadow:0 1px 4px #24233618}
.chapters{display:grid;gap:5px;font-size:14px;margin-top:14px}
.chapters strong{margin-bottom:3px}
.chapter{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:3px 10px;padding:10px 12px;text-align:left;border-radius:9px;background:#f6f6fb}
.chapter svg,.chapter time{color:var(--purple)}
.chapter:hover,.chapter[aria-pressed=true]{background:var(--soft);color:var(--purple)}
.chapter[aria-pressed=true]{font-weight:600;box-shadow:inset 3px 0 var(--purple)}
@container (max-width:470px){.chapter{grid-template-columns:auto minmax(0,1fr)}.chapter time{grid-column:2}.timeline{gap:7px}.options{font-size:12px}}
</style>
