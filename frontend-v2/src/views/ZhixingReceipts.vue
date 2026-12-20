<template>
  <main class="zx">
    <header class="top">
      <div class="frame spread">
        <a :href="graphHome" class="brand" rel="noreferrer"><span>◈</span>知行图谱</a>
        <nav aria-label="应用切换">
          <router-link to="/zhixing-rules">规则审核</router-link>
          <a :href="graphHome" rel="noreferrer">返回图谱</a>
          <router-link to="/">返回智能体</router-link>
        </nav>
      </div>
    </header>

    <div class="frame content">
      <div class="spread heading">
        <div>
          <h1>实例与证据</h1>
          <p>从智能体任务追溯执行结果、交付物和验收依据。</p>
        </div>
        <div class="sync">
          <div role="status">
            <strong :class="['signal', status]">{{ stateLabel }}</strong>
            <small>{{ syncedAt ? '上次同步 ' + dateText(syncedAt) : '每 30 秒自动刷新' }}</small>
          </div>
          <button type="button" :disabled="loading" @click="refresh">{{ loading ? '刷新中…' : '刷新' }}</button>
        </div>
      </div>
      <p v-if="status === 'stale'" class="warn" role="alert">同步延迟。以下是上次记录，恢复同步前请到源任务核对最新结论。</p>
      <p v-if="error" class="warn" role="alert">{{ error }}</p>

      <section v-if="status !== 'unavailable'" aria-label="回执列表与明细">
        <div class="filters box">
          <label>项目
            <select v-model="project" @change="clearSelection">
              <option value="">全部项目</option>
              <option v-for="[id, name] in projects" :key="id" :value="id">{{ name }}</option>
            </select>
          </label>
          <label>领域
            <select :value="domain" @change="changeDomain">
              <option value="">全部领域</option>
              <option v-for="(title, id) in domainTitles" :key="id" :value="id">{{ title }}</option>
            </select>
          </label>
          <label>验收状态
            <select v-model="filter" @change="clearSelection">
              <option value="">全部状态</option>
              <option v-for="(label, key) in verdictNames" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
          <button class="plain" type="button" @click="resetFilters">重置筛选</button>
        </div>

        <div v-if="!rows.length" class="box empty">
          <h2>{{ items.length ? '没有匹配的回执' : '尚无执行回执' }}</h2>
          <p>{{ items.length ? '可切换项目、领域或验收状态。' : '智能体完成执行或记录验收结果后，回执会自动出现在这里。' }}</p>
        </div>
        <div v-else class="layout">
          <aside class="box sidebar" aria-label="任务版本">
            <div class="spread">
              <h2>任务回执</h2>
              <small>{{ missionCount }} 项任务 · {{ rows.length }} 个版本</small>
            </div>
            <div class="counts">
              <span v-for="item in counts" :key="item.key"><i :class="item.key"></i>{{ item.label }} {{ item.count }}</span>
            </div>
            <button v-for="entry in pageRows" :key="identity(entry)" type="button"
                    :aria-current="active && identity(active) === identity(entry) ? 'true' : undefined"
                    class="row-btn" @click="select(entry)">
              <span class="spread">
                <span class="version">计划 V{{ entry.plan_version }}{{ entry.current ? '' : ' · 历史' }}</span>
                <span :class="['badge', verdict(entry)]">{{ verdictNames[verdict(entry)] }}</span>
              </span>
              <strong>{{ text(entry.title) || '未命名任务' }}</strong>
              <small>{{ projectLabel(entry) }} · {{ dateText(entry.updated_at) }}</small>
            </button>
            <div v-if="pages > 1" class="spread pager">
              <button type="button" :disabled="page <= 1" @click="page--">上一页</button>
              <small>{{ page }} / {{ pages }}</small>
              <button type="button" :disabled="page >= pages" @click="page++">下一页</button>
            </div>
          </aside>

          <article v-if="active" :key="identity(active)" ref="detail" tabindex="-1" class="box detail">
            <div class="spread">
              <span class="eyeline">{{ projectLabel(active) }} · {{ modeLabel(active.mission_type) }}</span>
              <router-link :to="{path: '/command-center', query: {mission_id: active.mission_id}}">查看源任务 →</router-link>
            </div>
            <h2>{{ text(active.title) || '未命名任务' }}</h2>
            <div class="meta">
              <label v-if="versions.length > 1">计划版本
                <select :value="active.plan_version" @change="changeVersion">
                  <option v-for="v in versions" :key="v.plan_version" :value="v.plan_version">V{{ v.plan_version }} · {{ v.current ? '当前' : '历史' }}</option>
                </select>
              </label>
              <span v-else>计划 V{{ active.plan_version }}</span>
              <span>{{ active.current ? '当前版本' : '历史版本，仅供追溯' }}</span>
              <span>计划审批 · {{ stateName(active.approval_status) }}</span>
              <span>{{ dateText(active.updated_at) }}</span>
            </div>

            <div class="chain" aria-label="规则、任务与验收关系">
              <div>
                <small>图谱指导</small>
                <strong v-if="active.graph.bound">v{{ text(active.graph.version) }}</strong>
                <strong v-else>未绑定图谱</strong>
                <span>{{ active.graph.bound ? domainLabel(active) : '仅记录执行事实' }}</span>
              </div>
              <div>
                <small>任务执行</small>
                <strong>{{ stateName(active.status) }}</strong>
                <span>{{ finished }} / {{ active.steps.length }} 步完成</span>
              </div>
              <div>
                <small>验收证据</small>
                <strong>{{ evidenceCount }} 条</strong>
                <span>{{ matchedCount }} 条匹配本次执行</span>
              </div>
              <div>
                <small>交付判定</small>
                <strong :class="verdict(active)">{{ verdictNames[verdict(active)] }}</strong>
                <span>{{ gateText(active.delivery) }}</span>
              </div>
            </div>
            <p v-if="!active.graph.bound" class="note">此版本没有关联图谱指导，历史结果不会追认成图谱指导下的执行。</p>
            <p v-else-if="active.graph.rules?.length" class="note">
              本次执行采用了第 {{ active.graph.rules_revision }} 版图谱中的 {{ active.graph.rules.length }} 条已确认项目规则。
              <router-link to="/zhixing-rules">查看规则与审核记录</router-link>
            </p>
            <p class="summary">{{ text(active.summary) || '还没有任务结果摘要。' }}</p>
            <ul v-if="reasons.length" :class="['reasons', { confirmed: verdict(active) === 'verified' }]">
              <li v-for="(reason, i) in reasons" :key="i">{{ reason }}</li>
            </ul>
            <details>
              <summary>验收门禁与图谱来源</summary>
              <dl>
                <dt>任务编号</dt><dd>{{ text(active.mission_id) }}</dd>
                <template v-if="active.result_event_id"><dt>结果事件</dt><dd>{{ text(active.result_event_id) }}</dd></template>
                <dt>交付门禁</dt><dd>{{ gateDetail(active.delivery) }}</dd>
                <template v-if="active.graph.bound">
                  <dt>图谱版本</dt><dd>v{{ text(active.graph.version) }} · {{ domainLabel(active) }}</dd>
                  <template v-if="active.graph.rules?.length">
                    <dt>项目规则</dt><dd>第 {{ active.graph.rules_revision }} 版 · {{ active.graph.rules.map(r => r.slice(0,12)).join(' · ') }}</dd>
                  </template>
                  <dt>SHA-256</dt><dd><code>{{ digest(active.graph.sha256) }}</code></dd>
                </template>
              </dl>
            </details>

            <div class="spread steps-heading">
              <h3>步骤与证据</h3>
              <small>执行完成还需核对验收门禁和证据</small>
            </div>
            <p v-if="!active.steps.length" class="note">此版本没有已记录的执行步骤。</p>
            <section v-for="(step, index) in active.steps.slice(0, shownSteps)" :key="step.id" class="step">
              <button type="button" class="step-btn" :aria-expanded="expanded === step.id" @click="openStep(step.id)">
                <span class="ordinal">{{ index + 1 }}</span>
                <span class="step-name">
                  <strong>{{ text(step.title) || '未命名步骤' }}</strong>
                  <small>{{ text(step.agent_id) || '未记录执行者' }} · {{ step.attempt ? '第 ' + step.attempt + ' 次尝试' : '未执行' }} · {{ step.artifacts.length }} 个产物 · {{ step.evidence.length }} 条证据</small>
                </span>
                <span class="step-status">{{ stateName(step.status) }}<small>{{ gateText(step.gate) }}</small></span>
                <span aria-hidden="true" class="chevron">⌄</span>
              </button>
              <div v-if="expanded === step.id" class="step-body">
                <p class="summary">{{ text(step.summary) || '没有执行摘要。' }}</p>
                <dl>
                  <dt>执行批次</dt><dd>{{ text(step.work_run_id) || '未记录' }}</dd>
                  <template v-if="step.result_hash"><dt>结果摘要值</dt><dd><code>{{ digest(step.result_hash) }}</code></dd></template>
                  <dt>完成时间</dt><dd>{{ dateText(step.completed_at) }}</dd>
                  <dt>执行门禁</dt><dd>{{ gateDetail(step.gate) }}</dd>
                </dl>
                <ul v-if="step.gate?.blockers?.length" class="reasons">
                  <li v-for="(blocker, i) in step.gate.blockers" :key="i">{{ text(blocker) }}</li>
                </ul>
                <h4>交付物 · {{ step.artifacts.length }}</h4>
                <p v-if="!step.artifacts.length" class="note">没有关联的交付物。</p>
                <div v-for="(a, i) in step.artifacts.slice(0, shownArtifacts)" :key="a.id" class="record">
                  <b>产物 {{ i + 1 }} · {{ text(a.title) || text(a.artifact_type) || '未命名产物' }}</b>
                  <small>{{ text(a.artifact_type) }} · {{ text(a.id) }}</small>
                  <small v-if="a.work_run_id && a.work_run_id !== step.work_run_id" class="blocked">执行批次不一致</small>
                  <small v-else-if="a.matched === false" class="pending">未与本次执行绑定</small>
                  <small>内容摘要 <code>{{ digest(a.content_hash) }}</code></small>
                </div>
                <button v-if="step.artifacts.length > shownArtifacts" class="more" type="button" @click="shownArtifacts += chunk">显示更多产物</button>
                <h4>验收证据 · {{ step.evidence.length }}</h4>
                <p v-if="!step.evidence.length" class="note">没有验收证据，不能据此判定通过。</p>
                <div v-for="(e, i) in step.evidence.slice(0, shownEvidence)" :key="e.id" class="record">
                  <div class="spread">
                    <b>证据 {{ i + 1 }} · {{ text(e.evidence_type) || '未分类' }}</b>
                    <span :class="['badge', e.matched ? 'linked' : 'pending']">{{ e.matched ? '已匹配' : '未匹配' }}</span>
                  </div>
                  <p>{{ text(e.summary) || '没有证据摘要。' }}</p>
                  <small>{{ artifactRelation(step, e.artifact_id) }} · {{ dateText(e.collected_at) }}</small>
                  <small v-if="e.requirement_id">对应要求 · {{ text(e.requirement_id) }}</small>
                  <small>{{ text(e.id) }} · 指纹 <code>{{ digest(e.fingerprint) }}</code></small>
                </div>
                <button v-if="step.evidence.length > shownEvidence" class="more" type="button" @click="shownEvidence += chunk">显示更多证据</button>
              </div>
            </section>
            <button v-if="active.steps.length > shownSteps" class="more" type="button" @click="shownSteps += chunk">显示更多步骤</button>
          </article>
          <section v-else class="box empty">
            <h2>未找到该任务版本</h2>
            <p>当前筛选或账号范围内没有对应的回执。</p>
            <button type="button" @click="resetFilters">查看全部回执</button>
          </section>
        </div>
      </section>
      <footer>当前账号可见 · 只读回执 · 每 30 秒自动刷新</footer>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import apiClient from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { asDomain, domainTitles } from '@/utils/zhixing'

