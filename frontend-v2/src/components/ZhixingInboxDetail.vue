<template>
  <section class="inbox-detail" aria-label="待确认事项详情" @keydown.esc.stop="cancel">
    <p v-if="loading" role="status">正在核对事项和版本…</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <button v-if="retry" type="button" @click="load">重新读取</button>
    <template v-if="detail">
      <div class="meta">
        <span class="badge">{{ kinds[item.kind] }}</span>
        <span>{{ item.scope }}</span>
      </div>
      <h2>{{ detail.rule?.title || item.title }}</h2>
      <template v-if="detail.sync">
        <p>{{ detail.sync.reason || item.summary }}</p>
        <div class="pair versions">
          <div><small>当前生效版本</small><strong>{{ detail.sync.active.version }}</strong><small>SHA-256　{{ detail.sync.active.sha256 }}</small></div>
          <div><small>图谱来源版本</small><strong>{{ detail.sync.latest.version }}</strong><small>SHA-256　{{ detail.sync.latest.sha256 }}</small></div>
        </div>
        <h3>整版差异 · {{ detail.sync.changes.length }} 项</h3>
        <p>确认前仍使用当前版本。确认后，新任务将采用新版基础指导，历史记录保持不变。</p>
        <nav v-if="detail.sync.changes.length>6" class="jump" aria-label="定位版本差异">
          <span>跳至</span>
          <button v-for="(name,kind) in categories" :key="kind" type="button" @click="jump(kind)"
                  :disabled="!detail.sync.changes.some(c=>c.category===kind)">{{name}} {{detail.sync.changes.filter(c=>c.category===kind).length}}</button>
          <button type="button" @click="jump('actions')">处理本版 ↓</button>
        </nav>
        <p v-if="detail.sync.changes.length>12" class="group-note">以下按领域和类型分组。差异数包含定义与关系调整，确认将应用整个版本。</p>
        <component v-for="(group,i) in changeGroups" :is="group.large ? 'details' : 'div'" :key="group.label"
                   :class="{bundle:group.large}" :open="i===0" :data-group="group.kind" tabindex="-1">
          <summary v-if="group.large">{{ group.label }} · {{ group.items.length }} 项</summary>
          <section v-for="(change,index) in group.items" :key="index" class="change">
          <h4><span class="badge" :class="change.category">{{ categories[change.category] }}</span>{{ change.path }}</h4>
          <div class="pair">
            <div><small>旧值</small><p>{{ change.before || '（空）' }}</p></div>
            <div><small>新值</small><p>{{ change.after || '（空）' }}</p></div>
          </div>
          </section>
        </component>
      </template>
      <template v-else-if="detail.rule">
        <p>适用范围　{{ scope(detail.rule) }}</p>
        <small>规则库 V{{ detail.revision }} · {{ item.kind === 'candidate' ? '尚未生效' : '在用版本 V' + (detail.rule.impact?.started_revision || detail.rule.revision) }}</small>
        <div class="original">
          <h4>{{ item.kind === 'candidate' ? '候选规则原文' : '当前规则原文' }}</h4>
          <p>{{ detail.rule.content }}</p>
        </div>
        <ZhixingImpact v-if="detail.rule.impact && (!detail.rule.video || item.kind!=='candidate')" :impact="detail.rule.impact" :state="detail.rule.state"
                       :source-label="sourceLabel" :date-text="dateText" />
        <ZhixingVideoEvidence v-if="detail.rule.video" :rule-id="detail.rule.id" :video="detail.rule.video" :reason="detail.rule.reason" />
        <template v-else>
          <h3>{{ item.kind === 'candidate' ? '提出依据' : '原规则依据' }} · {{ detail.rule.count }}/{{ detail.rule.total }} 项任务</h3>
          <p>{{ detail.rule.reason || item.summary }}</p>
          <details class="sources" :open="item.kind==='candidate'">
            <summary>来源回执 · {{ detail.rule.sources.length }} 项</summary>
            <div class="receipts">
              <router-link v-for="src in detail.rule.sources" :key="src.mission_id + ':' + src.plan_version"
                           :to="{path:'/zhixing-receipts',query:{mission_id:src.mission_id,plan_version:String(src.plan_version)}}"
                           target="_blank" rel="noopener noreferrer">
                <span>{{ src.mission_id }} · 计划 V{{ src.plan_version }} ↗</span>
                <small>{{ sourceLabel(src.verdict) }} · {{ src.evidence_count }} 条证据 · {{ src.artifact_count }} 个产物</small>
              </router-link>
            </div>
          </details>
        </template>
      </template>
      <div v-if="!decision" class="actions" data-group="actions" tabindex="-1">
        <button type="button" class="secondary" @click="begin(secondary)">{{ label(secondary) }}</button>
        <button type="button" class="primary" :class="{danger:item.kind==='retire'}" @click="begin(primary)">{{ label(primary) }}</button>
      </div>
      <section v-else ref="panel" tabindex="-1" class="review" aria-label="本人确认">
        <h4>{{ label(decision) }} · {{ detail.rule?.title || detail.sync?.latest.version }}</h4>
        <p>{{ effects[decision] }}</p>
        <label><input v-model="checked" type="checkbox" :disabled="submitting">我已核对本项内容、适用范围和处理影响</label>
        <label v-if="detail.requires_login">请用 {{ detail.username }} 的登录密码核验本次操作。主会话保持不变。
          <input ref="password" type="password" autocomplete="off" :disabled="submitting" placeholder="本人登录密码"
                 @input="hasPassword = !!password?.value">
        </label>
        <p v-if="loginError" class="error" role="alert">{{ loginError }}</p>
        <div class="actions">
          <button type="button" class="cancel" :disabled="submitting" @click="cancel">取消</button>
          <button type="button" class="primary confirm" :class="{danger:decision==='reject'||decision==='retire'}"
                  :disabled="!canSubmit" @click="submit">{{ submitting ? '提交中…' : '确认' + label(decision) }}</button>
        </div>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed,nextTick,onMounted,onBeforeUnmount,ref,shallowRef,watch } from 'vue'
