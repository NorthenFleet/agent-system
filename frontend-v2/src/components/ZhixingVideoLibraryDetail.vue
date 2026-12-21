<template>
  <section class="library-detail" aria-label="视频知识详情" :aria-busy="loading">
    <p v-if="loading" role="status" class="empty">正在读取视频资料…</p>
    <div v-else-if="error" class="empty" role="alert">
      <p>{{ error }}</p>
      <button type="button" class="reload" @click="load">重新读取</button>
    </div>
    <template v-else-if="data">
      <header class="heading">
        <h2>{{ data.title }}</h2>
        <div class="metadata">
          <span>归档于 {{ dateText(data.archived_at) }}</span>
          <span v-if="data.domains.length">{{ data.domains.map(domainName).join('、') }}</span>
          <span v-if="data.rule_count">{{ data.rule_count }} 条规则，{{ data.active_count }} 条已生效</span>
        </div>
      </header>
      <nav ref="navigation" class="tabs" aria-label="查看视频资料">
        <button v-for="item in tabs" :key="item.id" type="button" :aria-pressed="tab === item.id"
                :data-view="item.id" @click="showTab(item.id)">
          <svg v-if="item.id === 'video'" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
            <path fill="currentColor" d="M3 2v12l11-6z"/>
          </svg>
          {{ item.title }}
        </button>
      </nav>

      <section v-if="tab === 'report'" class="analysis" aria-label="完整分析">
        <div v-if="data.reports.length > 1 || headings.length > 1" class="report-tools">
          <label v-if="data.reports.length > 1">分析版本
            <select v-model="reportId" aria-label="选择分析版本">
              <option v-for="(report,i) in data.reports" :key="report.id" :value="report.id">
                第 {{ data.reports.length - i }} 版{{ i === 0 ? '（最新）' : '' }}
              </option>
            </select>
          </label>
          <select v-if="headings.length > 1" aria-label="跳转章节" class="chapters" @change="jump">
            <option value="">跳转章节</option>
            <option v-for="(text,i) in headings" :key="i" :value="i">{{ text }}</option>
          </select>
        </div>
        <div v-if="reportHtml" ref="reportBody" class="markdown" v-html="reportHtml" />
        <p v-else class="empty">暂无完整分析。</p>
      </section>

      <section v-else-if="tab === 'video'" ref="original" class="original" aria-label="原视频">
        <ZhixingVideoPlayer :key="data.sha256" :sha256="data.sha256" :media-size="data.media_size"
                            :title="data.title" :duration-ms="data.duration_ms" :markers="markers"
                            :initial-rule="jumpId" @select-rule="selectedId = $event" />
        <div class="fingerprint"><span>来源指纹 · SHA-256</span><code>{{ data.sha256 }}</code></div>
      </section>

      <section v-else class="related" :aria-label="tab === 'rules' ? '关联规则' : '执行与验收'">
        <p v-if="data.status === 'partial'" class="warning">关联规则可能不完整，请稍后刷新核对。</p>
        <p v-else-if="data.status === 'stale'" class="warning">回执同步延迟，以下为上次同步的记录。</p>
        <p v-else-if="data.status === 'unavailable'" class="warning">规则数据暂不可用，请稍后刷新。</p>
        <p v-if="!data.rules.length && data.status === 'ready'" class="empty">此视频尚未关联规则。</p>
        <template v-if="selected">
          <p v-if="query" class="matches">
            {{ matches.length ? '已定位 ' + matches.length + ' 条匹配规则' : '未找到匹配的规则，以下为全部关联规则。' }}
          </p>
          <div v-if="ordered.length > 1" ref="picker" class="picker" role="group" aria-label="选择关联规则">
            <button v-for="entry in ordered" :key="entry.id" type="button" class="rule-row"
                    :aria-pressed="entry.id === selected.id" @click="selectedId = entry.id">
              <span class="state" :class="entry.state">{{ states[entry.state] }}</span>
              <span class="rule-name">{{ entry.title }}</span>
              <span v-if="entry.video?.span" class="span">{{ entry.video.span }}</span>
            </button>
          </div>

          <article :key="selected.id">
            <div class="rule-meta">
              <span class="state" :class="selected.state">{{ states[selected.state] }}</span>
              <span v-if="selected.state === 'active' || selected.state === 'revoked'">
                V{{ selected.impact?.started_revision || selected.revision }}
              </span>
              <span>{{ scope(selected) }}</span>
              <router-link v-if="selected.state === 'pending'" to="/?confirm=zhixing&source=video">待我确认 →</router-link>
              <router-link v-else-if="hasSuggestion" to="/?confirm=zhixing">待我确认 →</router-link>
            </div>
            <h3>{{ selected.title }}</h3>
            <p class="rule-content">{{ selected.content }}</p>
            <button v-if="selectedMarker" type="button" class="jump-original" @click="showTab('video',selected.id)">
              <svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
                <path fill="currentColor" d="M3 2v12l11-6z"/>
              </svg>
              <span>跳到原片 {{ selectedMarker.span }}</span>
            </button>

            <template v-if="tab === 'rules'">
              <p v-if="selected.state === 'pending'" class="note">尚未生效，需本人逐条确认后才会指导新任务。</p>
              <p v-else-if="selected.state === 'revoked'" class="note">此版本已撤回，保留历史依据和执行记录。</p>
              <button type="button" class="compare" @click="tab = 'impact'">查看执行与验收 →</button>
              <ZhixingVideoEvidence v-if="selected.video && selected.video.sha256 === data.sha256"
                                    :rule-id="selected.id" :video="selected.video" :reason="selected.reason" />
              <p v-else-if="selected.reason" class="note">提议原因　{{ selected.reason }}</p>
            </template>
            <template v-else>
              <p v-if="selected.state === 'pending'" class="note">规则尚未生效，没有启用后的执行与验收样本。</p>
              <p v-else-if="selected.state === 'rejected'" class="note">该候选已驳回，未用于任务指导。</p>
              <p v-else-if="selected.state === 'revoked'" class="note">已撤回，以下仅展示此版本的历史记录。</p>
              <p v-else-if="!selected.impact?.after.n" class="note">此版本启用后暂无可比较的任务回执。</p>
              <ZhixingImpact v-if="comparison" :impact="comparison" :state="selected.state"
                             :date-text="dateText" :source-label="sourceLabel" />
              <p v-else-if="selected.state === 'revoked'" class="note">暂无此版本的对比数据。</p>
              <button type="button" class="compare" @click="tab = 'rules'">查看规则与来源片段 →</button>
            </template>
          </article>
        </template>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import MarkdownIt from 'markdown-it'
