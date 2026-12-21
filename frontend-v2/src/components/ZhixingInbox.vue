<template>
  <aside v-if="available && alerts.length && !opened" class="zx-alert" aria-live="polite" aria-label="新待确认事项">
    <button type="button" class="alert-link" @click="open">
      <span class="alert-icon" aria-hidden="true">✓</span>
      <span><strong>新增 {{ alerts.length }} 项待确认</strong><small>{{ alertSummary }} · 点击查看</small></span>
    </button>
    <button type="button" aria-label="收起提醒" class="icon" @click="silence">×</button>
  </aside>
  <dialog ref="dialog" class="zx-box" aria-labelledby="zx-inbox-title" @cancel.prevent="close">
    <div v-if="opened && available" class="zx-content">
      <header>
        <div>
          <h2 id="zx-inbox-title">待我确认 <b>{{ count }}</b></h2>
          <p>知行图谱 · 查看变更和依据后逐条决定</p>
        </div>
        <div class="zx-tools">
          <button type="button" class="reload" :disabled="locked || loading" @click="refresh(true)">{{ loading ? '检查中…' : '刷新' }}</button>
          <button type="button" class="icon" aria-label="关闭待我确认" :disabled="locked" @click="close">×</button>
        </div>
      </header>
      <div v-if="notice" role="status" class="zx-message">{{ notice }}</div>
      <div v-if="warnings.length || error || conflict" role="alert" class="zx-message problem">
        <p v-if="error">{{ error }}</p>
        <p v-for="warning in warnings" :key="warning">{{ warning }}</p>
        <p v-if="conflict">{{ conflictMessage }}</p>
      </div>
      <nav class="zx-nav" aria-label="按类别筛选">
        <button v-for="(name,kind) in filters" :key="kind" :aria-pressed="filter===kind"
                type="button" :disabled="locked" @click="setFilter(kind)">{{ name }} <span>{{ total(kind) }}</span></button>
        <button v-if="videoRows.length || filter==='video'" type="button" :disabled="locked"
                :aria-pressed="filter==='video'" @click="setFilter('video')">仅看视频候选 <span>{{ videoRows.length }}</span></button>
      </nav>
      <section v-if="filtered.length" class="zx-split" :class="{chosen: mobileDetail}">
        <div class="zx-list" aria-label="待确认列表">
          <button v-for="item in filtered" :key="item.key" class="zx-row" type="button" :disabled="locked"
                  :aria-current="selected?.key===item.key" @click="choose(item)">
            <span class="zx-label" :data-kind="item.kind">{{ filters[item.kind] }}</span>
            <strong>{{ item.title }}</strong>
            <small>{{ item.scope }}</small>
            <small class="snippet">{{ item.summary }}</small>
          </button>
        </div>
        <section ref="pane" class="zx-pane" tabindex="-1" aria-label="变更内容与依据">
          <button type="button" class="zx-back" :disabled="locked" @click="mobileDetail=false">← 返回列表</button>
          <ZhixingInboxDetail v-if="selected && !conflict" :key="selected.key + selected.token"
                              :item="selected" @busy="v=>locked=v" @stale="changed" @done="done"/>
          <button v-if="conflict" type="button" class="reload" :disabled="loading" @click="refresh(true)">重新读取</button>
        </section>
      </section>
      <div v-else class="zx-empty">
        <strong>{{ loading ? '正在核对待确认事项…' : problem ? '暂无其他可处理事项' : filter==='all' ? '当前没有待确认事项' : '此类别暂无待确认事项' }}</strong>
        <p v-if="!loading">{{ problem ? '数据恢复后，请刷新列表。' : '出现新的待确认事项时，系统会在站内提醒你。' }}</p>
      </div>
      <footer>
        <span>{{ locked ? '请先完成或取消本条确认' : '站内自动提醒已开启' }}</span>
        <div v-if="!locked"><a href="/zhixing-rules?view=sync" target="_blank" rel="noopener noreferrer">同步历史 ↗</a>
        <a href="/zhixing-rules" target="_blank" rel="noopener noreferrer">规则审核 ↗</a>
        <a href="/zhixing-rules?view=impact" target="_blank" rel="noopener noreferrer">规则效果 ↗</a></div>
      </footer>
    </div>
  </dialog>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import apiClient from '@/api/client'