import apiClient from '@/api/client'
import { useAuthStore } from '@/stores/auth'
import { asDomain,domainTitles } from '@/utils/zhixing'
import ZhixingImpact, {type Impact,type Source} from '@/components/ZhixingImpact.vue'
import ZhixingVideoEvidence, {type VideoEvidence} from '@/components/ZhixingVideoEvidence.vue'

const base = '/api/v3/command-center/zhixing'
const categories = {rule:'规则',permission:'权限',info:'信息'}
const kinds = {sync:'基础指导同步',candidate:'候选规则',optimize:'优化建议',retire:'淘汰建议'}
interface Item {
  key:string; kind:keyof typeof kinds; id:string; token:string; title:string; summary:string; scope:string
}
interface Auth {requires_login:boolean; username:string}
interface Version {version:string; sha256:string}
interface Sync extends Auth {
  status:string; token:string; reason:string; active:Version; latest:Version
  changes:Array<{category:keyof typeof categories; path:string; before:string; after:string}>
}
interface Rule {
  id:string; token:string; state:string; title:string; content:string; revision:number
  project_id:string; project_name:string; domain:string; mission_type:string
  reason:string; count:number; total:number; sources:Source[]; impact?:Impact; video?:VideoEvidence
}
interface Rules extends Auth {status:string;revision:number;items:Rule[]}
interface Detail extends Auth {
  sync?:Sync; rule?:Rule; revision?:number; token:string; url:string
}
const props = defineProps<{item:Item}>()
const emit = defineEmits<{busy:[boolean];done:[string];stale:[string]}>()
const changeGroups = computed(()=>{
  const list = detail.value?.sync?.changes || []
  if (list.length<=6) return list.map((change,i)=>({kind:change.category,large:false,label:String(i),items:[change]}))
  const groups=new Map<string,{large:boolean;kind:keyof typeof categories;label:string;items:Sync['changes']}>()
  const labels:Record<string,string>={project:'项目',software:'程序',person:'人',planning:'筹划',tactics:'战术'}
  for (const kind of ['permission','rule','info'] as const) {
    for (const change of list.filter(c=>c.category===kind)) {
      const first=change.path.split(' · ')[0]
      const domain=Object.prototype.hasOwnProperty.call(labels,first) ? labels[first] : first
      const label=(domain || '其他')+' · '+categories[kind]
      if (!groups.has(label)) groups.set(label,{kind,label,large:list.length>12,items:[]})
      groups.get(label)!.items.push(change)
    }
  }
  return [...groups.values()]
})
function jump(kind:string) {
  const element=document.querySelector<HTMLElement>('.zx-box .inbox-detail [data-group="'+kind+'"]')
  if (element?.tagName==='DETAILS') (element as HTMLDetailsElement).open=true
  element?.focus({preventScroll:true})
  element?.scrollIntoView({block:'start'})
}
const auth = useAuthStore()
const owner = computed(() => auth.user?.id == null ? '' : auth.authMode + '/' + auth.user.id)
const detail = shallowRef<Detail>()
const primary = computed(() => props.item.kind === 'sync' || props.item.kind === 'candidate' ? 'approve' : props.item.kind)
const secondary = computed(() => primary.value === 'approve' ? 'reject' : 'dismiss')
const effects = {
  approve:'确认后仅对适用范围内的新任务生效，历史记录保持不变。',
  reject:'此项变更不生效，保留现行指导。',
  optimize:'用优化后原文替换当前规则，旧版本和历史任务记录保留。',
  retire:'新任务将停止引用这条规则，历史版本及其回执保留。',
  dismiss:'仅忽略本批建议，当前规则继续生效。'
}
type Action = keyof typeof effects
function label(action:Action) {
  if (action === 'approve') return props.item.kind === 'sync' ? '整版同步' : '发布规则'
  if (action === 'reject') return props.item.kind === 'sync' ? '拒绝此版' : '驳回候选'
  return {optimize:'采纳优化',retire:'淘汰规则',dismiss:'暂不采纳'}[action]
}
function scope(rule:Rule) {
  const domain = asDomain(rule.domain)
  return [rule.project_name || rule.video?.project_name || rule.project_id,rule.mission_type === 'software' ? '代码开发' : '研发办公',
    domain && domainTitles[domain]].filter(Boolean).join(' · ')
}
function dateText(date:string) {
  return Number.isFinite(Date.parse(date)) ? new Date(date).toLocaleString('zh-CN',{hour12:false}) : '时间未记录'
}
function sourceLabel(value:string) {
  const names:Record<string,string> = {verified:'已核验',blocked:'未通过',cancelled:'已取消',superseded:'已替代'}
  return Object.prototype.hasOwnProperty.call(names,value) ? names[value] : '待核验'
}