import apiClient from '@/api/client'
import { asDomain, domainTitles } from '@/utils/zhixing'
import { parseVideoSpan, type VideoMarker } from '@/utils/zhixingVideoTime'
import ZhixingVideoPlayer from '@/components/ZhixingVideoPlayer.vue'
import ZhixingVideoEvidence, { type VideoEvidence } from '@/components/ZhixingVideoEvidence.vue'
import ZhixingImpact, { type Impact } from '@/components/ZhixingImpact.vue'

const props = defineProps<{sha256:string; rule:string}>()
const tabs = [
  {id:'report',title:'完整分析'}, {id:'rules',title:'关联规则'},
  {id:'impact',title:'执行与验收'}, {id:'video',title:'原视频'}
] as const
const states = {pending:'待确认',active:'已生效',rejected:'已驳回',revoked:'已撤回'}
interface Rule {
  id:string; state:keyof typeof states; revision:number; title:string; content:string; reason:string
  domain:string; project_name:string; project_id:string; mission_type:string
  video?:VideoEvidence; impact?:Omit<Impact,'token'>
}
interface Archive {
  sha256:string; title:string; archived_at:string; duration_ms:number; media_size:number; domains:string[]
  projects:Array<{id:string;name:string}>; summary:string; status:string
  rule_count:number; active_count:number; report_count:number
  reports:Array<{id:string;content:string}>; rules:Rule[]
}

const data = shallowRef<Archive>()
type Tab = typeof tabs[number]['id']
const tab = ref<Tab>('report')
const jumpId = ref('')
const original = ref<HTMLElement>()
const navigation = ref<HTMLElement>()
const error = ref('')
const loading = ref(false)
const selectedId = ref('')
const picker = ref<HTMLElement>()
const reportBody = ref<HTMLElement>()
const reportId = ref('')
const headings = ref<string[]>([])