const ZhixingInboxDetail = defineAsyncComponent(() => import('@/components/ZhixingInboxDetail.vue'))
const filters = {all:'全部',sync:'图谱版本',candidate:'候选规则',optimize:'规则优化',retire:'规则淘汰'}
type Filter = keyof typeof filters | 'video'
type Kind = Exclude<Filter,'all'|'video'>
interface Item {
  origin?:'video'
  kind:Kind; id:string; key:string; token:string; title:string; scope:string; summary:string
}
interface Page {items:Item[]; warnings:string[]}
const auth = useAuthStore()
const router = useRouter()
const route = useRoute()
const owner = computed(() => auth.isAdmin && String(auth.user?.id)==='1' && auth.token ? auth.authMode + '/1' : '')
const session = ref('')
const available = computed(() => !!owner.value && !!session.value && session.value===auth.token && !denied.value)
const denied = ref(false)
const items = shallowRef<Item[]>([])
const alerts = shallowRef<Item[]>([])
const warnings = ref<string[]>([])
const error = ref('')
const notice = ref('')
const conflict = ref(false)
const conflictMessage = ref('')
const loading = ref(false)
const opened = ref(false)
const locked = ref(false)
const unread = ref(false)
const mobileDetail = ref(false)
const filter = ref<Filter>('all')
const selectedKey = ref('')
const dialog = ref<HTMLDialogElement>()
const pane = ref<HTMLElement>()
const problem = computed(()=>!!error.value || !!warnings.value.length)
const videoRows = computed(()=>items.value.filter(i=>i.kind==='candidate' && i.origin==='video'))
const filtered = computed(()=>filter.value==='all' ? items.value : filter.value==='video' ? videoRows.value : items.value.filter(i=>i.kind===filter.value))
const selected = computed(()=>filtered.value.find(i=>i.key===selectedKey.value) || filtered.value[0])
const count = computed(()=>items.value.length)
const total = (kind:Filter)=>kind==='all' ? count.value : items.value.filter(i=>i.kind===kind).length
const alertSummary = computed(()=>[...new Set(alerts.value.map(i=>filters[i.kind]))].join('、'))
let timer:number|undefined
let hideTimer:number|undefined
let request:AbortController|undefined
const memory = new Map<string,string[]>()
const prefix = 'zhixing-inbox:v1:1:'
const valid = ()=>available.value && session.value===localStorage.getItem('jwt_token')
const onLink = ()=>route.path==='/' && route.query.confirm==='zhixing'

