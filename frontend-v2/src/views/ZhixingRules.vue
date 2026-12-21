<template>
  <main class="rules" @keydown.esc="cancel">
    <header>
      <div class="frame spread">
        <a :href="home" class="brand" rel="noreferrer"><span>◈</span>知行图谱</a>
        <nav>
          <router-link to="/zhixing-receipts">实例与证据</router-link>
          <a :href="home" rel="noreferrer">返回图谱</a>
          <router-link to="/">返回智能体</router-link>
        </nav>
      </div>
    </header>
    <ZhixingSync v-if="syncView" class="frame" />
    <div v-else class="frame">
      <div class="spread heading">
        <div>
          <div class="mode">
            <h1>{{ impactView ? '规则效果' : '规则审核' }}</h1>
            <router-link v-if="!locked" :to="impactView ? '/zhixing-rules' : '/zhixing-rules?view=impact'">
              {{ impactView ? '返回规则审核' : '查看规则效果' }} →
            </router-link>
            <router-link v-if="!locked" class="sync-entry" to="/zhixing-rules?view=sync">
              基础指导同步<span v-if="feed?.guidance_pending" class="status pending">新版待审核</span> →
            </router-link>
          </div>
          <p v-if="impactView">按项目和任务类型比较启用前后的回执。优化和淘汰建议需逐条确认后才会执行。</p>
          <p v-else>候选规则可来自历史回执或视频。只有你逐条确认发布的规则，才会指导适用范围内的新任务。</p>
        </div>
        <button type="button" :disabled="busy || !!review" @click="load()">{{ busy ? '处理中…' : '刷新' }}</button>
      </div>
      <p v-if="message" class="notice" role="status">{{ message }}</p>
      <p v-if="error" class="warn" role="alert">{{ error }}</p>
      <template v-if="feed">
        <div class="spread info">
          <span>规则库 V{{ feed.revision }} · {{ feed.status === 'ready' ? '同步正常' : '同步延迟' }} · {{ dateText(feed.synced_at) }}</span>
          <span>待核验的回执不能证明验收通过。发布规则不会改变审批权限。</span>
        </div>
        <p v-if="feed.status !== 'ready' || delayed" class="warn">同步尚未恢复，暂不能发布新规则或处理建议。已生效的规则仍可撤回。</p>
        <p v-if="impactView && !hasActive" class="notice">目前没有在用规则。候选尚未生效，基线仅用于了解现状。</p>
        <div role="group" aria-label="按状态查看" class="tabs">
          <button v-for="key in tabs" :key="key" type="button" :aria-pressed="state === key"
                  :disabled="locked" @click="switchTab(key)">
            {{ impactView ? impactStates[key] : states[key] }}<b>{{ feed.items.filter(rule => rule.state === key).length }}</b>
          </button>
        </div>
        <div v-if="!rows.length" class="box empty">
          <h2>{{ empty[state] }}</h2>
          <p>{{ state === 'pending' ? '同项目、同类型任务积累足够的回执后，候选规则会在这里等待审核。' : '可以切换状态查看其他规则。' }}</p>
        </div>
        <div v-else-if="selected" class="layout">
          <aside class="box" aria-label="规则列表">
            <button v-for="item in rows" :key="item.id" class="row" type="button" :disabled="locked"
                    :aria-current="item.id === selected.id" @click="pick(item.id)">
              <small>{{ domain(item) }} · {{ taskType(item) }}</small>
              <strong>{{ item.title }}</strong>
              <small>{{ project(item) }} · {{ item.video ? '视频来源' : item.count + ' 项依据' }}</small>
              <small v-if="item.impact && !item.video && impactView">{{ item.impact.started_at ? 'V' + (item.impact.started_revision || item.revision) : '未生效' }} · 基线 {{ item.impact.before.n }} 项<span v-if="item.impact.started_at"> · 启用后 {{ item.impact.after.n }} 项</span></small>
            </button>
          </aside>
          <article :key="selected.id" ref="detail" tabindex="-1" class="box">
            <div class="spread">
              <span class="status" :class="state">{{ states[state] }}{{ state === 'active' || state === 'revoked' ? ' · V' + (selected.impact?.started_revision || selected.revision) : '' }}</span>
              <small>{{ selected.decided_at ? '处理时间' : '生成时间' }} {{ dateText(selected.decided_at || selected.created_at) }}</small>
            </div>
            <h2>{{ selected.title }}</h2>
            <p class="scope">适用范围　{{ project(selected) }} · {{ taskType(selected) }} · {{ domain(selected) }}</p>
            <small v-if="state !== 'pending'">规则编号　{{ selected.id.slice(0,12) }}</small>
            <div class="original">
              <h3>{{ selected.state === 'active' && selected.impact?.recommendation === 'optimize' ? '优化前原文' : '规则原文' }}</h3>
              <p>{{ selected.content }}</p>
            </div>
            <ZhixingImpact v-if="selected.impact && (!selected.video || selected.state!=='pending' || impactView)" :impact="selected.impact" :state="state"
                           :source-label="sourceLabel" :date-text="dateText" />
            <p v-else-if="impactView" class="warn">尚无此版本的统计数据。</p>
            <ZhixingVideoEvidence v-if="selected.video" :rule-id="selected.id" :video="selected.video" :reason="selected.reason" />
            <template v-else>
              <div class="spread">
                <h3>提出依据</h3>
                <small v-if="selected.impact?.prior_id">优化依据来自上一版的 {{ selected.total }} 项任务</small>
                <small v-else>样本 {{ selected.total }} 份 · 符合条件 {{ selected.count }} 份</small>
              </div>
              <p>{{ selected.reason || '暂无补充说明' }}</p>
              <h3 class="source-head">来源回执 · {{ selected.sources.length }}</h3>
              <p v-if="!selected.sources.length">暂无可回查的来源记录。</p>
              <div class="sources">
                <router-link v-for="src in selected.sources" :key="src.mission_id + ':' + src.plan_version"
                             :to="{path: '/zhixing-receipts', query: {mission_id: src.mission_id, plan_version: String(src.plan_version)}}"
                             target="_blank" rel="noopener noreferrer">
                  <span>{{ src.mission_id }} · 计划 V{{ src.plan_version }} ↗</span>
                  <small>{{ sourceLabel(src.verdict) }} · {{ src.evidence_count }} 条证据 · {{ src.artifact_count }} 个产物</small>
                </router-link>
              </div>
            </template>

            <section v-if="review" ref="panel" tabindex="-1" class="review" aria-label="确认单条规则">
              <h3>{{ review.action === 'dismiss' ? '暂不采纳本批建议' : labels[review.action] + '这条规则' }}？</h3>
              <p>{{ review.rule.title }} · {{ project(review.rule) }} · {{ taskType(review.rule) }} · {{ domain(review.rule) }}</p>
              <p v-if="review.action === 'optimize'">新版本原文　{{ review.rule.impact?.proposed_content }}</p>
              <p>{{ implications[review.action] }}</p>
              <label v-if="needsCheck(review.action)"><input v-model="acknowledged" type="checkbox" :disabled="busy">{{ isSuggestion(review.action) ? '我已核对本批对比数据、建议内容与影响' : review.rule.video ? '我已核对视频原文、推导依据、适用范围和验证方法' : '我已核对这条规则的原文、适用范围和来源回执' }}</label>
              <label v-if="feed.requires_login" class="credential">
                开发模式下，{{ feed.username }} 需用本人登录密码核验本次操作。主会话保持不变。
                <input ref="password" type="password" autocomplete="off" placeholder="本人登录密码" :disabled="busy"
                       @input="hasPassword = !!password?.value">
              </label>
              <div class="actions">
                <button type="button" :disabled="busy" @click="cancel">取消</button>
                <button type="button" class="confirm" :class="{ danger: !['approve','optimize'].includes(review.action) }"
                        :disabled="busy || (feed.requires_login && !hasPassword) || (needsCheck(review.action) && !acknowledged)" @click="confirm">
                  {{ busy ? '提交中…' : '确认' + labels[review.action] }}
                </button>
              </div>
            </section>
            <div v-else-if="state === 'pending'" class="actions">
              <button type="button" :disabled="!allowed('reject')" @click="begin('reject')">驳回</button>
              <button type="button" class="publish" :disabled="!allowed('approve')" @click="begin('approve')">发布这条规则</button>
            </div>
            <div v-else-if="state === 'active'" class="actions">
              <button type="button" :disabled="!allowed('revoke')" @click="begin('revoke')">撤回这条规则</button>
              <template v-if="suggestion">
                <button type="button" class="dismiss" :disabled="!allowed('dismiss')" @click="begin('dismiss')">暂不采纳</button>
                <button type="button" class="adopt publish" :class="{ danger: suggestion === 'retire' }"
                        :disabled="!allowed(suggestion)" @click="begin(suggestion)">采纳{{ labels[suggestion] }}建议</button>
              </template>
            </div>
          </article>
        </div>
      </template>
    </div>
  </main>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import ZhixingImpact, { type Impact, type Source } from '@/components/ZhixingImpact.vue'