// Allow structural Markdown. Remove destinations, embedded media and raw HTML.
const markdown = new MarkdownIt({html:false,linkify:false,breaks:true})
markdown.renderer.rules.link_open = markdown.renderer.rules.link_close = () => ''
markdown.renderer.rules.image = (tokens:Array<{content:string}>,index:number) => markdown.utils.escapeHtml(tokens[index]?.content || '')
markdown.renderer.rules.table_open = () => '<div class="report-table" tabindex="0"><table>'
markdown.renderer.rules.table_close = () => '</table></div>'
const reportHtml = computed(() => {
  if (tab.value !== 'report') return ''
  const report = data.value?.reports.find(entry => entry.id === reportId.value)
  return report?.content?.trim() ? markdown.render(report.content) : ''
})
const chapters = () => Array.from(reportBody.value?.querySelectorAll<HTMLElement>('h1,h2,h3') ?? [])
watch(reportHtml,() => {
  headings.value = chapters().map(heading => heading.textContent || '')
},{flush:'post'})
function jump(event:Event) {
  const input = event.target as HTMLSelectElement
  if (!input.value) return
  const heading = chapters()[Number(input.value)]
  input.value = ''
  if (heading) {
    heading.tabIndex = -1
    heading.focus({preventScroll:true})
    heading.scrollIntoView?.({block:'start'})
  }
}

function dateText(value:string) {
  return Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN',{hour12:false}) : '时间未记录'
}
function sourceLabel(value:string) {
  const labels:Record<string,string> = {verified:'已核验',blocked:'未通过',cancelled:'已取消',superseded:'已替代'}
  return Object.prototype.hasOwnProperty.call(labels,value) ? labels[value] || '待核验' : '待核验'
}
function domainName(value:string) {
  if (value === 'unclassified') return '未分类'
  const id = asDomain(value)
  return id ? domainTitles[id] : value
}
function scope(item:Rule) {
  const project = item.project_name || item.video?.project_name ||
    data.value?.projects.find(entry => entry.id === item.project_id)?.name || item.project_id
  const mode = item.mission_type === 'software' ? '代码开发' : item.mission_type === 'document' ? '研发办公' : ''
  return [project,mode,domainName(item.domain)].filter(Boolean).join(' · ')
}
const normalize = (text:string) => text.normalize('NFKC').toLowerCase().trim()
const query = computed(() => normalize(props.rule))
const matches = computed(() => {
  const rules = data.value?.rules || []
  if (!query.value) return []
  const exact = rules.find(item => normalize(item.id) === query.value)
  if (exact) return [exact]
  return rules.filter(item => [item.id,item.title,item.content].some(text => normalize(text).includes(query.value)))
})
const ordered = computed(() => {
  const rules = data.value?.rules || []
  if (!matches.value.length) return rules
  const first = new Set(matches.value)
  return [...first,...rules.filter(item => !first.has(item))]
})
const selected = computed(() => ordered.value.find(item => item.id === selectedId.value) || ordered.value[0])
const markers = computed<VideoMarker[]>(() => {
  const archive = data.value
  if (!archive || !archive.media_size) return []
  const entries:VideoMarker[] = []
  for (const {video,id,title} of archive.rules) {
    if (!id || !video || video.sha256 !== archive.sha256) continue
    const times = parseVideoSpan(video.span,archive.duration_ms)
    if (times) entries.push({id,title,span:video.span,...times})
  }
  return entries.sort((a,b) => a.start - b.start || a.end - b.end)
})
const selectedMarker = computed(() => markers.value.find(marker => marker.id === selected.value?.id))
async function showTab(view:Tab, ruleId = '') {
  jumpId.value = ruleId
  tab.value = view
  if (view !== 'video') return
  await nextTick()
  const panel = original.value
  if (!panel) return
  panel.style.scrollMarginBlockStart = (navigation.value?.offsetHeight || 48) + 'px'
  panel.scrollIntoView?.({block:'start',inline:'nearest'})
}
const hasSuggestion = computed(() => {
  const item = selected.value
  return item?.state === 'active' && ['optimize','retire'].includes(item.impact?.recommendation || '')
})
const comparison = computed<Impact|undefined>(() => {
  const item = selected.value
  const metrics = item?.impact
  if (!item || !metrics || item.state === 'rejected') return
  if (!metrics.before.n && (item.state === 'pending' || !metrics.after.n)) return
  // The shared chart only reads counts and source links. Detail responses omit decision tokens.
  return {...metrics,token:''}
})
function positionRule() {
  selectedId.value = ''
  if (picker.value) picker.value.scrollTop = 0
  if (query.value) void showTab('rules')
}
watch(query,positionRule)

