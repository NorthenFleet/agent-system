<template>
  <section class="review-box">
    <div class="review-title">
      <h3>复盘与复验 · {{ openCount }} 项待跟踪</h3>
      <button v-if="delivery.can_edit && tasks.length" type="button" @click="start">{{ creating ? '取消新增' : '＋ 新增改进措施' }}</button>
    </div>
    <p class="hint">未通过的事项持续跟踪。复验只记录改进结果，不会改变任务验收结论。</p>
    <form v-if="creating" @submit.prevent="submit">
      <fieldset :disabled="saving">
        <label>关联任务<select v-model="draft.task_id" required @change="prefill">
          <option v-for="t in tasks" :key="t.id" :value="t.id">{{ t.title }} · {{ t.id }}</option>
        </select></label>
        <label>发现的问题<textarea v-model.trim="draft.issue" required rows="2" maxlength="500" /></label>
        <label>改进措施<textarea v-model.trim="draft.action" required rows="2" maxlength="500" /></label>
        <div class="group">
          <label>负责人<input v-model.trim="draft.owner" required maxlength="80" /></label>
          <label>复验人<input v-model.trim="draft.reviewer" required maxlength="80" /></label>
          <label>复验期限<input type="date" v-model="draft.due_on" required /></label>
        </div>
        <p v-if="error" role="alert">{{ error }}</p>
        <button type="submit" class="primary">{{ saving ? '保存中…' : '保存并跟踪' }}</button>
      </fieldset>
    </form>
    <p v-if="!items.length && !creating">还没有复盘记录。</p>
    <article v-for="item in items" :key="item.id">
      <div class="review-title">
        <button v-if="findTask(item.task_id)" type="button" class="text" @click="emit('locate',item.task_id)">{{ findTask(item.task_id)?.title }}</button>
        <span v-else>{{ item.task_id }}</span>
        <strong :class="item.status">{{ item.status==='verified'?'复验通过':item.status==='failed'?'未通过，继续跟踪':'待复验' }}</strong>
      </div>
      <p>问题　{{ item.issue }}</p>
      <p>改进　{{ item.action }}</p>
      <p class="hint">{{ item.owner }} 负责　·　{{ item.reviewer }} 复验　·　<span :class="{late:item.status!=='verified' && item.due_on < today}">{{ item.due_on }} 到期</span></p>
      <p v-if="item.evidence">复验依据　{{ item.evidence }} <small v-if="item.verified_at"> · {{ item.verified_at }}</small></p>
      <details v-if="item.reviews && item.reviews.length > 1">
        <summary>历次复验 · {{ item.reviews.length }}</summary>
        <p v-for="record in item.reviews" :key="record.id">{{ record.verified_at }} · {{ record.passed?'通过':'未通过' }} · {{ record.evidence }}</p>
      </details>
      <template v-if="delivery.can_edit && item.status !== 'verified'">
        <button v-if="checking !== item.id" type="button" @click="check(item.id)">记录复验</button>
        <form v-else @submit.prevent="verify(item.id)">
          <fieldset :disabled="saving">
            <label>复验结论<select v-model="verdict" required><option value="" disabled>请选择结论</option><option value="failed">未通过，继续跟踪</option><option value="verified">通过，结束跟踪</option></select></label>
            <label>复验依据<textarea v-model.trim="evidence" rows="2" required maxlength="1500" placeholder="复验结果、记录编号或证据路径" /></label>
            <p v-if="error" role="alert">{{ error }}</p>
            <div class="buttons">
              <button type="submit" class="primary">{{ saving ? '保存中…' : '确认复验结果' }}</button>
              <button type="button" @click="checking=''">取消</button>
            </div>
          </fieldset>
        </form>
      </template>
    </article>
  </section>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProjectTask } from '@/api/projects'
import { contextText } from '@/utils/projectFollowup'
import { createAction, verifyAction, errorMessage, type NewAction, type Delivery } from './projectDelivery'
const props = defineProps<{ projectId: string; tasks: ProjectTask[]; today: string; selected?:string; delivery:Delivery }>()
const emit = defineEmits<{ saved: []; locate: [id:string] }>()
const findTask = (id:string) => props.tasks.find(t=>t.id===id)
const items = computed(() => [...props.delivery.actions].sort((a,b)=>Number(a.status==='verified')-Number(b.status==='verified') || a.due_on.localeCompare(b.due_on)))
const openCount = computed(() => items.value.filter(x=>x.status!=='verified').length)
const creating = ref(false), checking = ref(''), error = ref(''), saving = ref(false)
const evidence = ref(''), verdict = ref('')
const draft = ref<NewAction>({ task_id:'', issue:'', action:'', owner:'', reviewer:'', due_on:'' })
function prefill() {
  const task = findTask(draft.value.task_id)
  if (!task) return
  draft.value = {
    task_id:task.id, issue:contextText(task,'blocker'), action:contextText(task,'next'),
    owner:props.delivery.tasks[task.id]?.owner || '', reviewer:'', due_on:contextText(task,'next_follow_up_on')
  }
}
function start() {
  if (saving.value) return
  creating.value = !creating.value
  error.value = checking.value = ''
  if (!creating.value) return
  draft.value.task_id = findTask(props.selected || '')?.id || props.tasks[0]?.id || ''
  prefill()
}
function check(id:string) {
  if (saving.value) return
  creating.value = false
  checking.value = id
  error.value = evidence.value = verdict.value = ''
}
async function submit() {
  if (saving.value || !Object.values(draft.value).every(Boolean)) { error.value = '请填写所有复盘字段。'; return }
  await save(() => createAction(props.projectId, { ...draft.value }))
}
async function verify(id:string) {
  if (saving.value || !verdict.value || !evidence.value) { error.value = '请选择结论并填写复验依据。'; return }
  await save(() => verifyAction(props.projectId, id, verdict.value === 'verified', evidence.value))
}
async function save(action:()=>Promise<unknown>) {
  saving.value = true
  error.value = ''
  try {
    await action()
    checking.value = ''
    creating.value = false
    emit('saved')
  } catch(e) { error.value = errorMessage(e) } finally { saving.value = false }
}
</script>
<style scoped>
.review-box{border-radius:12px;padding:15px;border:1px solid var(--el-border-color);margin:18px 0 0;font-size:14px;overflow-wrap:anywhere}
h3,p{margin:6px 0}h3{font-size:16px}.review-title,.buttons{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.review-title{justify-content:space-between}
label{font-size:13px;display:grid;gap:4px;margin-bottom:10px;min-width:0}input,select,button,textarea{border:1px solid var(--el-border-color);border-radius:7px;font:inherit;color:inherit;background:var(--el-bg-color);padding:8px;min-width:0}
button{cursor:pointer;color:var(--el-color-primary);font-size:13px}button:disabled{opacity:.6;cursor:wait}.primary{background:var(--el-color-primary);color:white}.text{background:none;text-align:left;font-weight:600;padding:0;border:0}
fieldset{padding:10px;background:var(--el-fill-color-lighter);border-radius:10px;border:none;min-width:0}.group{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(140px,100%),1fr));gap:10px}
article{margin-top:14px;padding:14px 0 0;border-top:1px solid var(--el-border-color-light)}.hint{font-size:13px;color:var(--el-text-color-secondary)}
.verified{color:var(--el-color-success)}.open{color:var(--el-color-warning)}.late,.failed,[role=alert]{color:var(--el-color-danger)}textarea{resize:vertical}
</style>