const decision = ref<Action>()
const loading = ref(false)
const submitting = ref(false)
const checked = ref(false)
const hasPassword = ref(false)
const password = ref<HTMLInputElement>()
const panel = ref<HTMLElement>()
const loginError = ref('')
const error = ref('')
const retry = ref(false)
const canSubmit = computed(() => !!decision.value && !!detail.value && !submitting.value && checked.value &&
  (!detail.value.requires_login || hasPassword.value))
let session:string|null = null
let request:AbortController|undefined
const valid = () => owner.value && session && session === localStorage.getItem('jwt_token')
const statusOf = (e:unknown) => (e as {response?:{status?:number}})?.response?.status
function cancel() {
  if (submitting.value) return
  if (password.value) password.value.value = ''
  checked.value = hasPassword.value = false
  loginError.value = ''
  if (decision.value) {
    decision.value = undefined
    emit('busy',false)
  }
}
function clear() {
  request?.abort()
  request = undefined
  session = null
  loading.value = submitting.value = retry.value = false
  detail.value = undefined
  error.value = ''
  cancel()
}
function stale(message = '此事项已变更或已处理，请刷新列表。') {
  clear()
  error.value = message
  emit('stale',message)
}
function begin(action:Action) {
  if (decision.value || !detail.value || submitting.value) return
  if (!valid()) { stale(); return }
  decision.value = action
  emit('busy',true)
  void nextTick(() => panel.value?.focus())
}
function authorized(data:Auth) {
  return data.requires_login === true ? !!data.username : data.requires_login === false && auth.authMode !== 'development'
}
async function load() {
  clear()
  session = localStorage.getItem('jwt_token')
  if (!valid()) { error.value = '会话不可用，请重新登录。'; return }
  const {kind,id,token} = props.item
  if (!token || !Object.prototype.hasOwnProperty.call(kinds,kind)) { stale(); return }
  const current = request = new AbortController()
  loading.value = true
  const config = {suppressErrorToast:true,signal:current.signal}
  try {
    if (kind === 'sync') {
      const {data} = await apiClient.get<Sync>(base+'/sync',config)
      if (current !== request) return
      if (!valid() || id !== 'guidance' || data.status !== 'pending' || token !== data.token || !data.latest || !data.active ||
          !Array.isArray(data.changes) || !authorized(data)) { stale(); return }
      detail.value = {sync:data,requires_login:data.requires_login,username:data.username,token,url:base+'/sync/decision'}
    } else {
      const {data} = await apiClient.get<Rules>(base+'/rules',config)
      if (current !== request) return
      const rule = data.items?.find(r => r.id === id)
      if (!valid() || !authorized(data) || data.status !== 'ready' || !Number.isInteger(data.revision) || !id || !rule ||
          (kind === 'candidate'
            ? rule.state !== 'pending' || rule.token !== token
            : rule.state !== 'active' || rule.impact?.status !== 'sufficient' || rule.impact.recommendation !== kind ||
              rule.impact.token !== token || (kind === 'optimize' && !rule.impact.proposed_content?.trim()))) {
        stale()
        return
      }
      detail.value = {rule,requires_login:data.requires_login,username:data.username,revision:data.revision,token,
        url:base+'/rules/'+encodeURIComponent(id)+'/decision'}
    }
  } catch (e) {
    if (request !== current) return
    if (statusOf(e) === 403) { stale('当前账号无权查看此事项。'); return }
    error.value = '暂时无法获取事项详情。'
    retry.value = true
  } finally {
    if (request === current) loading.value = false
  }
}
async function submit() {
  const action = decision.value
  const snapshot = detail.value
  if (!action || !snapshot || !canSubmit.value) return
  if (!valid() || snapshot.token !== props.item.token) { stale(); return }
  const current = request = new AbortController()
  submitting.value = true
  loginError.value = ''
  try {
    const body = snapshot.sync ? {action,token:snapshot.token} : {action,token:snapshot.token,revision:snapshot.revision}
    if (snapshot.requires_login) {
      if (!password.value?.value) throw new Error()
      const options = {method:'POST',redirect:'error',cache:'no-store',signal:current.signal} as const
      const headers = {'Content-Type':'application/json'}
      const login = fetch('/api/v2/auth/login',{...options,headers,
        body:JSON.stringify({username:snapshot.username,password:password.value.value})})
      password.value.value = ''
      hasPassword.value = false
      const response = await login
      if (request !== current) return
      if (!valid()) { stale(); return }
      if (!response.ok) {
        checked.value = false
        loginError.value = '本人核验未通过，请确认密码后重试。'
        return
      }
      const {access_token} = await response.json()
      if (current !== request) return
      if (!valid() || typeof access_token !== 'string' || !access_token.trim()) throw new Error()
      const result = await fetch(snapshot.url,{...options,headers:{...headers,Authorization:'Bearer '+access_token},
        body:JSON.stringify(body)})
      if (!result.ok) throw {response:{status:result.status}}
    } else {
      await apiClient.post(snapshot.url,body,{suppressErrorToast:true,signal:current.signal})
    }
    if (request !== current) return
    if (!valid()) { stale(); return }
    const result = action === 'dismiss' ? '已忽略本批建议，当前规则继续生效。' : '已确认' + label(action) + '。'
    clear()
    emit('done',result)
  } catch (e) {
    if (current !== request) return
    const status = statusOf(e)
    stale(status === 409 ? undefined : status === 403 ? '当前账号无权处理此事项。' :
      status === 503 ? '同步服务暂不可用，请稍后刷新。' : '无法确认处理结果，请刷新后核对。')
  } finally {
    if (current === request) submitting.value = false
  }
}
function sessionChanged() {
  if (request) stale('会话已切换，请刷新列表。')
}
function storage(event:StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') sessionChanged()
}
function restore(event:PageTransitionEvent) { if (event.persisted) stale() }
watch(owner,sessionChanged,{flush:'sync'})
watch([() => props.item.key,() => props.item.kind,() => props.item.id,() => props.item.token],load,{flush:'sync'})
onMounted(() => {
  window.addEventListener('auth-session-updated',sessionChanged)
  window.addEventListener('storage',storage)
  window.addEventListener('pagehide',clear)
  window.addEventListener('pageshow',restore)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('auth-session-updated',sessionChanged)
  window.removeEventListener('storage',storage)
  window.removeEventListener('pagehide',clear)
  window.removeEventListener('pageshow',restore)
  clear()
})
</script>

