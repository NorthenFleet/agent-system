<template>
  <section class="zhixing" :class="{ 'zhixing-space': dark }" aria-label="知行图谱任务指导">
    <button class="guide-toggle" type="button" :aria-expanded="expanded" :aria-controls="panelId" @click="expanded = !expanded">
      <span class="guide-name">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true">
          <path d="m8 6 8 3M7 8l3 9m2 0 5-5"/>
          <circle cx="5.5" cy="5.5" r="2.5"/><circle cx="18.5" cy="10" r="3"/><circle cx="11" cy="19" r="2.5"/>
        </svg>
        知行图谱
        <small v-if="catalog">v{{ catalog.version }}{{ catalog.status === 'snapshot' ? ' · 快照' : '' }}</small>
      </span>
      <span class="domains" aria-live="polite">
        {{ catalog ? defaultNames : loading ? '读取规则中…' : '规则预览暂不可用' }}
        <b v-if="focus && !defaults.includes(focus)">＋ {{ domainTitles[focus] }}</b>
      </span>
      <span class="guide-action">
        {{ expanded ? '收起' : '查看规则' }}
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
          <path d="m3 6 5 5 5-5"/>
        </svg>
      </span>
    </button>

    <div v-show="expanded" :id="panelId" class="guide-panel">
      <template v-if="catalog && active">
        <p>
          {{ catalog.status === 'snapshot' ? '当前使用图谱快照。' : '' }}擎天柱按任务模式引用默认领域的规则，你还可以补充一个领域。审批和执行权限由智能体系统管理。
        </p>
        <div class="families" role="group" aria-label="浏览领域">
          <button v-for="family in catalog.families" :key="family.id" type="button"
                  :aria-pressed="active.id === family.id" @click="browsing = family.id">
            {{ family.title }}<span v-if="focus === family.id" aria-label="已补充">＋</span>
          </button>
        </div>
        <div class="family-header">
          <strong>{{ active.focus }}</strong>
          <span v-if="defaults.includes(active.id)">默认领域</span>
          <button v-else type="button" class="change-focus" :disabled="disabled" @click="toggleFocus">
            {{ focus === active.id ? '取消补充' : focus ? '改为补充' + active.title : '补充关注' + active.title }}
          </button>
        </div>
        <p>{{ active.question }}{{ active.boundary }}</p>
        <dl>
          <template v-for="item in active.objects" :key="item.name">
            <dt>{{ item.name }}</dt>
            <dd>{{ item.constraint }}。{{ item.permission }}。</dd>
          </template>
        </dl>
        <div class="guide-source">
          <details>
            <summary>通用规则与来源</summary>
            <ul><li v-for="rule in catalog.governance" :key="rule">{{ rule }}</li></ul>
            <small>知行图谱 v{{ catalog.version }} · SHA-256 {{ catalog.sha256 }}</small>
          </details>
          <a class="ontology-source" :href="'http://127.0.0.1:9116/#/ontology/' + active.id" rel="noopener noreferrer" target="_blank"
             title="通过本机 9116 私有连接查看当前图谱，内容可能与快照不同">在知行图谱中查看{{ active.title }} ↗</a>
        </div>
        <div class="receipts-entry">
          <span>规划时参考历史统计，只有已确认的项目规则会加入新任务。每次交付仍需独立验收。</span>
          <span v-if="catalog.source_changed">图谱来源已更新，任务仍使用当前生效的基础指导。</span>
          <a href="/zhixing-rules?view=sync" target="_blank" rel="noopener noreferrer">基础指导同步 ↗</a>
          <a href="/zhixing-receipts" target="_blank" rel="noopener noreferrer">查看智能体回执 ↗</a>
          <a href="/zhixing-rules" target="_blank" rel="noopener noreferrer">规则审核 ↗</a>
        </div>
      </template>
      <p v-else-if="!loading">
        未能读取图谱预览。任务实际引用的规则可在任务详情中核对。
        <button type="button" class="change-focus" @click="load">重试</button>
        <button v-if="focus" type="button" class="change-focus" :disabled="disabled" @click="focus = ''">取消补充</button>
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import apiClient from '@/api/client'
import { asDomain, domainTitles, type MissionMode, type ZhixingCatalog, type ZhixingFocus } from '@/utils/zhixing'

const props = defineProps<{
  mode: MissionMode
  dark?: boolean
  disabled?: boolean
  preview?: ZhixingFocus
  initialDomain?: ZhixingFocus
}>()
const focus = defineModel<ZhixingFocus>({ required: true })
const panelId = useId()
const expanded = ref(false)
const browsing = ref<ZhixingFocus>('')
const catalog = ref<(ZhixingCatalog & {source_changed?:boolean}) | null>(null)
const loading = ref(true)
const defaults = computed(() => catalog.value?.modes[props.mode] ?? [])
const defaultNames = computed(() => defaults.value.map(id => domainTitles[id]).join(' · '))
const active = computed(() => {
  const id = browsing.value || focus.value || defaults.value[0]
  return catalog.value?.families.find(family => family.id === id)
})

