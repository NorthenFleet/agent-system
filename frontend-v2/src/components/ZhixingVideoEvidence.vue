<template>
  <section class="video-evidence" aria-label="视频来源与验证方法">
    <header class="clip">
      <div class="meta">
        <span>视频来源</span>
        <span :id="spanId" class="span">{{ video.span ? '原片时段 ' + video.span : '时段未标注' }}</span>
      </div>
      <h3>{{ video.title }}</h3>
      <p v-if="video.project_name">适用项目　{{ video.project_name }}</p>
    </header>
    <div class="media-buttons">
      <button class="play-clip" type="button" :aria-expanded="panel === 'clip'" :aria-controls="panelId"
              :aria-describedby="spanId" @click="toggle('clip')">
        <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true"><path d="M5 3v14l12-7z" fill="currentColor"/></svg>
        {{ panel === 'clip' ? '收起片段' : '播放片段' }}
      </button>
      <button class="play-original" type="button" :aria-expanded="panel === 'original'" :aria-controls="panelId"
              :aria-describedby="spanId" @click="toggle('original')">
        <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6">
          <rect x="2" y="4" width="16" height="12" rx="2"/><path d="M5 11h10M9 8v6"/>
        </svg>
        {{ panel === 'original' ? '收起原片' : '原片定位' }}
      </button>
      <button class="read-report" type="button" :aria-expanded="panel === 'report'" :aria-controls="panelId" @click="toggle('report')">
        <svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5">
          <rect x="3" y="2" width="14" height="16" rx="2"/><path d="M6 6h8M6 10h8M6 14h5"/>
        </svg>
        {{ panel === 'report' ? '收起分析' : '查看完整分析' }}
      </button>
    </div>
    <div :id="panelId" v-if="panel" class="media-panel" :aria-busy="loading">
      <p v-if="loading" role="status">{{ loadingText[panel] }}</p>
      <div v-else-if="error" class="failure" role="alert">
        <span>{{ error }}</span>
        <button type="button" @click="openPanel(panel)">重试</button>
      </div>
      <template v-else-if="archive">
        <p class="archive-info">
          <span v-if="archive.span">原片时段 {{ archive.span }}</span>
          <span v-if="archive.clip_duration_ms > 0">片段 {{ seconds(archive.clip_duration_ms) }}</span>
          <span v-if="archive.duration_ms > 0">全片 {{ seconds(archive.duration_ms) }}</span>
          <span v-if="archiveDate">存档于 {{ archiveDate }}</span>
        </p>
        <ZhixingStreamPlayer v-if="panel === 'clip'" :key="'clip-' + ruleId"
                             :sha256="video.sha256" :title="video.title" :clip-rule-id="ruleId"
                             :duration-ms="archive.clip_duration_ms" autoplay />
        <template v-else-if="panel === 'original' && marker">
          <ZhixingStreamPlayer :key="'original-' + ruleId" :sha256="video.sha256" :title="video.title"
                               :duration-ms="archive.duration_ms" :initial-marker="marker" autoplay />
          <p class="original-hint">从标注时段开始，可拖动进度条查看原片的前后内容。</p>
        </template>
        <section v-else-if="panel === 'report'" class="full-analysis" aria-label="完整分析" tabindex="0" v-html="reportHtml" />
      </template>
    </div>
    <dl>
      <dt>画面原文</dt>
      <dd><blockquote>{{ video.quote }}</blockquote></dd>
      <dt>推导依据</dt>
      <dd>{{ video.basis }}</dd>
      <template v-if="reason">
        <dt>提议原因</dt>
        <dd>{{ reason }}</dd>
      </template>
      <dt>确认后的验证方法</dt>
      <dd>{{ video.check }}</dd>
    </dl>
    <footer>
      <span>来源指纹 · SHA-256</span>
      <code>{{ video.sha256 }}</code>
    </footer>
  </section>
</template>

<script lang="ts">
import MarkdownIt from 'markdown-it'

export interface VideoEvidence {
  title:string; sha256:string; span:string; quote:string
  basis:string; check:string; project_name:string
}
interface Archive {
  sha256:string; title:string; span:string; report:string; playable:boolean
  duration_ms:number; clip_duration_ms:number; archived_at:string
}

