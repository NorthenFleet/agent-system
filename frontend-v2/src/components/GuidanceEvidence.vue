<template>
  <section v-if="mission || project" class="guidance-evidence" aria-label="知行图谱指导依据">
    <button class="trigger" type="button" :aria-expanded="expanded" :aria-controls="panelId" @click="toggle">
      <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5">
        <path d="M8 5 5 13m7-8 3 8M7 15h6"/><circle cx="10" cy="4" r="2.5"/><circle cx="4" cy="15" r="2.5"/><circle cx="16" cy="15" r="2.5"/>
      </svg>
      <span><b>{{ mission ? '指导依据' : '项目规则与视频' }}</b>
        <small>{{ mission ? '图谱规则 · 执行核对 · 视频来源与效果' : '查看已生效规则及待确认候选' }}</small>
      </span>
      <span class="caret" aria-hidden="true">{{ expanded ? '−' : '+' }}</span>
    </button>
    <div v-if="expanded" :id="panelId" class="body" :aria-busy="loading">
      <p v-if="loading" role="status">正在核对图谱和回执…</p>
      <div v-else-if="error" class="spread" role="alert">
        <span>{{ error }}</span><button type="button" class="action" @click="fetchView">重试</button>
      </div>
      <template v-else-if="view">
        <div class="spread">
          <b v-if="view.mission_id">{{ view.plan_version ? '计划 V' + view.plan_version : '尚未生成计划' }}{{ view.current ? '' : ' · 历史版本' }}</b>
          <b v-else>本项目 · {{ view.items.length }} 条</b>
          <button type="button" class="action" @click="fetchView">刷新</button>
        </div>
        <template v-if="view.mission_id">
          <details v-if="view.guidance" class="original">
            <summary>基础指导 v{{ view.guidance.version }} · {{ domains }} · 查看原文</summary>
            <p>{{ view.guidance.content }}</p>
          </details>
          <p v-else>未找到与本版规划回执匹配的指导快照。</p>
          <div v-if="view.execution" class="audit">
            <div class="spread">
              <b>{{ sourceLabel(view.execution.verdict) }}</b>
              <a :href="receipt(view.mission_id, view.plan_version)" target="_blank" rel="noopener noreferrer">查图谱回执 ↗</a>
            </div>
            <p>{{ view.execution.reasons.join('。') }}</p>
            <details v-if="view.execution.steps.length">
              <summary>本版执行 · {{ matched }} 条证据匹配 · {{ view.execution.passed ? '交付强制检查通过' : '无交付强制通过记录' }}</summary>
              <div v-for="(s,i) in view.execution.steps" :key="s.id" class="proof">
                <span>{{ i + 1 }}. {{ s.title }}</span>
                <small>匹配 {{ s.matched }}/{{ s.proofs }} 条 · {{ s.passed ? '强制检查通过' : '无强制通过记录' }}</small>
              </div>
            </details>
          </div>
          <p v-else>本版暂无可核对的执行记录。</p>
        </template>
        <p v-if="view.status === 'unavailable'" role="status">项目规则暂不可用，无法核对关联。请稍后刷新。</p>
        <template v-else>
          <p v-if="view.status === 'stale'" class="warning">效果同步延迟，以下为最近可查记录。</p>
          <p v-if="view.mission_id && !applied">尚无已核对的本版项目规则。{{ view.items.length ? '下方同项目同类型的规则仅供查阅。' : '' }}</p>
          <p v-if="!view.mission_id">仅展示本项目规则及候选，未关联执行时无法判断本任务是否采用。</p>
          <p v-if="!view.items.length">当前范围暂无项目规则或候选。</p>
          <template v-for="(rule,i) in view.items" :key="rule.id">
            <h4 v-if="!i || groupOf(rule) !== groupOf(view.items[i-1]!)">{{ groupOf(rule) }}</h4>
            <button type="button" class="rule" :aria-expanded="active === rule.id" @click="active = active === rule.id ? '' : rule.id">
              <span class="spread">
                <b>{{ rule.title }}</b><span aria-hidden="true">{{ active === rule.id ? '−' : '+' }}</span>
              </span>
              <small>{{ domain(rule.domain) }} · {{ rule.mission_type === 'software' ? '代码开发' : '研发办公' }}
                · {{ rule.video ? '视频 ' + rule.video.span : rule.sources.length + ' 份来源回执' }}
                {{ rule.revision ? ' · V' + rule.revision : '' }}{{ rule.state === 'revoked' ? ' · 已停用' : '' }}</small>
              <span v-if="suggestion(rule)" class="warning">{{ rule.impact?.recommendation === 'optimize' ? '优化' : '淘汰' }}建议待确认</span>
            </button>
            <div v-if="active === rule.id" class="detail">
              <p class="text">{{ rule.content }}</p>
              <p v-if="rule.applied" class="check">执行核对　{{ rule.check }}</p>
              <ZhixingVideoEvidence v-if="rule.video" :rule-id="rule.id" :video="rule.video" :reason="rule.reason" />
              <template v-else>
                <p>{{ rule.reason }}</p>
                <details v-if="rule.sources.length">
                  <summary>来源回执 · {{ rule.sources.length }} 项</summary>
                  <div class="sources">
                    <a v-for="src in rule.sources" :key="src.mission_id + ':' + src.plan_version"
                       :href="receipt(src.mission_id,src.plan_version)" target="_blank" rel="noopener noreferrer">
                      {{ src.mission_id }} · V{{ src.plan_version }} · {{ sourceLabel(src.verdict) }} ↗
                    </a>
                  </div>
                </details>
              </template>
              <ZhixingImpact v-if="rule.impact" :impact="rule.impact" :state="rule.state"
                             :source-label="sourceLabel" :date-text="dateText" />
              <p v-else>尚无效果报告。</p>
              <a :href="'/zhixing-rules?view=impact&rule_id=' + encodeURIComponent(rule.id)" target="_blank" rel="noopener noreferrer">
                {{ rule.state === 'pending' || suggestion(rule) ? '前往逐条审核' : '查看规则与效果' }} ↗
              </a>
            </div>
          </template>
          <small v-if="view.synced_at">图谱同步于 {{ dateText(view.synced_at) }}</small>
        </template>
      </template>
    </div>
  </section>