// Browsing a domain never alters the draft. Initial selection is reserved for a new task.
watch(() => props.preview, id => {
  if (id) {
    browsing.value = id
    expanded.value = true
  }
}, { immediate: true })
watch(() => props.mode, () => {
  browsing.value = ''
  if (focus.value && defaults.value.includes(focus.value)) focus.value = ''
})

function toggleFocus() {
  const id = active.value?.id
  if (id) focus.value = focus.value === id ? '' : id
}

async function load(recheck:unknown = false) {
  loading.value = true
  try {
    const { data } = await apiClient.get<ZhixingCatalog>('/api/v3/command-center/zhixing', { suppressErrorToast: true })
    if (data.status !== 'live' && data.status !== 'snapshot') return
    if (!Array.isArray(data.families) || !data.families.every(f => asDomain(f.id) && Array.isArray(f.objects))) return
    if (![data.modes.document, data.modes.software].every(ids =>
      Array.isArray(ids) && ids.length && ids.every(id => data.families.some(f => f.id === id))
    )) return
    catalog.value = data
    const id = props.initialDomain
    if (recheck !== true && id && !focus.value && !props.disabled && !defaults.value.includes(id) && data.families.some(f => f.id === id)) {
      focus.value = id
    }
  } catch {
    catalog.value = null
  } finally {
    loading.value = false
  }
}
function recheck() { void load(true) }
onMounted(()=>{ window.addEventListener('zhixing-review-completed',recheck); void load() })
onBeforeUnmount(()=>window.removeEventListener('zhixing-review-completed',recheck))
</script>

<style scoped>
.zhixing {
  --ink: var(--text-primary);
  --sub: var(--text-secondary);
  --accent: var(--view-color);
  --tint: var(--view-color-soft);
  --line: var(--line-color);
  --pad: 14px;
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: 8px;
  text-align: left;
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.zhixing-space {
  --ink: #f4f0ff;
  --sub: #c5bfd3;
  --accent: #cbb5ff;
  --tint: rgba(164, 125, 249, .12);
  --line: rgba(194, 173, 233, .17);
  --pad: clamp(14px, 3vw, 22px);
  border-width: 1px 0 0;
  border-radius: 0;
  background: rgba(145, 102, 235, .07);
}
button { color: inherit; font: inherit; cursor: pointer; border: 0; background: none; }
button:disabled { opacity: .65; cursor: default; }
button:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.guide-toggle {
  display: grid;
  grid-template-columns: auto 1fr auto;
  gap: 5px 18px;
  align-items: center;
  width: 100%;
  padding: 11px var(--pad);
  text-align: left;
}
.guide-name, .guide-action { display: inline-flex; align-items: center; gap: 7px; color: var(--accent); }
.guide-name { font-weight: 650; }
small { font-weight: 400; color: var(--sub); font-size: 11px; }
.guide-action { font-size: 12px; gap: 4px; }
.guide-toggle[aria-expanded=true] .guide-action svg { transform: rotate(180deg); }
.domains, .family-header span { color: var(--sub); font-size: 12px; }
.domains b { font-weight: 550; margin-left: 4px; color: var(--accent); }
.guide-panel { padding: 0 var(--pad) 14px; }
p { margin: 0; color: var(--sub); }
.families { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
.families button { padding: 5px 14px; border: 1px solid var(--line); border-radius: 6px; }
.families button[aria-pressed=true] { border-color: var(--accent); color: var(--accent); background: var(--tint); }
.family-header { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 16px; justify-content: space-between; margin-bottom: 5px; min-height: 32px; }
.change-focus { border-radius: 6px; padding: 5px 10px; font-size: 12px; background: var(--tint); color: var(--accent); }
.change-focus:hover:not(:disabled) { text-decoration: underline; }
button:hover:not(:disabled) { background: var(--tint); }
dl { display: grid; grid-template-columns: auto 1fr; gap: 6px 14px; margin: 10px 0; }
dt { font-weight: 600; }
dd { margin: 0; color: var(--sub); }
.guide-source { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 14px; align-items: start; border-top: 1px solid var(--line); padding-top: 9px; }
.guide-source a { color: var(--accent); font-size: 12px; text-decoration: none; }
.guide-source a:hover { text-decoration: underline; }
.receipts-entry { display:flex; gap:6px 14px; align-items:baseline; justify-content:space-between; flex-wrap:wrap; padding-top:9px; color:var(--sub); font-size:12px; }
.receipts-entry a { color:var(--accent); text-decoration:none; }
.receipts-entry a:hover { text-decoration:underline; }
.guide-source:has(details[open]) { grid-template-columns: 1fr; }
summary { cursor: pointer; color: var(--accent); font-size: 12px; }
ul { margin: 6px 0; padding-left: 19px; }
@media (max-width: 570px) {
  .guide-source { grid-template-columns: 1fr; }
  .guide-toggle { grid-template-columns: 1fr auto; gap: 1px 5px; padding-block: 8px; }
  .guide-action { grid-area: 1 / 2; }
  .domains { grid-column: 1 / -1; padding-left: 26px; }
  .families button { padding-inline: 9px; }
  dl { display: block; }
  dt { margin-top: 7px; }
}
</style>
