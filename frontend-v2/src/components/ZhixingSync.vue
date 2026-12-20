<template>
  <section class="sync" aria-label="基础指导同步" @keydown.esc.stop="cancel">
    <div class="bar heading">
      <div>
        <div class="links">
          <h1>基础指导同步</h1>
          <router-link to="/zhixing-rules">规则审核 →</router-link>
          <router-link to="/zhixing-rules?view=impact">规则效果 →</router-link>
        </div>
        <p>自动比对知行图谱与智能体的基础指导。规则或权限有变更时，需本人确认整版。确认前沿用当前版本。</p>
      </div>
      <button type="button" class="refresh" :disabled="busy || !!decision" @click="load()">{{ busy ? '处理中…' : '刷新' }}</button>
    </div>
    <p v-if="message" role="status" class="message">{{ message }}</p>
    <p v-if="error" role="alert" class="warning">{{ error }}</p>
    <template v-if="feed">
      <div class="bar">
        <strong class="tag" :class="feed.status">{{ statuses[feed.status] }}</strong>
        <span>上次检查　{{ dateText(feed.checked_at) }}</span>
      </div>
      <p v-if="feed.reason" class="reason">{{ feed.reason }}</p>
      <div class="versions">
        <div v-for="item in versions" :key="item.name" class="box">
          <h2>{{ item.name }}</h2>
          <strong>{{ item.value?.version || '暂无版本信息' }}</strong>
          <small v-if="item.value?.sha256">SHA-256　{{ item.value.sha256 }}</small>
        </div>
      </div>
      <article class="box">
        <div class="bar">
          <h2>版本差异 · {{ feed.changes.length }} 项</h2>
          <span class="links">
            <span v-for="(label,key) in categories" :key="key" class="tag" :class="key">{{ label }} {{ feed.changes.filter(c => c.category === key).length }}</span>
          </span>
        </div>
        <p v-if="!feed.changes.length">{{ feed.status === 'ready' ? '当前已同步，没有待处理差异。' : '暂无可显示的差异。' }}</p>
        <div v-for="(change,i) in feed.changes" :key="i" class="change">
          <h3><span class="tag" :class="change.category">{{ categories[change.category] }}</span>{{ change.path }}</h3>
          <div class="pair">
            <div><small>旧值 · 当前生效</small><p>{{ change.before || '（空）' }}</p></div>
            <div><small>新值 · 图谱来源</small><p>{{ change.after || '（空）' }}</p></div>
          </div>
        </div>
        <template v-if="feed.status === 'pending'">
          <div v-if="!decision" class="actions">
            <button type="button" class="reject" :disabled="!canDecide" @click="begin('reject')">拒绝此版</button>
            <button type="button" class="approve primary" :disabled="!canDecide" @click="begin('approve')">审核整版</button>
          </div>
          <section v-else ref="panel" tabindex="-1" class="review" aria-label="本人确认">
            <h3>{{ decision === 'approve' ? '确认整版同步' : '确认拒绝此版' }} · {{ feed.latest?.version }}</h3>
            <p>{{ decision === 'approve' ? '同步全部差异，新任务将采用此版本。' : '本版全部变更均不生效，继续使用当前版本。' }}历史任务的记录保持不变。</p>
            <label><input v-model="checked" :disabled="busy" type="checkbox">我已核对全部差异及规则和权限变更的影响</label>
            <label v-if="feed.requires_login">
              开发模式下，{{ feed.username }} 需使用本人登录密码核验本次操作。主会话保持不变。
              <input ref="password" type="password" autocomplete="off" placeholder="本人登录密码"
                     :disabled="busy" @input="hasPassword = !!password?.value">
            </label>
            <div class="actions">
              <button type="button" :disabled="busy" @click="cancel">取消</button>
              <button type="button" class="confirm primary" :class="{danger:decision==='reject'}"
                      :disabled="!canSubmit" @click="submit">{{ busy ? '提交中…' : decision === 'approve' ? '确认整版同步' : '确认拒绝此版' }}</button>
            </div>
          </section>
        </template>
      </article>
      <section class="box history">
        <h2>同步历史 · {{ feed.history.length }}</h2>
        <p v-if="!feed.history.length">暂无同步记录。</p>
        <details v-for="(item,i) in feed.history" :key="i">
          <summary>{{ historyLabels[item.action] }}　{{ item.from_version || '初始版本' }} → {{ item.to_version }} · {{ item.changes.length }} 项　{{ dateText(item.decided_at) }}</summary>
          <div v-for="(change,index) in item.changes" :key="index" class="change">
            <h3><span class="tag" :class="change.category">{{ categories[change.category] }}</span>{{ change.path }}</h3>
            <div class="pair">
              <div><small>旧值</small><p>{{ change.before || '（空）' }}</p></div>
              <div><small>新值</small><p>{{ change.after || '（空）' }}</p></div>
            </div>
          </div>
        </details>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import apiClient from '@/api/client'