</template>

<script setup lang="ts">
import {computed, defineAsyncComponent, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, useId, watch} from 'vue'
import apiClient from '@/api/client'
import {asDomain, domainTitles} from '@/utils/zhixing'
import type {Impact} from './ZhixingImpact.vue'
import type {VideoEvidence} from './ZhixingVideoEvidence.vue'
const ZhixingImpact = defineAsyncComponent(() => import('./ZhixingImpact.vue'))
const ZhixingVideoEvidence = defineAsyncComponent(() => import('./ZhixingVideoEvidence.vue'))

interface Rule {
  id:string; title:string; domain:string; mission_type:string; content:string; reason:string
  state:'active'|'pending'|'revoked'; applied:boolean; revision:number|null; check:string
  sources:{mission_id:string; plan_version:number; verdict:string}[]
  video:VideoEvidence|null; impact:Impact|null
}
interface View {
  project_id:string; mission_id:string; plan_version:number|null; current:boolean
  guidance:{version:string; domains:string[]; content:string}|null
  execution:{verdict:string; passed:boolean; reasons:string[]
    steps:{id:string; title:string; proofs:number; matched:number; passed:boolean}[]}|null
  status:'ready'|'stale'|'unavailable'; synced_at:string; items:Rule[]
}
const props = defineProps<{
  missionId?:string|number|null; projectId?:string|number|null; planVersion?:number|string|null
}>()
const panelId = useId()
const mission = computed(() => String(props.missionId ?? '').trim())
const project = computed(() => String(props.projectId ?? '').trim())
const expanded = ref(false)
const loading = ref(false)
const active = ref('')
const error = ref('')
const view = shallowRef<View>()
const domain = (key:string) => {
  const k = asDomain(key)
  return k ? domainTitles[k] : '未分类'
}
const domains = computed(() => view.value?.guidance?.domains?.map(domain).join(' · '))
const applied = computed(() => view.value?.items.filter(r => r.applied).length)
const matched = computed(() => view.value?.execution?.steps.reduce((total,s) => total + s.matched,0))
const groupOf = (r:Rule) => r.applied ? '本版已引用' : r.state === 'pending' ? '待确认 · 尚未生效' :
  mission.value ? '其他已生效规则 · 未核实本版引用' : '已生效规则'
const suggestion = (r:Rule) => r.state === 'active' && r.impact?.status === 'sufficient' &&
  ['optimize','retire'].includes(r.impact.recommendation)