const graphHome = 'http://127.0.0.1:9116/#/definition/static'
const verdictNames = { verified: '已核验', pending: '待核验', blocked: '未通过', cancelled: '已取消', superseded: '已替代' }
type Verdict = keyof typeof verdictNames
type Gate = {id: string; status: string; enforced: boolean; accepted: boolean; mode: string; score: number; blockers: string[]; evaluated_at: string}
interface Step {
  id: string; title: string; status: string; agent_id: string; attempt: number
  work_run_id: string; summary: string; completed_at: string; gate: Gate | null
  result_hash?: string
  artifacts: Array<{id: string; title: string; artifact_type: string; content_hash: string; work_run_id: string; matched?: boolean}>
  evidence: Array<{id: string; evidence_type: string; summary: string; artifact_id: string; fingerprint: string; collected_at: string; matched: boolean; requirement_id?: string}>
}
interface Receipt {
  mission_id: string; title: string; project_id: string; project_name: string; mission_type: string
  status: string; approval_status: string; plan_version: number; current: boolean
  updated_at: string; summary: string; verdict: Verdict; reasons: string[]
  graph: {version: string; sha256: string; domains: string[]; bound: boolean; rules_revision?:number; rules?:string[]}
  delivery: Gate | null; steps: Step[]; result_event_id?: string
}
interface Feed {synced_at: string; status: 'ready' | 'stale' | 'unavailable'; items: Receipt[]}

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const account = computed(() => auth.user?.id == null ? '' : String(auth.authMode) + '/' + auth.user.id)
const items = shallowRef<Receipt[]>([])
const status = ref<Feed['status']>('unavailable')
const syncedAt = ref('')
const loading = ref(false)
const error = ref('')
const stateLabel = computed(() => loading.value && !syncedAt.value ? '正在读取' :
  ({ready: '同步正常', stale: '同步延迟', unavailable: '暂不可用'})[status.value])
