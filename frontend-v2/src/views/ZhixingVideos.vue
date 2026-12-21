<template>
  <main ref="page" class="library">
    <header class="top">
      <nav>
        <router-link to="/" class="home">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 12H4m7-7-7 7 7 7"/></svg>
          智能体首页
        </router-link>
        <div class="actions">
          <button class="refresh" type="button" @click="refresh" :disabled="loading" aria-label="刷新视频和规则效果" title="刷新视频和规则效果">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10a8 8 0 1 0-1 7M20 4v6h-6"/></svg>
          </button>
          <router-link class="inbox" to="/?confirm=zhixing&source=video">待我确认 <span>→</span></router-link>
        </div>
      </nav>
    </header>
    <div class="body">
      <div class="title">
        <h1>视频知识库</h1>
        <span class="private">
          <svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="4" y="8" width="12" height="10" rx="2"/><path d="M6.5 8V6a3.5 3.5 0 1 1 7 0v2M10 12v2"/></svg>
          仅本人可见
        </span>
      </div>
      <form class="search" role="search" @submit.prevent="searchNow">
        <label class="keywords">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" aria-hidden="true"><circle cx="10" cy="10" r="6.8"/><path d="m15 15 6 6"/></svg>
          <input v-model="q" type="search" maxlength="240" placeholder="搜索视频标题、文案、观点或完整分析" aria-label="关键词" autocomplete="off"/>
        </label>
        <label class="project"><span>项目</span>
          <select v-model="project" aria-label="按项目筛选">
            <option value="">全部项目</option>
            <option v-for="p in result?.projects" :key="p.id" :value="p.id">{{ p.name }}（{{ p.count }}）</option>
          </select>
        </label>
        <label class="rule"><span>规则</span>
          <input v-model="rule" list="video-rules" type="search" maxlength="400" placeholder="规则名称、正文或编号" aria-label="按规则检索" autocomplete="off"/>
          <datalist id="video-rules">
            <option v-for="r in result?.rules" :key="r.id" :value="r.title">{{ r.id.slice(0,8) }}</option>
          </datalist>
        </label>
      </form>
      <div class="tools">
        <div class="domains" role="group" aria-label="知行图谱领域">
          <button type="button" :aria-pressed="!domain" @click="domain=''">全部领域</button>
          <template v-for="item in result?.domains" :key="item.id">
            <button v-if="item.id!=='unclassified'||item.count" type="button" :aria-pressed="domain===item.id"
                    @click="domain=item.id">{{ item.name }} <small>{{ item.count }}</small></button>
          </template>
        </div>
        <button v-if="filtered" class="clear" type="button" @click="clearFilters">清空筛选</button>
      </div>
      <div v-if="pinned" class="pinned">正在查看指定视频 <button type="button" @click="clearFilters">显示全部视频</button></div>
      <p v-for="warning in result?.warnings" :key="warning" class="warning" role="status">{{ warning }}</p>
      <div v-if="error" class="empty" role="alert">{{ error }} <button type="button" @click="refresh">重新读取</button></div>
      <div v-else-if="result?.items.length" class="columns">
        <aside ref="list" aria-label="已归档视频" :aria-busy="loading">
          <div class="list-heading"><strong aria-live="polite">{{ loading?'检索中…':result.total+' 个视频' }}</strong><span>最近归档优先</span></div>
          <button v-for="v in result.items" :key="v.sha256" class="card" :aria-pressed="selected===v.sha256" type="button" @click="selectVideo(v.sha256)">
            <span class="thumb">
              <ZhixingVideoCover v-if="v.media_size" :sha256="v.sha256"/>
              <span v-else class="no-media">仅分析</span>
              <small v-if="v.media_size">{{ duration(v.duration_ms) }}</small>
            </span>
            <span class="description">
              <strong>{{ v.title }}</strong>
              <span class="tags"><span v-for="d in v.domains" :key="d">{{ names[d] || d }}</span></span>
              <span class="date">{{ date(v.archived_at) }} · {{ v.rule_count }} 条规则<span v-if="v.active_count"> · {{ v.active_count }} 条生效</span></span>
            </span>
            <span v-if="v.summary" class="summary">{{ v.summary }}</span>
            <span v-if="v.projects.length" class="scope" :title="projectNames(v)">
              <svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M2 5a1 1 0 0 1 1-1h5l2 2h7a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1ZM2 8h16"/></svg>
              {{ projectNames(v) }}
            </span>
          </button>
          <div v-if="result.total>limit" class="pagination">
            <button type="button" :disabled="!offset || loading" @click="changePage(-1)">上一页</button>
            {{ 1+offset/limit }} / {{ Math.ceil(result.total/limit) }}
            <button type="button" :disabled="offset+limit>=result.total || loading" @click="changePage(1)">下一页</button>
          </div>
        </aside>
        <article ref="detail" class="reader" tabindex="-1">
          <button type="button" class="return" @click="list?.scrollIntoView({block:'start'})">↑ 返回视频列表</button>
          <ZhixingVideoLibraryDetail v-if="selected" :key="selected+revision" :sha256="selected" :rule="appliedRule"/>
        </article>
      </div>
      <p v-else-if="loading" class="empty" role="status">正在读取归档…</p>
      <div v-else-if="result && result.status!=='unavailable'" class="empty" role="status">
        {{ pinned?'未找到指定视频。':filtered?'没有符合这些条件的视频。':'尚无归档视频。' }}
        <button v-if="filtered||pinned" type="button" @click="clearFilters">查看全部视频</button>
      </div>
    </div>
  </main>