import { useAuthStore } from '@/stores/auth'

const path = '/api/v3/command-center/zhixing/sync'
const statuses = {ready:'已同步',pending:'新版待本人审核',rejected:'新版已拒绝',unavailable:'暂无法同步'}
const categories = {rule:'规则',permission:'权限',info:'信息'}
const historyLabels = {auto:'自动同步',approve:'本人确认同步',reject:'拒绝此版'}
type Action = 'approve'|'reject'
interface Version {version:string; sha256:string}
interface Change {category:keyof typeof categories; path:string; before:string; after:string}
interface Feed {
  status:keyof typeof statuses; reason:string; checked_at:string; active:Version; latest:Version|null
  changes:Change[]; token:string; requires_login:boolean; username:string
  history:Array<{action:keyof typeof historyLabels; from_version:string; to_version:string; decided_at:string; changes:Change[]}>
}
function dateText(date:string) {
  return Number.isFinite(Date.parse(date)) ? new Date(date).toLocaleString('zh-CN',{hour12:false}) : '时间未记录'
}
const auth = useAuthStore()
const owner = computed(() => auth.user?.id == null ? '' : auth.authMode + '/' + auth.user.id)
const feed = shallowRef<Feed>()
const busy = ref(false)
const message = ref('')
const error = ref('')
const decision = ref<Action>()
const checked = ref(false)
const password = ref<HTMLInputElement>()
const hasPassword = ref(false)
const panel = ref<HTMLElement>()
const versions = computed(() => [
  {name:'当前生效版本',value:feed.value?.active},
  {name:'图谱来源版本',value:feed.value?.latest}
])
const canDecide = computed(() => {
  const data = feed.value
  return !!data && !busy.value && data.status === 'pending' && !!data.token && !!data.latest &&
    (data.requires_login === true ? !!data.username : data.requires_login === false && auth.authMode !== 'development')
})
const canSubmit = computed(() => canDecide.value && !!decision.value && checked.value &&
  (!feed.value?.requires_login || hasPassword.value))
let request:AbortController|undefined
let session:string|null = null
const valid = () => owner.value && session && session === localStorage.getItem('jwt_token')
const forbidden = '当前账号无权查看或确认基础指导。'
const statusOf = (e:unknown) => (e as {response?:{status?:number}})?.response?.status
function begin(action:Action) {
  if (!canDecide.value || decision.value) return
  message.value = ''
  decision.value = action
  void nextTick(() => panel.value?.focus())
}
function cancel() {
  if (busy.value) return
  if (password.value) password.value.value = ''
  checked.value = hasPassword.value = false
  decision.value = undefined
}
function clear() {
  request?.abort()
  request = undefined
  busy.value = false
  cancel()
  feed.value = undefined
  session = null
  message.value = error.value = ''
}
async function load(notice = '') {
  if (busy.value || decision.value) return
  clear()
  message.value = notice
  session = localStorage.getItem('jwt_token')
  if (!valid()) { error.value = '请重新登录后查看。'; return }
  const current = request = new AbortController()
  busy.value = true
  try {
    const {data} = await apiClient.get<Feed>(path,{suppressErrorToast:true,signal:current.signal})
    if (current !== request) return
    if (!valid()) { clear(); return }
    if (!Object.prototype.hasOwnProperty.call(statuses,data.status) || !Array.isArray(data.changes) || !Array.isArray(data.history)) throw new Error()
    feed.value = data
  } catch (e) {
    if (current === request) error.value = statusOf(e) === 403 ? forbidden : '无法获取基础指导，请稍后刷新。'
  } finally {
    if (current === request) busy.value = false
  }
}
async function submit() {
  const snapshot = feed.value
  const action = decision.value
  if (!canSubmit.value || !snapshot || !action) return
  if (!valid()) { reset(); return }
  const current = request = new AbortController()
  busy.value = true
  let notice = ''
  let reload = false
  try {
    const url = path + '/decision'
    const body = {action,token:snapshot.token}
    if (snapshot.requires_login) {
      if (!password.value?.value) throw new Error()
      const options = {method:'POST',redirect:'error',cache:'no-store',signal:current.signal} as const
      const headers = {'Content-Type':'application/json'}
      const login = fetch('/api/v2/auth/login',{...options,headers,
        body:JSON.stringify({username:snapshot.username,password:password.value.value})})
      password.value.value = ''
      hasPassword.value = false
      const response = await login
      if (!response.ok) {
        notice = '本人核验未通过，请确认登录密码并重新审核。'
        reload = true
        return
      }
      const {access_token} = await response.json()
      if (request !== current || !valid() || typeof access_token !== 'string' || !access_token.trim()) throw new Error()
      const result = await fetch(url,{...options,headers:{...headers,Authorization:'Bearer '+access_token},body:JSON.stringify(body)})
      if (!result.ok) throw {response:{status:result.status}}
    } else {
      await apiClient.post(url,body,{suppressErrorToast:true,signal:current.signal})
    }
    if (current !== request || !valid()) return
    notice = action === 'approve' ? '已确认整版同步。' : '已拒绝此版，继续使用当前版本。'
    window.dispatchEvent(new Event('zhixing-inbox-changed'))
    try { localStorage.setItem('zhixing-inbox:v1:1:changed', String(Date.now())) } catch { /* next poll */ }
    reload = true
  } catch (e) {
    const status = statusOf(e)
    reload = status === 409
    notice = status === 403 ? forbidden : status === 409 ? '版本已变更，请重新核对差异。' :
      status === 503 ? '同步服务暂不可用，请稍后刷新并重新核对。' : '无法确认操作结果，请刷新核对版本。'
  } finally {
    if (request === current) {
      clear()
      if (reload) await load(notice)
      else error.value = notice || '会话已切换，请刷新。'
    }
  }
}
function reset() { clear(); void load() }
function storage(event:StorageEvent) {
  if (!event.key || event.key === 'jwt_token' || event.key === 'jwt_auth_mode') reset()
}
function restore(event:PageTransitionEvent) { if (event.persisted) reset() }
watch(owner,reset,{flush:'sync'})
onMounted(() => {
  window.addEventListener('auth-session-updated',reset)
  window.addEventListener('storage',storage)
  window.addEventListener('pagehide',clear)
  window.addEventListener('pageshow',restore)
  void load()
})
onBeforeUnmount(() => {
  window.removeEventListener('auth-session-updated',reset)
  window.removeEventListener('storage',storage)
  window.removeEventListener('pagehide',clear)
  window.removeEventListener('pageshow',restore)
  clear()
})
</script>