import ZhixingVideoEvidence, { type VideoEvidence } from '@/components/ZhixingVideoEvidence.vue'
import ZhixingSync from '@/components/ZhixingSync.vue'
import apiClient from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { asDomain, domainTitles } from '@/utils/zhixing'

const home = 'http://127.0.0.1:9116/#/definition/static'
const path = '/api/v3/command-center/zhixing/rules'
const states = {pending:'待审核候选', active:'已生效', rejected:'已驳回', revoked:'已撤回'}
const impactStates:Partial<Record<State,string>> = {active:'在用规则', revoked:'历史版本', pending:'候选基线'}
const empty = {pending:'暂无待审核候选', active:'暂无生效规则', rejected:'暂无驳回记录', revoked:'暂无撤回记录'}
const labels = {approve:'发布', reject:'驳回', revoke:'撤回', optimize:'优化', retire:'淘汰', dismiss:'暂不采纳'}
const implications = {
  approve: '发布后，适用范围内新建的任务将引用这条指导。历史任务保留原有记录。',
  reject: '本条候选将移入已驳回，不会用于任务指导。',
  revoke: '撤回后，新任务将停止引用这条规则。已绑定的历史记录保留。',
  optimize: '将新版本用于此范围内的新任务。当前版本停用并留档。',
  retire: '将停用这条规则。新任务不再引用，历史任务及其回执保持不变。',
  dismiss: '仅忽略本批建议，当前规则继续生效。'
}
type Action = keyof typeof labels
type State = keyof typeof states
const isSuggestion = (action:Action) => ['optimize','retire','dismiss'].includes(action)
const needsCheck = (action:Action) => action === 'approve' || isSuggestion(action)
interface Rule {
  id:string; token:string; state:State; title:string; content:string; domain:string
  mission_type:'document'|'software'; project_id:string; project_name:string
  reason:string; count:number; total:number; created_at:string; decided_at:string; revision:number
  sources:Source[]; impact?:Impact; video?:VideoEvidence
}
interface Feed { guidance_pending?:boolean; requires_login:boolean; username:string; status:'ready'|'stale'|'unavailable'; synced_at:string; revision:number; items:Rule[] }
const project = (r:Rule) => r.project_name || r.video?.project_name || r.project_id || '未指定项目'
const taskType = (r:Rule) => r.mission_type === 'software' ? '代码开发' : '研发办公'
function domain(r:Rule) {
  const id = asDomain(r.domain)
  return id ? domainTitles[id] : '未指定领域'
}
function sourceLabel(value:string) {
  const names:Record<string,string> = {verified:'已核验', blocked:'未通过', cancelled:'已取消', superseded:'已替代'}
  return Object.prototype.hasOwnProperty.call(names, value) ? names[value] : '待核验'
}
function dateText(value:string) {
  return Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString('zh-CN', {hour12:false}) : '时间未记录'
}