</template>

<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,shallowRef,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import apiClient from '@/api/client'
import ZhixingVideoCover from '@/components/ZhixingVideoCover.vue'
import ZhixingVideoLibraryDetail from '@/components/ZhixingVideoLibraryDetail.vue'

type Project = {id:string;name:string}
type Facet = Project & {count:number}
type Card = {
  sha256:string;title:string;archived_at:string;duration_ms:number;media_size:number;summary:string
  domains:string[];projects:Project[];rule_count:number;active_count:number;report_count:number
}
interface Library {
  items:Card[];total:number;offset:number;domains:Facet[];projects:Facet[]
  rules:Array<{id:string;title:string;state:string}>;status:string;warnings:string[]
}
const route=useRoute(), router=useRouter()
const limit=30
const q=ref(''), domain=ref(''), project=ref(''), rule=ref(''), appliedRule=ref('')
const revision=ref(0), offset=ref(0), selected=ref(''), loading=ref(false), error=ref('')
const page=ref<HTMLElement>(), list=ref<HTMLElement>(), detail=ref<HTMLElement>()
const result=shallowRef<Library>()
const pinned=computed(()=>typeof route.query.video==='string' && /^[a-f0-9]{64}$/.test(route.query.video) ? route.query.video : '')
const names=computed(()=>Object.fromEntries((result.value?.domains||[]).map(d=>[d.id,d.name])))
const filtered=computed(()=>!!(q.value || domain.value || project.value || rule.value))
const projectNames=(v:Card)=>v.projects.map(p=>p.name).join('、')
const date=(stamp:string)=>new Date(stamp).toLocaleDateString('zh-CN',{month:'numeric',day:'numeric',year:'numeric'})
function duration(ms:number){
  const seconds=Math.max(1,Math.floor(ms/1000))
  const pad=(n:number)=>String(n).padStart(2,'0')
  return (seconds>=3600?Math.floor(seconds/3600)+':':'')+pad(Math.floor(seconds/60)%60)+':'+pad(seconds%60)
}
let timer:ReturnType<typeof setTimeout> | undefined
let request:AbortController | undefined
function cancel(){
  clearTimeout(timer)
  request?.abort()
  request=undefined
}
function resetSession(){
  cancel()
  result.value=undefined
  loading.value=false
  error.value=selected.value=appliedRule.value=''
}
async function load(reload=false) {
  cancel()
  const session=localStorage.getItem('jwt_token')
  if (!session) { resetSession(); error.value='请登录图谱所有者账号。';return }
  const current=request=new AbortController()
  const active=()=>current===request && !current.signal.aborted && localStorage.getItem('jwt_token')===session
  loading.value=true
  error.value=''
  const params={q:pinned.value||q.value.trim(),domain:domain.value,project:project.value,rule:rule.value.trim(),offset:offset.value,limit}
  try {
    const {data}=await apiClient.get<Library>('/api/v3/command-center/zhixing/videos',{
      params,signal:current.signal,suppressErrorToast:true,timeout:45000
    })
    if (!active()) return
    if (params.offset>0 && params.offset>=data.total) { offset.value=0;void load();return }
    const items=pinned.value ? data.items.filter(v=>v.sha256===pinned.value) : data.items
    result.value=pinned.value ? {...data,items,total:items.length} : data
    appliedRule.value=params.rule
    if (reload) revision.value++
    if (!items.some(v=>v.sha256===selected.value)) selected.value=items[0]?.sha256||''
    await nextTick()
    if (active() && list.value && !reload) list.value.scrollTop=0
  } catch(e) {
    if (!active()) return
    result.value=undefined
    selected.value=''
    const status=(e as {response?:{status?:number}})?.response?.status
    error.value=status===403?'仅图谱所有者可查看视频知识库。':'暂时无法读取视频知识库，请稍后重试。'
  } finally {
    if (current===request) loading.value=false
  }
}
function selectVideo(id:string) {
  selected.value=id
  if (detail.value && list.value && detail.value.offsetTop>list.value.offsetTop+40) {
    detail.value.scrollIntoView({block:'start'})
    detail.value.focus({preventScroll:true})
  }
}
watch(selected,()=>{if (detail.value) detail.value.scrollTop=0})
function searchNow(){
  offset.value=0
  if (pinned.value) {void router.replace('/zhixing-videos');return}
  void load()
}
function delayedSearch(){
  cancel()
  loading.value=true
  timer=setTimeout(searchNow,240)
}
watch([q,rule],delayedSearch)
watch([project,domain],searchNow)
watch(pinned,()=>{ offset.value=0;void load() })
function clearFilters(){
  q.value=domain.value=project.value=rule.value=''
  if (pinned.value) void router.replace('/zhixing-videos')
}
function changePage(direction:number){
  offset.value=Math.max(0,offset.value+limit*direction)
  void load()
  if (page.value) page.value.scrollTop=0
}
function refresh(){void load(true)}
function sessionChanged(){
  resetSession()
  q.value=domain.value=project.value=rule.value=''
  offset.value=0
  void load()
}
function storage(e:StorageEvent){ if (!e.key || e.key==='jwt_token' || e.key==='jwt_auth_mode') sessionChanged() }
onMounted(()=>{
  window.addEventListener('storage',storage)
  window.addEventListener('auth-session-updated',sessionChanged)
  window.addEventListener('pagehide',resetSession)
  window.addEventListener('pageshow',show)
  void load()
})
function show(event:PageTransitionEvent){if(event.persisted) sessionChanged()}
onBeforeUnmount(()=>{
  cancel()
  window.removeEventListener('storage',storage)
  window.removeEventListener('auth-session-updated',sessionChanged)
  window.removeEventListener('pagehide',resetSession)
  window.removeEventListener('pageshow',show)
})
</script>