// Render formatting only. Neither raw HTML nor Markdown may load a resource or navigate.
const markdown = new MarkdownIt({html:false,linkify:false,breaks:true})
markdown.renderer.rules.link_open = markdown.renderer.rules.link_close = () => ''
markdown.renderer.rules.image = (tokens: Array<{content:string}>, i:number) => markdown.utils.escapeHtml(tokens[i].content)
markdown.renderer.rules.table_open = () => '<div class="report-table" tabindex="0"><table>'
markdown.renderer.rules.table_close = () => '</table></div>'
</script>

<script setup lang="ts">
import {computed, onBeforeUnmount, onDeactivated, onMounted, ref, shallowRef, useId, watch} from 'vue'
import apiClient from '@/api/client'
import {parseVideoSpan} from '@/utils/zhixingVideoTime'
import ZhixingStreamPlayer from './ZhixingStreamPlayer.vue'

const props = defineProps<{ruleId:string; video:VideoEvidence; reason:string}>()
const loadingText = {clip:'正在读取对应片段…',original:'正在定位原片时段…',report:'正在读取完整分析…'}
type Panel = keyof typeof loadingText
const panelId = useId()
const spanId = useId()
const panel = ref<Panel>()
const archive = shallowRef<Archive>()
const reportHtml = ref('')
const loading = ref(false)
const error = ref('')
let request: AbortController | undefined
const seconds = (ms:number) => Number((ms / 1000).toFixed(2)) + ' 秒'
const marker = computed(() => {
  const data = archive.value
  if (!data || panel.value !== 'original' || !(data.duration_ms > 0)) return
  const bounds = parseVideoSpan(data.span, data.duration_ms)
  if (bounds) return {id:props.ruleId, title:props.video.title, span:data.span, ...bounds}
})
const archiveDate = computed(() => {
  const stamp = Date.parse(archive.value?.archived_at || '')
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleString('zh-CN',{hour12:false}) : ''
})

function close() {
  request?.abort()
  request = undefined
  loading.value = false
  error.value = reportHtml.value = ''
  archive.value = undefined
  panel.value = undefined
}
function toggle(next:Panel) {
  if (next === panel.value) close()
  else void openPanel(next)
}
async function openPanel(next:Panel) {
  close()
  panel.value = next
  const session = localStorage.getItem('jwt_token')
  if (!session) { error.value = '请重新登录后查看。'; return }
  const current = request = new AbortController()
  const config = {suppressErrorToast:true,signal:current.signal}
  const path = '/api/v3/command-center/zhixing/rules/' + encodeURIComponent(props.ruleId) + '/video'
  const active = () => {
    if (current !== request || current.signal.aborted) return false
    if (localStorage.getItem('jwt_token') !== session) { close(); return false }
    return true
  }
  loading.value = true
  try {
    const {data} = await apiClient.get<Archive>(path,config)
    if (!active()) return
    if (!data?.sha256 || data.sha256 !== props.video.sha256 || data.span !== props.video.span) {
      error.value = '存档与当前规则的来源或时段不一致，请刷新后核对。'
      return
    }
    archive.value = data
    if (next === 'report') {
      if (!data.report?.trim()) { error.value = '此视频暂未存档完整分析。'; return }
      reportHtml.value = markdown.render(data.report)
      return
    }
    if (next === 'original') {
      if (!Number.isSafeInteger(data.duration_ms) || data.duration_ms <= 0) {
        error.value = '此视频暂无可播放的原片，仍可查看完整分析。'
      } else if (!marker.value) {
        error.value = '标注时段无法在原片中定位，请核对时段和原片时长。'
      }
      return
    }
    if (data.playable !== true || !Number.isSafeInteger(data.clip_duration_ms) || data.clip_duration_ms <= 0) {
      error.value = '此片段暂不可播放，仍可查看完整分析。'
    }
  } catch (e) {
    if (!active()) return
    const status = (e as {response?:{status?:number}})?.response?.status
    error.value = status === 401 ? '请重新登录后查看。' : status === 403 ? '当前账号无权查看这份资料。' :
      status === 404 ? '此规则暂无对应存档。' : '资料暂时无法读取，请稍后重试。'
  } finally {
    if (request === current) loading.value = false
  }
}
function sessionChanged(event:StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') close()
}
watch([() => props.ruleId, () => props.video.sha256, () => props.video.span],close,{flush:'sync'})
onMounted(() => {
  window.addEventListener('pagehide',close)
  window.addEventListener('auth-session-updated',close)
  window.addEventListener('storage',sessionChanged)
})
onDeactivated(close)
onBeforeUnmount(() => {
  window.removeEventListener('pagehide',close)
  window.removeEventListener('auth-session-updated',close)
  window.removeEventListener('storage',sessionChanged)
  close()
})
</script>