const auth = useAuthStore()
const route = useRoute()
const syncView = computed(() => route.query.view === 'sync')
const impactView = computed(() => route.query.view === 'impact')
const tabs = computed(() => Object.keys(impactView.value ? impactStates : states) as State[])
const owner = computed(() => auth.user?.id == null ? '' : String(auth.authMode) + '/' + auth.user.id)
const feed = shallowRef<Feed>()
const hasActive = computed(() => feed.value?.items.some(item => item.state === 'active'))
const state = ref<State>('pending')
const id = ref('')
const rows = computed(() => feed.value?.items.filter(r => r.state === state.value) || [])
const selected = computed(() => rows.value.find(r => r.id === id.value) || rows.value[0])
const suggestion = computed(() => {
  const impact = selected.value?.impact
  if (!impact || impact.status !== 'sufficient') return
  if (impact.recommendation === 'optimize' || impact.recommendation === 'retire') return impact.recommendation
})
const review = shallowRef<{rule:Rule; action:Action; revision:number}>()
const acknowledged = ref(false)
const password = ref<HTMLInputElement>()
const hasPassword = ref(false)
const busy = ref(false)
const delayed = ref(false)
const locked = computed(() => busy.value || !!review.value)
const error = ref('')
const message = ref('')
const detail = ref<HTMLElement>()
const panel = ref<HTMLElement>()
let resetView = true
let request: AbortController | undefined
let session: string | null = null