<style scoped>
.inbox-detail {--ink:#25243c;--muted:#66637a;--line:#e6e5ef;--accent:#5c3cba;color:var(--ink);font-size:14px;line-height:1.65;overflow-wrap:anywhere;min-width:0;container-type:inline-size}
.inbox-detail * {box-sizing:border-box}
h2,h3,h4,p {margin:0}
h2 {font-size:21px;margin:10px 0 6px;line-height:1.4}
h3 {font-size:16px;margin:16px 0 6px}
h4 {font-size:14px;margin-bottom:6px}
small,.meta {font-size:13px;color:var(--muted)}
.meta,.actions,.receipts a {display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap}
.badge {display:inline-block;background:#f0ecfe;color:var(--accent);font-size:13px;font-weight:600;border-radius:6px;padding:3px 9px}
.permission {background:#fff2df;color:#8b4b07}
.info {background:#f1f2f6;color:#52556d}
.change {margin-top:12px;padding-top:12px;border-top:1px solid var(--line)}
.change .badge {margin-right:9px}
.jump {display:flex;gap:5px;flex-wrap:wrap;align-items:center;position:sticky;top:-2px;background:#fff;border-bottom:1px solid #e5e5f3;padding:9px 0;z-index:1;color:var(--muted);font-size:12px}
.jump button {padding:4px 8px;color:var(--accent)}
[data-group] {scroll-margin-top:85px}
[data-group]:focus-visible {outline:2px solid #b5a5ed;outline-offset:4px;border-radius:6px}
.group-note {font-size:13px;color:var(--muted);margin:10px 0}
.bundle {border:1px solid var(--line);border-radius:10px;margin-top:8px;padding:0 12px}
.bundle[open] {padding-bottom:12px}
.bundle summary {padding:10px 0;font-size:14px;font-weight:650}
.bundle .change {margin-top:0;margin-bottom:10px}
.pair {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.pair>div,.original,.review {border-radius:10px;background:#f6f6fa;padding:12px 14px}
.pair>div+div,.review,.original {background:#f6f3ff}
.versions,.original,.review,.sources {margin-top:14px}
.versions strong {display:block;font-size:19px}
.versions small {display:block;word-break:break-all}
.pair p,.original p {white-space:pre-wrap}
summary,.receipts a {color:var(--accent);cursor:pointer}
.receipts {max-height:224px;overflow:auto}
.receipts a {justify-content:space-between;text-decoration:none;padding:7px 0;border-bottom:1px solid var(--line)}
.receipts a:hover {text-decoration:underline}
.actions {justify-content:flex-end;margin-top:18px}
button,input {font:inherit;color:inherit}
button,input[type=password] {padding:8px 14px;border:1px solid var(--line);background:#fff;border-radius:9px}
button {font-weight:600;cursor:pointer}
button:hover:enabled {border-color:var(--accent);filter:brightness(.95)}
button:disabled {opacity:.5;cursor:default}
.primary {background:var(--accent);color:#fff}
.danger {background:#a6393c}
.review label,input[type=password] {display:block;margin-top:10px}
input[type=password] {width:100%}
input[type=checkbox] {margin-right:6px}
.error {color:#9e3439;margin-block:12px}
@container (max-width:430px) {
  .pair {grid-template-columns:minmax(0,1fr);gap:6px}
  .inbox-detail :deep(.impact small) {display:block;margin:0;font-size:12px}
  .inbox-detail :deep(.impact th),.inbox-detail :deep(.impact td) {padding:6px 3px;font-size:13px}
  button {padding-inline:10px}
}
</style>