let request:AbortController|undefined
function clear() {
  request?.abort()
  request = undefined
  data.value = undefined
  loading.value = false
  error.value = reportId.value = selectedId.value = jumpId.value = ''
  headings.value = []
}
async function load() {
  clear()
  const sha = props.sha256
  if (!sha) return
  const session = localStorage.getItem('jwt_token')
  if (!session) { error.value = '请登录后查看视频资料。'; return }
  const current = request = new AbortController()
  loading.value = true
  try {
    const {data:archive} = await apiClient.get<Archive>('/api/v3/command-center/zhixing/videos/' + encodeURIComponent(sha),
      {suppressErrorToast:true,signal:current.signal})
    if (current !== request || sha !== props.sha256) return
    if (session !== localStorage.getItem('jwt_token')) { sessionChanged(); return }
    if (archive.sha256 !== sha || !Array.isArray(archive.reports) || !Array.isArray(archive.rules)) throw new Error()
    data.value = archive
    reportId.value = archive.reports[0]?.id || ''
    tab.value = query.value || (!archive.reports.length && archive.rules.length) ? 'rules' :
      archive.reports.length ? 'report' : 'video'
  } catch (e) {
    if (current !== request) return
    const status = (e as {response?:{status?:number}})?.response?.status
    error.value = status === 403 ? '当前账号无权查看此视频。' : status === 404 ? '此视频暂未归档。' : '视频资料暂时无法读取，请稍后重试。'
  } finally {
    if (current === request) loading.value = false
  }
}
function sessionChanged() {
  clear()
  error.value = '登录状态发生变化，请重新读取。'
}
function storage(event:StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') sessionChanged()
}
function restore(event:PageTransitionEvent) { if (event.persisted) void load() }
watch(() => props.sha256,load,{flush:'sync'})
onMounted(() => {
  window.addEventListener('storage',storage)
  window.addEventListener('auth-session-updated',sessionChanged)
  window.addEventListener('pagehide',clear)
  window.addEventListener('pageshow',restore)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('storage',storage)
  window.removeEventListener('auth-session-updated',sessionChanged)
  window.removeEventListener('pagehide',clear)
  window.removeEventListener('pageshow',restore)
  clear()
})
</script>