function defaultTab() {
  if (!impactView.value) return 'pending'
  if (hasActive.value) return 'active'
  if (feed.value?.items.some(item => item.state === 'pending')) return 'pending'
  return feed.value?.items.some(item => item.state === 'revoked') ? 'revoked' : 'pending'
}
function switchTab(next:State) {
  if (locked.value) return
  state.value = next
  id.value = ''
  message.value = ''
}
async function pick(key:string) {
  if (locked.value) return
  id.value = key
  await nextTick()
  if (window.innerWidth <= 760) detail.value?.focus()
}
function allowed(action:Action) {
  const item = selected.value
  if (!item || !feed.value || busy.value) return false
  if (typeof feed.value.requires_login !== 'boolean' || (feed.value.requires_login && !feed.value.username)) return false
  if (auth.authMode === 'development' && !feed.value.requires_login) return false
  if (action === 'revoke') return item.state === 'active' && !!item.token
  if (feed.value.status !== 'ready' || delayed.value) return false
  if (isSuggestion(action)) {
    return item.state === 'active' && !!item.impact?.token && !!suggestion.value &&
      (action === suggestion.value || action === 'dismiss') &&
      (action !== 'optimize' || !!item.impact.proposed_content?.trim())
  }
  return item.state === 'pending' && !!item.token
}
function cancel() {
  if (busy.value) return
  if (password.value) password.value.value = ''
  hasPassword.value = false
  review.value = undefined
  acknowledged.value = false
}
function begin(action:Action) {
  if (locked.value || !allowed(action) || !selected.value || !feed.value) return
  message.value = ''
  acknowledged.value = false
  // No automatic refresh. Freeze the reviewed item and the list revision until explicit confirmation.
  review.value = {rule:selected.value, action, revision:feed.value.revision}
  void nextTick(() => panel.value?.focus())
}
function clear() {
  request?.abort()
  request = undefined
  busy.value = false
  cancel()
  feed.value = undefined
  session = null
  delayed.value = false
  error.value = message.value = ''
  id.value = ''
}
const code = (e:unknown) => (e as {response?:{status?:number}})?.response?.status
const forbidden = '当前账号无权查看或审核这些规则。'
function validSession() {
  return owner.value && session && session === localStorage.getItem('jwt_token')
}
async function load(notice = '', waitForSync = false, previous = id.value, optimized = false) {
  if (syncView.value || locked.value) return
  clear()
  message.value = notice
  delayed.value = waitForSync
  session = localStorage.getItem('jwt_token')
  if (!validSession()) { error.value = '会话不可用，请重新登录。'; return }
  const current = request = new AbortController()
  busy.value = true
  try {
    const {data} = await apiClient.get<Feed>(path, {suppressErrorToast:true, signal:current.signal})
    if (request !== current) return
    if (!validSession()) { clear(); return }
    if (!['ready','stale'].includes(data.status) || !Array.isArray(data.items) || !Number.isInteger(data.revision)) throw new Error()
    feed.value = data
    const requestedId = resetView && typeof route.query.rule_id === 'string' ? route.query.rule_id : ''
    const linked = requestedId ? data.items.find(r => r.id === requestedId && tabs.value.includes(r.state)) : undefined
    if (linked) {
      state.value = linked.state
      previous = linked.id
    } else if (resetView || !tabs.value.includes(state.value)) {
      state.value = defaultTab()
      if (requestedId) message.value = '未找到指定的规则，请核对规则编号和状态。'
    }
    resetView = false
    id.value = optimized ? data.items.find(r => r.impact?.prior_id === previous && r.state === 'active')?.id || '' : previous
  } catch (e) {
    if (request === current) error.value = code(e) === 403 ? forbidden : '暂时无法读取规则，请稍后刷新。'
  } finally {
    if (request === current) busy.value = false
  }
}
async function confirm() {
  const decision = review.value
  if (!decision || busy.value || !allowed(decision.action) || (needsCheck(decision.action) && !acknowledged.value)) return
  if (!validSession() || selected.value !== decision.rule || feed.value?.revision !== decision.revision) {
    sessionChanged()
    return
  }
  const current = request = new AbortController()
  busy.value = true
  const {rule, action, revision} = decision
  let notice = ''
  let reload = false
  let stale = false
  let optimized = false
  try {
    const url = path + '/' + encodeURIComponent(rule.id) + '/decision'
    const body = {action, token:isSuggestion(action) ? rule.impact?.token : rule.token, revision}
    if (feed.value.requires_login) {
      if (!password.value?.value) throw new Error()
      const options = {method:'POST', redirect:'error', cache:'no-store', signal:current.signal} as const
      const login = fetch('/api/v2/auth/login', {
        ...options, headers:{'Content-Type':'application/json'},
        body:JSON.stringify({username:feed.value.username, password:password.value.value})
      })
      password.value.value = ''
      hasPassword.value = false
      const authResponse = await login
      if (!authResponse.ok) {
        notice = '本人核验未通过，请确认登录密码后重试。'
        reload = true
        return
      }
      const {access_token} = await authResponse.json()
      if (current !== request || !validSession() || typeof access_token !== 'string' || !access_token.trim()) throw new Error()
      const result = await fetch(url, {...options,
        headers:{'Content-Type':'application/json', Authorization:'Bearer ' + access_token},
        body:JSON.stringify(body)})
      if (!result.ok) throw {response:{status:result.status}}
    } else {
      await apiClient.post(url, body, {suppressErrorToast:true, signal:current.signal})
    }
    if (current !== request || !validSession()) return
    state.value = ({approve:'active', reject:'rejected', revoke:'revoked', optimize:'active', retire:'revoked', dismiss:'active'} as const)[action]
    optimized = action === 'optimize'
    notice = action === 'dismiss' ? '已忽略本批建议，规则继续生效。' : '已' + labels[action] + '这条规则。'
    window.dispatchEvent(new Event('zhixing-inbox-changed'))
    try { localStorage.setItem('zhixing-inbox:v1:1:changed', String(Date.now())) } catch { /* next poll */ }
    reload = true
  } catch (e) {
    if (current !== request) return
    const status = code(e)
    if (status === 409 || status === 503) {
      stale = status === 503
      notice = stale ? '同步延迟，操作未完成。恢复同步后请刷新并重新审核。' : '规则或来源已变更，请重新阅读并确认。'
      reload = true
    } else {
      notice = status === 403 ? forbidden : '未能确认操作结果，请刷新并核对规则状态。'
    }
  } finally {
    if (current === request) {
      clear()
      if (reload) await load(notice, stale, rule.id, optimized)
      else error.value = notice || '会话已切换，请刷新。'
    }
  }
}
function sessionChanged() {
  clear()
  resetView = true
  state.value = 'pending'
  void load()
}
function storageChanged(event:StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') sessionChanged()
}
function restore(event:PageTransitionEvent) {
  if (event.persisted) sessionChanged()
}
watch(impactView, () => {
  if (busy.value) { resetView = true; return }
  cancel()
  switchTab(defaultTab())
})
watch(owner, sessionChanged, { flush:'sync' })
watch(syncView, sessionChanged, { flush:'sync' })
onMounted(() => {
  window.addEventListener('auth-session-updated', sessionChanged)
  window.addEventListener('storage', storageChanged)
  window.addEventListener('pagehide', clear)
  window.addEventListener('pageshow', restore)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('auth-session-updated', sessionChanged)
  window.removeEventListener('storage', storageChanged)
  window.removeEventListener('pagehide', clear)
  window.removeEventListener('pageshow', restore)
  clear()
})
</script>