<style scoped>
.sync {padding-bottom:36px}
.sync * {box-sizing:border-box;overflow-wrap:anywhere}
h1,h2,h3,p {margin:0}
h1 {font-size:27px}
h2 {font-size:18px}
h3 {font-size:15px;margin-bottom:8px}
h3 span {margin-right:8px}
.bar,.links,.actions {display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap}
.bar {justify-content:space-between}
.heading {margin:24px 0 18px}
.heading p,.bar>span,small,.reason {color:var(--muted)}
.reason {margin-top:8px}
.links a,summary {color:var(--accent);cursor:pointer;font-weight:600;text-decoration:none}
.links a:hover,summary:hover {text-decoration:underline}
.tag {padding:3px 10px;font-size:13px;font-weight:600;border-radius:8px;background:#edf3ff;color:#244788}
.ready {background:#e2f6ed;color:#106345}
.pending,.permission,.warning {background:#fff3d9;color:#865302}
.rejected,.unavailable,.info {background:#e9edf4;color:#415370}
.versions,.pair {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.box,.review,.warning,.message {border-radius:12px;background:white;border:1px solid var(--line);padding:clamp(14px,2vw,22px);margin-top:14px}
.versions h2,small {font-size:13px;color:var(--muted)}
.versions strong {font-size:22px;display:block}
.change,details {border-top:1px solid var(--line);margin-top:14px;padding-top:12px}
.pair>div {border-radius:8px;background:#f4f6fa;padding:10px 14px}
.pair>div+div,.review,.message {background:#edf3ff}
.pair p {white-space:pre-wrap}
.actions {justify-content:flex-end;margin-top:16px}
button,input {font:inherit;color:inherit}
button,input[type=password] {background:white;border-radius:9px;border:1px solid var(--line);padding:8px 14px}
button {cursor:pointer;font-weight:600}
button:hover:enabled {border-color:var(--accent);filter:brightness(.95)}
button:disabled {opacity:.5;cursor:default}
.primary {color:white;background:var(--accent)}
.danger {background:#a63631}
.review label,input[type=password] {display:block;margin-top:10px}
input[type=password] {width:100%}
input[type=checkbox] {margin-right:8px}
.message {color:#223d85;margin-bottom:14px}
@media(max-width:680px) {
  .versions,.pair {grid-template-columns:minmax(0,1fr);gap:7px}
  .versions .box+.box {margin-top:0}
  .heading {margin-top:14px}
}
</style>