<style scoped>
.library-detail {
  --ink:#252438; --muted:#68657b; --line:#e8e6f1; --accent:#5943b7;
  min-width:0; color:var(--ink); background:white; font-size:14px; line-height:1.65;
  container-type:inline-size; overflow-wrap:anywhere;
}
.heading,.analysis,.original,.related,.empty {padding-inline:clamp(16px,4cqw,36px)}
.heading {padding-block:clamp(18px,4cqw,30px) 14px}
.heading h2 {margin:0;font-size:clamp(20px,3.4cqw,26px);line-height:1.38;letter-spacing:-.015em}
.metadata,.rule-meta,.report-tools {display:flex;align-items:center;gap:6px 14px;flex-wrap:wrap;color:var(--muted);font-size:13px}
.metadata {margin-top:8px}
.metadata span+span {display:inline-flex;align-items:center;gap:14px}
.metadata span+span::before {content:'';width:3px;height:3px;border-radius:50%;background:#b5afcd;flex:none}
button,select {font:inherit;color:inherit;cursor:pointer}
button {background:none;border:0;padding:0}
button:focus-visible,select:focus-visible,a:focus-visible {outline:2px solid var(--accent);outline-offset:2px}
.tabs {position:sticky;top:0;z-index:1;background:white;display:flex;align-items:stretch;gap:clamp(15px,4cqw,34px);border-bottom:1px solid var(--line);padding-inline:clamp(16px,4cqw,36px)}
.tabs button {display:inline-flex;align-items:center;justify-content:center;gap:4px;font-weight:600;color:var(--muted);padding:10px 0 11px;border-bottom:3px solid transparent;margin-bottom:-1px}
.tabs button[aria-pressed=true] {border-color:var(--accent);color:var(--accent)}
.tabs button:hover,.compare:hover,.rule-row:hover {color:var(--accent)}
.analysis,.original,.related {padding-block:20px 32px}
.report-tools {margin-bottom:18px;gap:10px}
.report-tools label {display:flex;align-items:center;gap:8px}
select {max-width:100%;color:var(--ink);border-radius:8px;padding:7px 9px;border:1px solid var(--line);background:#fff}
.chapters {min-width:110px;width:clamp(130px,37cqw,250px)}
.markdown {min-width:0;font-size:15px;line-height:1.85}
.markdown :deep(:is(h1,h2,h3,h4,h5,h6)) {font-size:16px;line-height:1.55;margin:1.35em 0 .45em;scroll-margin-block-start:64px}
.markdown :deep(h1) {font-size:21px}
.markdown :deep(h2) {font-size:18px;display:flex;gap:10px;align-items:baseline}
.markdown :deep(h2)::before {content:'';width:4px;height:.84em;flex:none;border-radius:3px;background:var(--accent)}
.markdown :deep(p) {margin:0 0 .75em}
.markdown :deep(:is(ol,ul)) {margin:.65em 0;padding-inline-start:1.55em}
.markdown :deep(li) {margin:.28em 0}
.markdown :deep(li)::marker {color:var(--accent)}
.markdown :deep(blockquote) {padding:12px 16px;background:#f7f6fc;border-left:3px solid #a399d5;margin:14px 0}
.markdown :deep(hr) {border:0;border-top:1px solid var(--line);margin:20px 0}
.markdown :deep(pre) {white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;background:#f7f6fc;line-height:1.65}
.markdown :deep(code) {font-size:.9em}
.markdown :deep(.report-table) {overflow-x:auto;margin:14px 0;border:1px solid var(--line);border-radius:10px}
.markdown :deep(table) {border-collapse:collapse;width:100%;font-size:14px;line-height:1.65}
.markdown :deep(th),.markdown :deep(td) {padding:10px 12px;text-align:left;min-width:7em;vertical-align:top}
.markdown :deep(th) {background:#f6f5fc;color:#47405f}
.markdown :deep(td) {border-top:1px solid var(--line)}
.markdown :deep(:first-child) {margin-top:0}
.markdown :deep(:last-child) {margin-bottom:0}
.fingerprint {margin-top:20px;color:var(--muted);font-size:12px;border-top:1px solid var(--line);padding-top:12px}
.fingerprint code {display:block;word-break:break-all;user-select:all}
.empty {text-align:center;margin:0;padding-block:40px;color:var(--muted)}
.reload,.compare,.rule-meta a {color:var(--accent);font-weight:600;text-decoration:none}
.compare {margin:12px 0 4px}
.compare:hover,.rule-meta a:hover,.reload:hover {text-decoration:underline}
.picker {display:grid;max-height:199px;overflow-y:auto;gap:4px;padding:4px;border:1px solid var(--line);border-radius:12px;margin-bottom:20px}
.rule-row {display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:4px 12px;text-align:left;align-items:center;border-radius:8px;padding:9px 11px}
.rule-row[aria-pressed=true] {font-weight:600;background:#f2effc;color:var(--accent)}
.rule-row:focus-visible {outline-offset:-2px}
.span {color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}
.state {padding:2px 9px;border-radius:6px;color:#635e76;background:#f0eff5;font-size:12px;font-weight:600}
.active {color:#11684b;background:#e2f6ed}
.pending {color:#885210;background:#fff1d8}
.rule-meta a {margin-left:auto}
article h3 {font-size:18px;margin:12px 0 6px}
.rule-content {font-size:15px;margin:0;white-space:pre-wrap}
.jump-original {display:inline-flex;align-items:center;gap:6px;max-width:100%;margin-top:12px;padding:7px 12px;border-radius:8px;background:#f2effc;color:var(--accent);font-weight:600;text-align:left;font-variant-numeric:tabular-nums}
.jump-original svg {flex:none}
.jump-original:hover {background:#e9e3fb}
.matches,.note,.warning {font-size:13px;color:var(--muted);margin:8px 0 0}
.matches,.warning {margin:0 0 12px}
.warning {color:#885210}
.related :deep(.impact .tag) {background:#f2effc;color:var(--accent)}
.related :deep(.impact .advice) {background:#f7f6fc}
@container (max-width:520px) {
  .tabs {gap:0;justify-content:space-between;font-size:13px}
  .tabs svg,.metadata span+span::before {display:none}
  .rule-row {grid-template-columns:auto minmax(0,1fr);gap:2px 8px;padding:7px}
  .span {grid-column:2}
  .metadata,.rule-meta {gap:4px 9px;font-size:12px}
  .rule-meta a {margin-left:0}
  .markdown {font-size:14px}
  .related :deep(.impact small) {display:block;font-size:12px;margin:0}
  .related :deep(.impact th),.related :deep(.impact td) {padding:6px 3px;font-size:13px}
}
</style>