<style scoped>
.library {--ink:#222238;--muted:#696982;--accent:#5943b7;--border:#e1e1ec;height:100vh;height:100dvh;overflow:auto;color:var(--ink);background:#f6f6fa;font:14px/1.55 -apple-system,BlinkMacSystemFont,"Microsoft YaHei UI",sans-serif;display:flex;flex-direction:column}
.library,.library * {box-sizing:border-box}
a,button {cursor:pointer;text-decoration:none;color:inherit}
button {font:inherit;border:0;background:none;padding:0}
:focus-visible {outline:3px solid #9c8ce7;outline-offset:2px}
.top {background:white;border-bottom:1px solid var(--border)}
.top nav,.body {width:min(100% - 68px,1376px);margin-inline:auto}
.top nav,.home,.actions,.inbox,.title,.private,.search label,.tools,.domains,.list-heading,.pagination,.pinned {display:flex;align-items:center}
.top nav,.tools,.list-heading,.pagination {justify-content:space-between}
.top nav {height:59px}
.home,.inbox {gap:8px;font-weight:600}
.home:hover,.inbox,.clear,.empty button,.return,.pinned button {color:var(--accent)}
.home svg {color:var(--muted)}
.actions {gap:16px}
.refresh {width:34px;height:34px;color:#57556e;display:grid;place-content:center;border-radius:50%}
.refresh:disabled {opacity:.55}
.refresh:hover {background:#f1f1f8}
.inbox {padding:6px 13px;border-radius:9px;background:#f2efff;font-size:13px}
.inbox:hover {background:#e9e4fc}
.body {display:flex;flex-direction:column;flex:1;min-height:460px;padding-bottom:22px}
.title {gap:12px;margin:23px 0 18px}
h1 {font-size:27px;line-height:1.35;margin:0;letter-spacing:.015em}
.private {gap:4px;color:var(--muted);font-size:12px}
.search {display:grid;grid-template-columns:minmax(0,1.65fr) minmax(0,1fr) minmax(0,1fr);gap:12px}
.search label {border:1px solid #dadae6;background:#fff;border-radius:10px;padding:0 13px;height:44px;gap:10px;min-width:0;color:#5c5c74;font-size:13px;box-shadow:0 1px 2px #15163304}
.search label:focus-within {border-color:#8a77de;box-shadow:0 0 0 3px #7057d418}
.search label span,.search svg {flex:none}
input,select {border:0;outline:none!important;background:transparent;padding:0;color:var(--ink);width:100%;height:100%;min-width:0;font-family:inherit;font-size:14px}
input::placeholder {color:#808093}
select {text-overflow:ellipsis;cursor:pointer}
.tools {gap:12px;flex-wrap:wrap;margin:14px 0 18px}
.domains {flex-wrap:wrap;gap:5px}
.domains button {padding:6px 13px;border-radius:8px;white-space:nowrap;color:#54546b;font-size:14px}
.domains button:hover {background:#edebf6}
.domains button[aria-pressed=true] {background:#5040a6;color:white;font-weight:600}
.domains small {font-size:12px;opacity:.8;margin-left:3px;font-variant-numeric:tabular-nums}
.clear,.pinned,.warning {font-size:13px}
.pinned,.warning {margin:0 0 12px;gap:12px;color:var(--muted)}
.warning {color:#925417}
.columns {display:grid;grid-template-columns:minmax(330px,32%) minmax(0,1fr);flex:1;min-height:0;gap:22px}
aside,.reader {min-width:0;overflow:auto;overscroll-behavior:contain}
aside {padding:1px 3px 0 1px}
.reader {background:#fff;border:1px solid var(--border);border-radius:16px;box-shadow:0 3px 13px #1f174905;outline:none}
.list-heading {padding:0 2px 10px;font-size:12px;color:var(--muted)}
.list-heading strong {color:var(--ink);font-size:14px}
.card {display:grid;grid-template-columns:102px minmax(0,1fr);gap:11px 14px;text-align:left;border:1px solid var(--border);width:100%;padding:16px;background:white;border-radius:14px;margin-bottom:12px}
.card:hover {border-color:#b0a3e9}
.card[aria-pressed=true] {border-color:#8170cb;box-shadow:inset 0 0 0 1px #8170cb;background:#fdfcff}
.card:focus-visible {outline-offset:-3px}
.thumb {display:grid;border-radius:8px;overflow:hidden;position:relative;height:89px;background:#edeaf8}
.thumb small {position:absolute;bottom:5px;right:5px;padding:0 5px;background:#111324d6;font-size:11px;border-radius:4px;color:#fff;line-height:18px;font-variant-numeric:tabular-nums}
.no-media {place-self:center;color:var(--accent);font-size:13px}
.description {min-width:0;display:flex;flex-direction:column;justify-content:center;align-items:flex-start;gap:7px}
.description strong,.summary {display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;overflow-wrap:anywhere}
.description strong {font-size:16px;line-height:1.45}
.tags {display:flex;gap:5px;flex-wrap:wrap}
.tags span {color:#57419f;background:#efeafd;border-radius:5px;padding:1px 7px;font-size:12px}
.date,.scope {color:var(--muted);font-size:12px}
.summary,.scope {grid-column:1/-1}
.summary {font-size:13px;line-height:1.7;color:#4a4b61}
.scope {white-space:nowrap;overflow:hidden;text-overflow:ellipsis;border-top:1px solid #eeeef4;padding-top:10px}
.scope svg {vertical-align:-3px;margin-right:3px}
.pagination {padding:10px;color:var(--accent)}
.pagination button:disabled {color:#85859b;cursor:default}
.return {display:none}
.empty {padding:70px 10px;text-align:center;color:var(--muted);background:white;border:1px solid var(--border);border-radius:14px}
.empty button {margin-left:8px}
@media(max-width:1080px) {
  .top nav,.body {width:calc(100% - 36px)}
  .columns {gap:14px;grid-template-columns:minmax(295px,33%) minmax(0,1fr)}
  .card {grid-template-columns:80px minmax(0,1fr);padding:13px;gap:10px}
  .search {grid-template-columns:1.4fr 1fr 1fr}
}
@media(max-width:860px),(max-height:540px) {
  .body {display:block;min-height:auto}
  .columns {display:block}
  .reader {margin-top:17px;overflow:visible}
  aside {max-height:390px;overscroll-behavior:auto}
  .return {display:block;padding:16px 18px 0;font-size:13px}
  .search {grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}
  .keywords {grid-column:1/-1}
  .card {grid-template-columns:88px minmax(0,1fr)}
  .title {margin:17px 0 14px}
  .tools {margin:12px 0}
  .domains button {padding:5px 9px;font-size:13px}
}
@media(max-width:560px) {
  .top nav,.body {width:calc(100% - 24px)}
  .top nav {height:52px}
  h1 {font-size:23px}
  .actions {gap:7px}
  .search label {padding:0 8px;height:41px;gap:6px}
  .search input,.search select {font-size:13px}
  .domains {gap:2px}
  .domains button {padding:5px 7px}
  .card {padding:12px}
  .summary {font-size:13px}
  .reader {border-radius:12px}
}
</style>