const receipt = (id:string,version:number|null) => '/zhixing-receipts?mission_id=' + encodeURIComponent(id) + '&plan_version=' + version
function sourceLabel(value:string) {
  switch (value) {
    case 'verified': return '已核验'
    case 'blocked': return '未通过'
    case 'superseded': return '已换版'
    case 'cancelled': return '已取消'
    default: return '待核验'
  }
}
function dateText(value:string) {
  const stamp = Date.parse(value)
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleString('zh-CN',{hour12:false}) : ''
}
let request:AbortController|undefined
function clear(){
  request?.abort()
  request = undefined
  active.value = error.value = ''
  loading.value = false
  view.value = undefined
}
function close(){
  expanded.value = false
  clear()
}
function toggle(){
  if (expanded.value) return close()
  expanded.value = true
  void fetchView()
}
async function fetchView(){
  clear()
  const session = localStorage.getItem('jwt_token')
  if (!session) {error.value='请重新登录后查看。';return}
  const version = mission.value && props.planVersion != null && props.planVersion !== '' ? Number(props.planVersion) : undefined
  const params = {mission_id:mission.value || undefined,project_id:project.value || undefined,plan_version:version}
  const current = request = new AbortController()
  loading.value = true
  try {
    const {data} = await apiClient.get<View>('/api/v3/command-center/zhixing/guidance-evidence',
      {params, signal:current.signal, suppressErrorToast:true})
    if (current !== request) return
    if (localStorage.getItem('jwt_token') !== session) return close()
    if (data.mission_id !== mission.value || (project.value && data.project_id !== project.value) ||
        (version != null && data.plan_version !== version) || !Array.isArray(data.items)) {
      error.value = '任务或版本不匹配，请刷新核对。'
      return
    }
    view.value = data
  } catch (e) {
    if (request !== current) return
    const status = (e as {response?:{status?:number}})?.response?.status
    error.value = status === 403 ? '仅图谱所有者可查阅私密规则及视频。' :
      status === 404 ? '未找到本账号下对应的任务与计划版本。' : '暂时无法核对指导依据。'
  } finally {
    if (request === current) loading.value = false
  }
}
function refresh(){
  if (expanded.value) void fetchView()
}
function changed(event:StorageEvent){
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') close()
  else if (event.key === 'zhixing-inbox:v1:1:changed') refresh()
}
watch([mission,project,()=>props.planVersion], close, {flush:'sync'})
onMounted(() => {
  window.addEventListener('storage',changed)
  window.addEventListener('auth-session-updated',close)
  window.addEventListener('pagehide',close)
  window.addEventListener('zhixing-inbox-changed',refresh)
})
onDeactivated(close)
onBeforeUnmount(() => {
  window.removeEventListener('storage',changed)
  window.removeEventListener('auth-session-updated',close)
  window.removeEventListener('pagehide',close)
  window.removeEventListener('zhixing-inbox-changed',refresh)
  close()
})
</script>

<style scoped>
.guidance-evidence {
  --ink:#172a43;--muted:#52667e;--accent:#3354b6;--line:#dbe3f0;
  color:var(--ink);font:14px/1.6 "Microsoft YaHei UI","PingFang SC",system-ui,sans-serif;
  box-sizing:border-box;display:block;min-width:0;max-width:100%;width:100%;margin:12px 0;
  border-radius:12px;border:1px solid var(--line);background:#fff;overflow-wrap:anywhere;
}
.guidance-evidence :is(div,button,details) {box-sizing:border-box;min-width:0}
.guidance-evidence button {cursor:pointer;font:inherit;color:inherit;background:transparent;border:0;text-align:left;padding:0}
.guidance-evidence button:focus-visible,.guidance-evidence :is(a,summary):focus-visible {outline:2px solid var(--accent);outline-offset:2px}
.guidance-evidence .trigger {display:flex;align-items:center;gap:10px;width:100%;padding:11px 13px;background:#f5f8ff;border-radius:12px;color:var(--accent)}
.trigger svg {flex-shrink:0}
.caret {margin-left:auto;font-size:20px;line-height:1}
.body {padding:12px 14px}
.guidance-evidence .rule,.proof {display:block;width:100%;padding:10px 2px;border-top:1px solid var(--line)}
.guidance-evidence .rule:hover,.rule[aria-expanded=true] b {color:var(--accent)}
.spread {display:flex;align-items:center;justify-content:space-between;gap:4px 10px;flex-wrap:wrap}
small {display:block;color:var(--muted);font-size:12px;line-height:1.6}
.body > small {margin-top:10px}
.body p {color:var(--muted);margin:6px 0;font:inherit;font-size:13px;white-space:normal}
.body .text,.original p {white-space:pre-wrap;color:var(--ink)}
.body .check,.audit {margin:10px 0;background:#f3f7fc;border-radius:8px;padding:10px 12px}
.body summary,.body a,.body .action {cursor:pointer;color:var(--accent);text-decoration:none;font-size:13px}
.body :is(summary,a,.action):hover {text-decoration:underline}
.body details {margin:6px 0}
.original p,.sources {max-height:260px;overflow:auto}
.sources a {display:block;padding:6px 0}
.detail {padding:0 0 12px}
.body h4 {margin:16px 0 7px;font-size:13px;font-weight:600;color:var(--muted)}
.body .warning {color:#9c500e;font-size:13px}
.guidance-evidence :deep(.impact) {max-width:100%;overflow-x:auto}
.guidance-evidence :deep(.impact table) {min-width:310px}
.guidance-evidence :deep(.impact small) {display:block;margin-left:0}
.guidance-evidence :deep(.impact :is(th,td)) {padding:5px 4px}
.guidance-evidence :deep(.impact th:first-child) {max-width:104px}
</style>