<style scoped>
.rules { --ink:#17233d;--muted:#536580;--line:#dfe6f1;--accent:#334fc7; height:100vh;height:100dvh;overflow:auto;background:#f4f6fa;color:var(--ink);font:14px/1.65 "Microsoft YaHei UI",sans-serif }
.rules * {box-sizing:border-box;overflow-wrap:anywhere}
.frame {max-width:1256px;margin:auto;padding-inline:clamp(16px,3vw,40px)}
header {background:#151d32;color:white}
header .frame {min-height:66px;padding-block:12px}
.spread,nav,.brand,.actions {display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.spread {justify-content:space-between}
a {color:var(--accent);text-decoration:none}
a:hover {text-decoration:underline}
nav a {color:#dbe5ff}
.brand {color:#fff;font-size:19px;font-weight:bold}
.brand span {display:grid;place-items:center;width:36px;height:36px;border-radius:9px;background:#3153ee}
.heading {margin:24px 0 15px}
.mode {display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.mode a {font-weight:600}
.sync-entry span {margin-left:6px}
h1,h2,h3,p {margin:0}
h1 {font-size:27px}
h2 {font-size:21px;margin:12px 0 4px}
h3 {font-size:15px;margin:4px 0}
.heading p,small,.scope,.info,.empty p {color:var(--muted)}
small,.info {font-size:13px}
.notice,.warn,.review,.original {padding:14px 18px;margin:14px 0;border-radius:10px;background:#edf3ff;color:#223d85}
.warn,.pending {background:#fff3d9;color:#865302}
button,input {font:inherit;color:inherit}
button,.box,.credential input,.sources a {background:white;border:1px solid var(--line);border-radius:10px}
button {padding:7px 16px;font-weight:600;cursor:pointer}
button:hover:enabled,.sources a:hover {border-color:var(--accent);color:var(--accent)}
button:disabled {cursor:default}
.actions button:disabled,.heading button:disabled {opacity:.48}
.tabs {display:grid;grid-auto-flow:column;grid-auto-columns:1fr;gap:10px;margin:16px 0}
.tabs b {margin-left:10px}
.tabs [aria-pressed=true],.actions .publish,.actions .confirm {background:var(--accent);color:white;border-color:var(--accent)}
.actions .danger {background:#a63631;border-color:#a63631}
.tabs [aria-pressed=true]:hover,.actions .publish:hover:enabled,.actions .confirm:hover:enabled {color:white;filter:brightness(.92)}
.empty {text-align:center;padding:54px 15px}
.layout {display:grid;grid-template-columns:minmax(238px,29%) minmax(0,1fr);align-items:start;gap:16px;padding-bottom:32px}
aside {max-height:72vh;overflow:auto;padding:8px}
.row {display:grid;text-align:left;width:100%;padding:12px;gap:3px;border-color:transparent;font-weight:400}
.row strong {font-size:15px}
.row[aria-current=true] {background:#edf3ff;color:#223d85;border-color:#c2d0ff}
article {padding:clamp(16px,2vw,25px)}
.status {padding:3px 10px;border-radius:8px;font-size:13px;font-weight:600}
.active {background:#e2f6ed;color:#106345}
.rejected,.revoked {color:var(--muted);background:#edf0f6}
.original p {white-space:pre-wrap;color:var(--ink);font-size:16px}
.source-head {margin-top:18px}
.sources {display:grid;gap:5px;overflow:auto;max-height:240px}
.sources a {padding:8px 12px;display:flex;justify-content:space-between;gap:6px 14px;flex-wrap:wrap}
.actions {justify-content:flex-end;margin-top:18px}
.review label {display:block;margin-top:10px}
.review input {margin-right:7px}
.credential input {width:100%;padding:8px 12px;margin-top:5px}
@media(max-width:760px) {
  .layout {grid-template-columns:minmax(0,1fr)}
  aside {max-height:220px}
  .tabs {grid-auto-flow:row;grid-template-columns:repeat(2,1fr);gap:6px}
  .tabs:has(:nth-child(3):last-child) {grid-template-columns:repeat(3,1fr);font-size:13px}
  .tabs button {padding:7px 4px}
  .heading {margin-top:14px}
  .info,.spread {gap:6px}
  .sources {max-height:200px}
}
</style>