// Only opaque item fingerprints leave memory. No proposal text, credentials or evidence in storage.
function remembered(type:string) {
  try {
    const list=JSON.parse(localStorage.getItem(prefix+type) || '[]')
    if (Array.isArray(list)) return new Set<string>(list)
  } catch { /* Fall back to this tab. */ }
  return new Set(memory.get(type)||[])
}
function remember(type:string,keys:string[]) {
  const merged = [...new Set([...keys,...remembered(type)])].slice(0,1000)
  memory.set(type,merged)
  try { localStorage.setItem(prefix+type,JSON.stringify(merged)) } catch { /* Per-tab fallback. */ }
}
function silence() {
  window.clearTimeout(hideTimer)
  alerts.value=[]
}
function markRead() {
  const ids=filtered.value.map(i=>i.key)
  remember('opened',ids)
  remember('notified',ids)
  silence()
  const read=remembered('opened')
  unread.value=items.value.some(i=>!read.has(i.key))
}
function announce() {
  alerts.value=alerts.value.filter(a=>items.value.some(i=>i.key===a.key))
  const read=remembered('opened')
  unread.value=items.value.some(i=>!read.has(i.key))
  if (document.visibilityState==='hidden') return
  if (opened.value) {
    if (unread.value && !notice.value) notice.value=filter.value==='all' ? '有新的待确认事项，请查看更新后的列表。' : '已筛选待确认事项，点击「全部」可以查看完整列表。'
    markRead()
    return
  }
  const notified=remembered('notified')
  const fresh=items.value.filter(i=>!notified.has(i.key) && !read.has(i.key))
  if (!fresh.length) return
  remember('notified',fresh.map(i=>i.key))
  silence()
  alerts.value=fresh
  hideTimer=window.setTimeout(silence,16000)
}
function resetPane() {
  conflict.value=false
  if (pane.value) pane.value.scrollTop=0
}
function setFilter(kind:Filter) {
  if (locked.value) return
  filter.value=kind
  if (opened.value) markRead()
  selectedKey.value=''
  mobileDetail.value=false
  resetPane()
}
function choose(item:Item) {
  if (locked.value) return
  selectedKey.value=item.key
  mobileDetail.value=true
  if (!conflict.value) resetPane()
  else void refresh(true)
  void nextTick(()=>pane.value?.focus())
}
function open() {
  if (!valid() || opened.value) return
  notice.value=''
  opened.value=true
  setFilter(onLink() && route.query.source==='video' ? 'video' : 'all')
  void nextTick(()=>{
    if (opened.value && dialog.value && !dialog.value.open) dialog.value.showModal()
  })
  void refresh()
}
function close() {
  if (locked.value) return
  opened.value=false
  if (dialog.value?.open) dialog.value.close()
  if (onLink()) {
    const query={...route.query}
    delete query.confirm
    if (query.source==='video') delete query.source
    void router.replace({path:route.path,query})
  }
}
function changed(message?:string) {
  locked.value=false
  conflictMessage.value=message || '事项或依据已变化。请刷新后重新核对。'
  conflict.value=true
}
function done(message:string) {
  const handled=selected.value?.key
  locked.value=false
  notice.value=message || '本条已处理。'
  items.value=items.value.filter(i=>i.key!==handled)
  setFilter(filtered.value.length ? filter.value : 'all')
  try { localStorage.setItem(prefix+'changed',String(Date.now())) } catch { /* next poll */ }
  window.dispatchEvent(new Event('zhixing-review-completed'))
  void refresh(true)
}
function stopRequest(){
  request?.abort()
  request=undefined
  loading.value=false
}
async function refresh(force=false) {
  if (!valid() || locked.value || (loading.value && !force)) return
  stopRequest()
  const run=request=new AbortController()
  loading.value=true
  try {
    const {data}=await apiClient.get<Page>('/api/v3/command-center/zhixing/inbox',{signal:run.signal,suppressErrorToast:true})
    if (request!==run || !valid() || locked.value) return
    if (!Array.isArray(data.items) || !Array.isArray(data.warnings) ||
        data.items.some(i=>!i || !['sync','candidate','optimize','retire'].includes(i.kind) ||
          !i.id || !/^[a-f0-9]{64}$/.test(i.key) || !/^[a-f0-9]{64}$/.test(i.token))) throw new Error()
    const prev=selected.value
    error.value=''
    warnings.value=data.warnings
    items.value=data.items
    if (prev && opened.value) {
      if (filtered.value.some(i=>i.key===prev.key && i.token===prev.token)) selectedKey.value=prev.key
      else {
        mobileDetail.value=false
        notice.value='列表已更新，原事项已处理或依据有变化。请重新核对。'
        selectedKey.value=''
      }
    }
    if (conflict.value && force) resetPane()
    announce()
  } catch (e) {
    if (request!==run || locked.value) return
    const status=(e as {response?:{status?:number}})?.response?.status
    if (status===401 || status===403) {
      denied.value=true
      reset()
    } else error.value='暂时无法更新待确认列表。请稍后刷新。'
  } finally {
    if (request===run) { request=undefined; loading.value=false }
  }
}
function reset() {
  stopRequest()
  silence()
  locked.value=false
  if (dialog.value?.open) dialog.value.close()
  opened.value=mobileDetail.value=unread.value=conflict.value=false
  session.value=selectedKey.value=notice.value=error.value=''
  items.value=[]
  warnings.value=[]
}
function start() {
  reset()
  denied.value=false
  if (!owner.value || auth.token!==localStorage.getItem('jwt_token')) return
  session.value=auth.token||''
  if (onLink()) open()
  else void refresh()
}
function syncTabs(event:StorageEvent) {
  if (!event.key || ['jwt_token','jwt_auth_mode'].includes(event.key)) { start(); return }
  if (!valid()) return
  if (event.key===prefix+'changed') {
    window.dispatchEvent(new Event('zhixing-review-completed'))
    void refresh(true)
  }
  if (event.key===prefix+'opened') {
    const read=remembered('opened')
    unread.value=items.value.some(i=>!read.has(i.key))
    alerts.value=alerts.value.filter(a=>!read.has(a.key))
  }
}
function wake() {
  if (document.visibilityState!=='hidden') {
    if (!session.value && !denied.value) start()
    else void refresh()
  }
}
function anotherReview() {
  window.dispatchEvent(new Event('zhixing-review-completed'))
  void refresh(true)
}
watch([owner,()=>auth.token],start,{flush:'sync'})
watch(()=>route.fullPath,()=>{
  if (onLink()) open()
  else if (!locked.value && opened.value) close()
  else wake()
})
onMounted(()=>{
  window.addEventListener('storage',syncTabs)
  window.addEventListener('focus',wake)
  window.addEventListener('pageshow',wake)
  window.addEventListener('pagehide',reset)
  window.addEventListener('zhixing-inbox-changed',anotherReview)
  document.addEventListener('visibilitychange',wake)
  timer=window.setInterval(wake,30000)
  start()
})
onBeforeUnmount(()=>{
  window.clearInterval(timer)
  window.removeEventListener('storage',syncTabs)
  window.removeEventListener('focus',wake)
  window.removeEventListener('pageshow',wake)
  window.removeEventListener('pagehide',reset)
  window.removeEventListener('zhixing-inbox-changed',anotherReview)
  document.removeEventListener('visibilitychange',wake)
  reset()
})
defineExpose({available,count,problem,unread,open})
</script>