const project = ref('')
const domain = computed(() => asDomain(route.query.domain))
const filter = ref<Verdict | ''>('')
const page = ref(1)
const chunk = 8
const shownSteps = ref(chunk)
const shownEvidence = ref(chunk)
const shownArtifacts = ref(chunk)
const expanded = ref('')
const detail = ref<HTMLElement>()
const identity = (r: Receipt) => r.mission_id + ':' + r.plan_version

// Render prose only. A receipt never supplies link targets, HTML or source file locations.
function text(value: unknown) {
  if (typeof value !== 'string') return ''
  if (/(?:[a-z]:[\\/]|[\\/]{2}|(?:^|[\s"'（(=：:])(?:~|\.\.?)?\/[\w.\u4e00-\u9fff-]|[a-z][\w+.-]*:\/\/|javascript:|data:|<[/!]?[a-z][^>]*>)/i.test(value)) {
    return '含路径或标记，详见源任务'
  }
  return value.trim().slice(0, 1600)
}
const digest = (value: string) => /^(?:sha256:)?[a-f0-9]{32,128}$/i.test(value) ? value : '未记录'
const projectLabel = (r: Receipt) => text(r.project_name) || text(r.project_id) || '未关联项目'
const modeLabel = (mode: string) => mode === 'software' ? '代码开发' : mode === 'document' ? '研发办公' : '其他任务'
function domainLabel(r: Receipt) {
  return r.graph.domains.map(asDomain).map(id => id && domainTitles[id]).filter(Boolean).join(' · ') || '未标注领域'
}
const dateFormat = new Intl.DateTimeFormat('zh-CN', {year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false})
function dateText(value: string) {
  const time = Date.parse(value)
  return Number.isFinite(time) ? dateFormat.format(time) : '未记录'
}
const stateLabels: Record<string, string> = {
  completed: '已完成', failed: '执行失败', waiting_feedback: '待反馈', awaiting_approval: '待审批',
  draft: '草稿', ready: '待执行', running: '执行中', cancelled: '已取消', planning: '规划中',
  received: '已接收', pending: '待审批', evaluating: '评估中', blocked: '已阻断', dispatching: '分派中',
  approved: '已批准', rejected: '已驳回', superseded: '已替代', skipped: '已跳过', not_required: '无需审批'
}
const stateName = (value: string) => Object.hasOwn(stateLabels, value) ? stateLabels[value] : '未确认'
function gateText(g: Gate | null) {
  if (!g) return '无门禁记录'
  const scope = g.enforced ? '强制' : '观察'
  const result = g.status === 'blocked' || !g.accepted ? '阻断项' :
    g.status === 'pass' && !g.blockers.length ? '无阻断项' : '需复核'
  return scope + ' · ' + result
}
function gateDetail(g: Gate | null) {
  return g ? [gateText(g), text(g.mode), Number.isFinite(g.score) ? g.score + ' 分' : '', dateText(g.evaluated_at), text(g.id)].filter(Boolean).join(' · ') : gateText(g)
}
function artifactRelation(step: Step, id: string) {
  const index = id ? step.artifacts.findIndex(a => a.id === id) : -1
  return index < 0 ? (id ? '未找到对应产物' : '无关联产物') : '关联产物 ' + (index + 1)
}
function verdict(r: Receipt): Verdict {
  if (!r.current || r.verdict === 'superseded') return 'superseded'
  if (r.verdict === 'cancelled' || r.status === 'cancelled') return 'cancelled'
  if (r.verdict === 'blocked') return 'blocked'
  // A gate or a completed step by itself never upgrades the server's verdict.
  const passed = (gate: Gate | null) => gate?.enforced && gate.accepted && gate.status === 'pass' &&
    (gate.mode === 'pilot' || gate.mode === 'strict') && !gate.blockers.length
  if (r.verdict !== 'verified' || status.value !== 'ready' || r.status !== 'completed' || r.approval_status !== 'approved' ||
      !passed(r.delivery) || !r.steps.length || !r.steps.every(s => s.status === 'completed' && passed(s.gate) &&
        s.evidence.some(e => e.matched)) || !r.steps.some(s => s.artifacts.some(a => a.matched !== false))) return 'pending'
  return 'verified'
}

const projectKey = (r: Receipt) => r.project_id || '__no_project__'
const projects = computed(() => new Map(items.value.map(r => [projectKey(r), projectLabel(r)] as const)))
const rows = computed(() => items.value.filter(r =>
  (!project.value || projectKey(r) === project.value) &&
  (!domain.value || r.graph.domains.includes(domain.value)) &&
  (!filter.value || verdict(r) === filter.value)))
const missionCount = computed(() => new Set(rows.value.map(r => r.mission_id)).size)
const counts = computed(() => {
  const totals = new Map<Verdict, number>()
  for (const r of rows.value) {
    const v = verdict(r)
    totals.set(v, (totals.get(v) || 0) + 1)
  }
  return Array.from(totals, ([key, count]) => ({ key, count, label: verdictNames[key] }))
})
const pages = computed(() => Math.max(1, Math.ceil(rows.value.length / chunk)))
const pageRows = computed(() => rows.value.slice((page.value - 1) * chunk, page.value * chunk))
const active = computed(() => {
  const id = route.query.mission_id
  if (!id) return rows.value[0]
  const versions = rows.value.filter(r => r.mission_id === id)
  return route.query.plan_version ? versions.find(r => String(r.plan_version) === route.query.plan_version)
    : versions.find(r => r.current) || versions[0]
})
const versions = computed(() => rows.value.filter(r => r.mission_id === active.value?.mission_id)
  .sort((a, b) => b.plan_version - a.plan_version))
const finished = computed(() => active.value?.steps.filter(s => s.status === 'completed').length || 0)
const evidenceCount = computed(() => active.value?.steps.reduce((n, s) => n + s.evidence.length, 0) || 0)
const matchedCount = computed(() => active.value?.steps.reduce((n, s) => n + s.evidence.filter(e => e.matched).length, 0) || 0)
const reasons = computed(() => {
  const selected = active.value
  if (!selected) return []
  if (selected.verdict === 'verified' && verdict(selected) === 'pending') return ['需重新核对门禁和证据记录。']
  return [...new Set([...selected.reasons, ...(selected.delivery?.blockers || [])].map(text).filter(Boolean))]
})

watch(pages, n => { page.value = Math.min(page.value, n) })
watch(() => active.value && identity(active.value), () => {
  const selected = active.value
  page.value = selected ? Math.floor(rows.value.indexOf(selected) / chunk) + 1 : 1
  shownSteps.value = shownArtifacts.value = shownEvidence.value = chunk
  expanded.value = selected?.steps[0]?.id || ''
})
function openStep(id: string) {
  expanded.value = expanded.value === id ? '' : id
  shownArtifacts.value = shownEvidence.value = chunk
}
async function select(entry: Receipt) {
  await router.replace({ query: { domain: domain.value || undefined, mission_id: entry.mission_id, plan_version: String(entry.plan_version) } })
  await nextTick()
  if (window.innerWidth <= 800) detail.value?.focus()
}
function changeVersion(event: Event) {
  const selected = versions.value.find(v => String(v.plan_version) === (event.target as HTMLSelectElement).value)
  if (selected) void select(selected)
}
function clearSelection() {
  page.value = 1
  void router.replace({ query: { domain: domain.value || undefined } })
}
function changeDomain(event: Event) {
  page.value = 1
  void router.replace({ query: { domain: asDomain((event.target as HTMLSelectElement).value) || undefined } })
}
function resetFilters() {
  project.value = filter.value = ''
  page.value = 1
  void router.replace({ query: {} })
}

let request: AbortController | undefined
let timer: number | undefined
let mounted = false
function clearData() {
  request?.abort()
  request = undefined
  items.value = []
  syncedAt.value = ''
  status.value = 'unavailable'
  loading.value = false
}
function sessionChanged() {
  clearData()
  project.value = filter.value = ''
  page.value = 1
  if (mounted) void refresh()
}
function storageChanged(event: StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') sessionChanged()
}
async function refresh() {
  if (!mounted || loading.value) return
  const owner = account.value
  const token = localStorage.getItem('jwt_token')
  if (!owner || !token) {
    clearData()
    error.value = '当前会话不可用，请重新登录。'
    return
  }
  const current = new AbortController()
  request = current
  loading.value = true
  error.value = ''
  try {
    const {data} = await apiClient.get<Feed>('/api/v3/command-center/zhixing/receipts', {
      suppressErrorToast: true, signal: current.signal
    })
    if (request !== current) return
    if (owner !== account.value || token !== localStorage.getItem('jwt_token')) {
      clearData()
      return
    }
    if (!['ready', 'stale'].includes(data.status) || !Array.isArray(data.items)) throw new Error()
    items.value = data.items
    syncedAt.value = data.synced_at
    status.value = data.status
  } catch {
    if (request !== current) return
    clearData()
    error.value = '暂时无法读取回执。请检查当前会话或稍后刷新。'
  } finally {
    if (request === current) {
      request = undefined
      loading.value = false
    }
  }
}
function visibility() {
  if (document.visibilityState === 'visible') void refresh()
}
watch(account, sessionChanged, { flush: 'sync' })
onMounted(() => {
  mounted = true
  window.addEventListener('auth-session-updated', sessionChanged)
  window.addEventListener('storage', storageChanged)
  document.addEventListener('visibilitychange', visibility)
  window.addEventListener('pagehide', clearData)
  window.addEventListener('pageshow', visibility)
  timer = window.setInterval(visibility, 30000)
  void refresh()
})
onBeforeUnmount(() => {
  mounted = false
  window.clearInterval(timer)
  window.removeEventListener('auth-session-updated', sessionChanged)
  window.removeEventListener('storage', storageChanged)
  document.removeEventListener('visibilitychange', visibility)
  window.removeEventListener('pagehide', clearData)
  window.removeEventListener('pageshow', visibility)
  clearData()
})
</script>

<style scoped>
.zx {
  --ink: #17233d; --muted: #536580; --line: #dfe6f1; --accent: #334fc7;
  height: 100vh; height: 100dvh; overflow: auto;
  color: var(--ink); background: #f4f6fa; text-align: left; overflow-wrap: anywhere;
  font: 14px/1.65 "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;
}
.zx *, .zx *::before, .zx *::after { box-sizing: border-box; min-width: 0 }
h1, h2, h3, h4, p, dl, dd, ul { margin: 0 }
h1, h2, h3, h4, b, strong { font-weight: 650; line-height: 1.45 }
h1 { font-size: 26px }
h2 { font-size: 18px }
h3 { font-size: 16px }
h4 { font-size: 14px; margin-top: 16px }
a, summary { color: var(--accent); text-decoration: none }
a:hover, summary:hover { text-decoration: underline }
button, summary, select { cursor: pointer; font: inherit }
button, select { border: 1px solid #d1dbec; background: white; padding: 7px 12px; border-radius: 8px; color: var(--ink) }
button:disabled { cursor: default; opacity: .5 }
button:not(:disabled):hover { background: #f1f5ff; color: var(--accent) }
:focus-visible { outline: 3px solid #7795fc; outline-offset: 2px }
small, .note, footer { display: block; font-size: 12px; color: var(--muted) }
.frame { max-width: 1256px; margin: auto; padding-inline: clamp(16px, 3vw, 40px) }
.spread, .meta, .sync, nav, .brand, .counts, .filters { display: flex; gap: 8px 14px; align-items: center; flex-wrap: wrap }
.spread { justify-content: space-between }
.top { background: #151d32; color: white }
.top .frame { min-height: 66px; padding-block: 12px }
.brand { font-size: 19px; font-weight: 650; color: white; gap: 10px; white-space: nowrap }
.brand span { display: grid; place-items: center; border-radius: 9px; background: #3153ee; width: 36px; height: 36px; font-size: 23px }
nav a { color: #dce5ff; font-size: 13px; white-space: nowrap }
nav a+a { padding-left: 14px; border-left: 1px solid #4f5e7a }
.heading { margin-block: 24px 18px }
.heading p { margin-top: 4px; color: var(--muted) }
.sync { font-size: 13px }
.signal { display: inline-flex; align-items: center; gap: 6px; color: #986120 }
.signal::before, i { display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: currentColor; content: '' }
.signal.ready, .verified { color: #117854; --pill: #e6f7ef }
.blocked, .signal.unavailable { color: #a43d29; --pill: #fcece8 }
.pending { color: #925609; --pill: #fff3d9 }
.superseded, .cancelled { color: #61738b; --pill: #eff2f7 }
.linked { color: var(--accent); --pill: #e8eeff }
.warn, .reasons { color: #7c4b0e; background: #fff5e2; padding: 10px 14px; border-radius: 8px; margin-bottom: 14px; font-size: 13px }
.box { border: 1px solid var(--line); border-radius: 12px; background: white; padding: 20px }
.filters { padding-block: 13px; margin-bottom: 16px; gap: 14px 22px }
.filters label { color: var(--muted); font-size: 13px; display: flex; align-items: center; gap: 9px; white-space: nowrap }
.filters label:first-child { flex: 1 1 235px }
.filters select { flex: 1; width: 132px; text-overflow: ellipsis }
.plain { border: none; color: var(--accent); font-size: 13px }
.layout { display: grid; grid-template-columns: minmax(285px, .43fr) minmax(0, 1fr); gap: 16px; align-items: start }
.sidebar { padding: 16px }
.counts { margin: 9px 0 16px; font-size: 12px; color: var(--muted) }
.counts i { margin-right: 5px }
.row-btn { text-align: left; display: block; width: 100%; padding: 12px; border: 1px solid transparent; border-top-color: var(--line); border-radius: 0 }
.row-btn[aria-current] { border-color: #95aaff; border-radius: 9px; background: #f1f5ff; box-shadow: inset 3px 0 #4362db }
.row-btn[aria-current]+.row-btn { border-top-color: transparent }
.row-btn strong { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; margin-block: 5px }
.row-btn small { white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.version, .meta, .eyeline { color: var(--muted); font-size: 12px }
.badge { display: inline-block; background: var(--pill, #f0f3fa); padding: 2px 9px; font-size: 12px; border-radius: 20px; font-weight: 600 }
.pager { margin-top: 14px; font-size: 12px }
.detail { padding: clamp(16px, 2vw, 26px) }
.detail a { font-size: 13px }
.detail h2 { margin-block: 9px; font-size: 21px }
.meta select { padding: 3px 5px }
.chain { display: grid; grid-template-columns: repeat(4, 1fr); gap: 18px; margin-block: 18px; font-variant-numeric: tabular-nums }
.chain>div { background: #f5f7fd; border: 1px solid #dee6f7; border-radius: 9px; padding: 11px; position: relative }
.chain>div:first-child { background: #edf2ff; border-color: #cbd7ff }
.chain>div+div::before { content: '→'; position: absolute; color: #6580c5; top: 50%; left: -17px; transform: translateY(-50%); font-size: 14px }
.chain strong { display: block; margin-block: 6px 3px; font-size: 16px }
.chain span { font-size: 12px; color: var(--muted) }
.summary { margin-block: 10px; white-space: pre-line }
.reasons { padding-left: 28px; margin-block: 10px }
.reasons.confirmed { color: #146143; background: #e9f7f1 }
details { margin-top: 12px; font-size: 13px }
dl { display: grid; grid-template-columns: 6em 1fr; gap: 4px 12px; font-size: 12px; margin-block: 9px }
dt { color: var(--muted) }
.steps-heading { margin-block: 22px 9px; padding-top: 18px; border-top: 1px solid var(--line) }
.step { overflow: hidden; border: 1px solid var(--line); border-radius: 9px; margin-top: 9px }
.step-btn { width: 100%; display: grid; grid-template-columns: 26px 1fr auto 16px; gap: 10px; align-items: center; padding: 12px 14px; text-align: left; border: 0; border-radius: 0 }
.step-btn:focus-visible { outline-offset: -3px }
.step-btn[aria-expanded=true] { background: #f5f7fd }
.step-btn[aria-expanded=true] .chevron { transform: rotate(180deg) }
.ordinal { background: #e6ecff; color: #334cb0; text-align: center; border-radius: 6px; font-size: 13px; font-weight: 600; line-height: 26px }
.step-name small { margin-top: 3px }
.step-status { text-align: right; font-size: 13px }
.step-body { padding: 5px 16px 16px }
.record { margin-top: 8px; border-left: 2px solid #c7d4f8; padding: 4px 0 4px 12px; font-size: 13px; line-height: 1.75 }
.record small { margin-top: 3px }
code { font: 12px/1.5 ui-monospace, monospace; overflow-wrap: anywhere }
.more { margin-top: 12px; color: var(--accent); font-size: 13px }
.empty { text-align: center; padding-block: 52px }
.empty p { color: var(--muted); margin-block: 9px }
footer { margin-block: 20px }
@media (max-width: 1040px) {
  .chain { grid-template-columns: repeat(2, 1fr); gap: 9px 18px }
  .chain>div:nth-child(3)::before { content: none }
}
@media (max-width: 800px) {
  .layout { grid-template-columns: 1fr }
  .filters { gap: 10px }
  .filters label { flex: 1 1 145px }
  .filters label:first-child { flex-basis: 100% }
  .filters select { width: 0 }
  .row-btn { padding-block: 9px }
  .row-btn strong { -webkit-line-clamp: 1 }
  .sidebar { max-height: 345px; overflow: auto }
  .detail { scroll-margin-top: 12px }
}
@media (max-width: 560px) {
  .heading { margin-block: 16px }
  .brand { font-size: 16px; gap: 7px }
  .brand span { width: 29px; height: 29px; font-size: 19px }
  nav { gap: 8px }
  nav a { font-size: 12px }
  nav a+a { padding-left: 8px }
  .sync { width: 100%; justify-content: space-between }
  .filters, .sidebar, .detail { padding: 13px }
  .filters label { flex-basis: 100% }
  .filters label:first-child, .filters label:nth-child(2) { padding-left: 2em }
  .chain { gap: 8px }
  .chain>div { padding: 8px }
  .chain>div+div::before { content: none }
  .chain strong { font-size: 14px }
  .step-btn { grid-template-columns: 24px 1fr 12px; padding: 10px; gap: 5px }
  .step-status { grid-column: 2; text-align: left; display: flex; gap: 8px; flex-wrap: wrap; align-items: baseline }
  .chevron { grid-area: 1 / 3 }
  .step-body { padding: 3px 10px 12px }
  .detail h2 { font-size: 18px }
  dl { grid-template-columns: 5em 1fr; gap: 5px 8px }
}
</style>