<style scoped>
.video-evidence {min-width:0;overflow-wrap:anywhere;color:var(--ink);margin:16px 0;font-size:14px;line-height:1.65}
.meta {display:flex;align-items:center;gap:6px 12px;flex-wrap:wrap;color:var(--accent);font-weight:600}
.span {font-size:13px;font-variant-numeric:tabular-nums;background:#f3f4fa;padding:2px 9px;border-radius:6px}
.media-buttons,.failure,.archive-info {display:flex;align-items:center;flex-wrap:wrap;gap:8px}
.media-buttons {margin-top:12px}
button {display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:38px;padding:6px 11px;font:inherit;font-weight:600;color:var(--accent);background:#fff;border:1px solid var(--line);border-radius:9px;cursor:pointer}
button:hover,button:focus-visible {border-color:var(--accent)}
button:focus-visible,.full-analysis:focus-visible {outline:2px solid var(--accent);outline-offset:2px}
.media-buttons button[aria-expanded=true],.media-buttons:not(:has([aria-expanded=true])) .play-clip {background:var(--accent);border-color:var(--accent);color:#fff}
.media-panel {margin-top:12px;min-width:0;padding:12px;background:#f7f8fc;border:1px solid var(--line);border-radius:10px}
.archive-info {gap:2px 12px;margin-bottom:8px;font-variant-numeric:tabular-nums}
.failure {font-size:13px;justify-content:space-between;color:#8e3934}
.failure button {min-height:32px}
.original-hint {margin-top:8px}
.full-analysis {max-height:min(62vh,640px);overflow:auto;min-width:0;background:white;line-height:1.8;border-radius:7px;padding:clamp(10px,2vw,18px)}
.full-analysis :deep(:is(h1,h2,h3,h4,h5,h6)) {font-weight:650;font-size:16px;line-height:1.5;margin:1em 0 .5em}
.full-analysis :deep(h1) {font-size:19px}
.full-analysis :deep(h2) {font-size:17px}
.full-analysis :deep(:first-child) {margin-top:0}
.full-analysis :deep(p) {margin:0 0 .65em}
.full-analysis :deep(:is(ol,ul)) {padding-left:1.5em;margin:.45em 0}
.full-analysis :deep(blockquote) {border-left:3px solid var(--accent);margin:10px 0;padding:6px 10px;background:#f7f8fc}
.full-analysis :deep(pre) {white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6}
.full-analysis :deep(.report-table) {overflow-x:auto;margin:12px 0}
.full-analysis :deep(table) {border-collapse:collapse;width:100%;font-size:13px}
.full-analysis :deep(th),.full-analysis :deep(td) {border:1px solid var(--line);text-align:left;vertical-align:top;min-width:7em;padding:7px 9px}
.full-analysis :deep(th) {background:#f5f5fa;font-weight:600}
@media (max-width:480px) {
  .media-panel {padding:8px}
  .media-buttons button {font-size:13px;padding:6px 9px;min-height:42px}
}
h3 {font-size:16px;margin:5px 0 0}
p,dl,dd,blockquote {margin:0}
p,footer {font-size:13px;color:var(--muted)}
dt {font-weight:600;margin:12px 0 3px}
dd {white-space:pre-wrap}
blockquote {border-left:3px solid var(--accent);background:#f7f8fc;padding:10px 14px}
footer {border-top:1px solid var(--line);margin-top:16px;padding-top:9px}
code {display:block;word-break:break-all;font-family:ui-monospace,monospace;font-size:12px;user-select:all}
</style>