<style scoped>
.zx-box,.zx-alert {font-family:inherit;color:#202237;font-size:14px;text-align:left;line-height:1.5}
.zx-box {box-sizing:border-box;padding:0;border:1px solid #e1e1ef;background:#fff;border-radius:20px;width:min(1140px,95vw);max-width:none;max-height:none;box-shadow:0 22px 78px #09082940;overflow:hidden;margin:auto}
.zx-box::backdrop {background:#0b0a19a8;backdrop-filter:blur(5px)}
.zx-content {display:flex;flex-direction:column;height:min(830px,90dvh);min-height:0}
.zx-box p,.zx-box h2 {margin:0}
.zx-box button,.zx-alert button {font:inherit;color:inherit;border:0;background:transparent;cursor:pointer}
.zx-box button:disabled {opacity:.58;cursor:default}
header,footer,.zx-tools,.zx-alert,.alert-link,.zx-nav,h2 {display:flex;align-items:center}
header,footer {justify-content:space-between;gap:10px}
header {padding:20px 25px 12px}
header p,footer {color:#666a82;font-size:13px}
h2 {font-size:23px;gap:10px;letter-spacing:.02em}
h2 b {font-size:14px;color:#5941ae;background:#f1ebff;border-radius:20px;min-width:24px;text-align:center;padding:2px 5px}
.zx-tools {gap:10px}
.zx-box .reload {border:1px solid #dadce9;font-size:13px;padding:6px 12px;border-radius:8px;white-space:nowrap}
.zx-box .reload:hover,.zx-box .icon:hover,.zx-alert .icon:hover {background:#ebe8fa;color:#5236a7}
.zx-box .icon,.zx-alert .icon {display:grid;place-items:center;min-width:34px;height:34px;font-size:24px;border-radius:10px;color:#606079}
.zx-nav {gap:4px;flex-wrap:wrap;padding:4px 20px 12px;border-bottom:1px solid #e8e8ef}
.zx-nav button {padding:7px 12px;color:#58596d;border-radius:9px;font-weight:550;font-size:14px}
.zx-nav button:hover {background:#f5f5fa}
.zx-nav button[aria-pressed=true] {color:#fff;background:#5c3cba}
.zx-nav span {font-size:12px;opacity:.9;margin-left:4px;font-variant-numeric:tabular-nums}
.zx-split {display:grid;grid-template-columns:minmax(262px,32%) minmax(0,1fr);min-height:0;flex:1}
.zx-list,.zx-pane {overflow:auto;overscroll-behavior:contain;min-width:0;scrollbar-width:thin}
.zx-list {padding:12px;background:#f7f7fb;border-right:1px solid #e9e8f1}
.zx-box .zx-row {text-align:left;display:grid;gap:5px;width:100%;border:1px solid transparent;border-radius:12px;padding:13px 14px;margin-bottom:6px;overflow-wrap:anywhere}
.zx-row strong {font-size:15px;font-weight:650}
.zx-row small {font-size:12px;color:#65687f}
.zx-row .snippet {display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.zx-row:hover {background:#fff}
.zx-row[aria-current=true] {background:#fff;border-color:#9677df;box-shadow:0 2px 6px #4b387415}
.zx-label {width:max-content;border-radius:6px;padding:2px 7px;color:#5841a1;background:#eee9ff;font-size:12px;font-weight:600}
.zx-label[data-kind=candidate] {color:#245b97;background:#e6effe}
.zx-label[data-kind=optimize] {color:#126856;background:#dff6ef}
.zx-label[data-kind=retire] {color:#9e451a;background:#fff0dc}
.zx-pane {padding:22px;outline:none;--muted:#696f82;--line:#e2e5ef}
.zx-back {display:none}
.zx-message {font-size:13px;background:#e7f7ef;color:#23674b;padding:8px 22px;margin-bottom:6px}
.zx-message.problem {background:#fff3d8;color:#805026}
footer {padding:12px 22px;border-top:1px solid #e8e8ef;flex-wrap:wrap}
footer div {display:flex;gap:16px;flex-wrap:wrap}
footer a {color:#5739a6;text-decoration:none}
footer a:hover {text-decoration:underline}
.zx-empty {flex:1;display:grid;place-content:center;text-align:center;gap:8px;color:#76768a}
.zx-empty strong {font-size:18px;color:#282b46}
.zx-alert {position:fixed;z-index:3200;bottom:22px;right:22px;background:white;box-shadow:0 8px 42px #09061d44;border:1px solid #e4def4;max-width:calc(100vw - 32px);padding:4px 8px 4px 4px;border-radius:15px;box-sizing:border-box}
.alert-link {text-align:left;padding:10px;gap:12px}
.alert-link small {display:block;color:#675491;margin-top:2px;font-size:12px}
.alert-icon {display:grid;place-items:center;flex:0 0 35px;height:35px;border-radius:12px;background:#efebff;color:#5c3cba;font-weight:700;font-size:20px}
@media(max-width:760px) {
  .zx-box {width:100vw;height:100dvh;border:0;border-radius:0}
  .zx-content {height:100%}header {padding:12px 14px 8px}header p {font-size:12px}
  .zx-tools {gap:5px}h2 {font-size:20px}
  .zx-nav {gap:4px;padding:4px 10px 8px}
  .zx-nav button {padding:6px 8px;font-size:12px}.zx-nav span {margin-left:2px}
  .zx-split {display:flex;flex-direction:column}
  .zx-pane,.zx-list {padding:12px;flex:1}
  .zx-split:not(.chosen) .zx-pane,.zx-split.chosen .zx-list {display:none}
  .zx-box .zx-back {display:block;color:#5c3cba;padding:4px 2px 12px}
  .zx-message {padding:6px 12px}footer {padding:9px 12px;font-size:12px}footer span {display:none}
  .zx-alert {bottom:16px;right:16px}
}
@media(max-height:520px) { .zx-content {overflow:auto} .zx-split {flex:1 0 275px} }
</style>
