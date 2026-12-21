<template>
  <div v-if="delivery.can_edit" class="record">
    <button type="button" class="action" :aria-expanded="editing" @click="toggle">
      {{ editing ? '收起编辑' : '补充跟进 · 调整排期与执行关联' }}
    </button>
    <form v-if="editing" @submit.prevent="submit">
      <fieldset :disabled="saving">
        <div class="pair">
          <label>负责人<input v-model.trim="form.owner" maxlength="80" placeholder="填写实际负责人" /></label>
          <label>下次跟进<input v-model="form.next_follow_up_on" type="date" /></label>
        </div>
        <label>阻塞原因<textarea v-model.trim="form.blocker" rows="2" maxlength="500" /></label>
        <label>下一步<textarea v-model.trim="form.next" rows="2" maxlength="500" /></label>
        <div class="pair">
          <label>计划开始<input v-model="form.start_on" type="date" /></label>
          <label>计划结束<input v-model="form.end_on" type="date" /></label>
        </div>
        <label v-if="planChanged">排期调整依据<input v-model.trim="form.reason" maxlength="300" required /></label>
        <details>
          <summary>前置依赖 · {{ form.depends_on.length }}</summary>
          <div class="choices">
            <label v-for="t in tasks.filter(t=>t.id !== task.id)" :key="t.id" class="option">
              <input v-model="form.depends_on" type="checkbox" :value="t.id" /> {{ t.title }} <small>{{ t.id }}</small>
            </label>
            <span v-if="tasks.length < 2">没有可选的前置任务。</span>
          </div>
        </details>
        <details>
          <summary>关联执行任务 · {{ form.mission_ids.length }}</summary>
          <p>仅关联已有执行记录。请按编号核对，不会启动执行或授予权限。</p>
          <input v-if="missions.length > 6" v-model.trim="keyword" type="search" placeholder="搜索执行任务或编号" aria-label="搜索执行任务或编号" />
          <div class="choices">
            <label v-for="m in visibleMissions" :key="m.mission_id" class="option">
              <input v-model="form.mission_ids" type="checkbox" :value="m.mission_id" />
              {{ m.title || '执行任务' }} <small>{{ m.mission_id }} · v{{ m.plan_version }}</small>
            </label>
            <span v-if="!visibleMissions.length">没有匹配的项目执行记录。</span>
          </div>
        </details>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <div class="buttons"><button class="action" type="submit">{{ saving ? '保存中…' : '保存调整' }}</button>
          <button type="button" @click="toggle">取消</button></div>
      </fieldset>
    </form>
  </div>
</template>
<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProjectTask } from '@/api/projects'
import { patchTask, errorMessage, type Delivery, type TaskDelivery, type TaskPatch } from './projectDelivery'
const props = defineProps<{projectId:string; task:ProjectTask; tasks:ProjectTask[]; delivery:Delivery; extra:TaskDelivery}>()
const emit = defineEmits<{ saved: [] }>()
const editing = ref(false), saving = ref(false), error = ref(''), keyword = ref('')
function initialForm() {
  const v = props.extra
  return { owner: v.owner || '', next: v.next || '', blocker: v.blocker || '', next_follow_up_on: v.next_follow_up_on || '',
    start_on: v.start_on || '', end_on: v.end_on || '', reason: '',
    depends_on: [...v.depends_on], mission_ids: v.missions.map(m => m.mission_id) }
}
const original = ref(initialForm()), form = ref(initialForm())
const planChanged = computed(() => form.value.start_on !== original.value.start_on || form.value.end_on !== original.value.end_on ||
  JSON.stringify(form.value.depends_on) !== JSON.stringify(original.value.depends_on))
const missions = computed(() => [...new Map([...props.delivery.missions, ...props.extra.missions].map(m => [m.mission_id, m])).values()])
const visibleMissions = computed(() => missions.value.filter(m => [m.title, m.mission_id].join(' ').toLowerCase().includes(keyword.value.toLowerCase())))
function toggle() {
  if (saving.value) return
  editing.value = !editing.value
  original.value = initialForm()
  form.value = initialForm()
  error.value = keyword.value = ''
}
async function submit() {
  if (saving.value) return
  const values: TaskPatch = {}
  const draft = form.value, prev = original.value
  for (const field of ['owner', 'next', 'blocker', 'next_follow_up_on'] as const) {
    if (draft[field] !== prev[field]) values[field] = draft[field]
  }
  if (draft.start_on !== prev.start_on || draft.end_on !== prev.end_on) {
    if (!draft.start_on || !draft.end_on || draft.end_on < draft.start_on) {
      error.value = '请填写完整日期，结束日须不早于开始日。'
      return
    }
    values.start_on = draft.start_on
    values.end_on = draft.end_on
  }
  if (JSON.stringify(draft.depends_on) !== JSON.stringify(prev.depends_on)) values.depends_on = draft.depends_on
  if (JSON.stringify(draft.mission_ids) !== JSON.stringify(prev.mission_ids)) values.mission_ids = draft.mission_ids
  if (planChanged.value) values.reason = draft.reason
  if (!Object.keys(values).length) { error.value = '尚未修改任何字段。'; return }
  saving.value = true
  error.value = ''
  try {
    await patchTask(props.projectId, props.task.id, values)
    editing.value = false
    emit('saved')
  } catch (e) { error.value = errorMessage(e) } finally { saving.value = false }
}
</script>
<style scoped>
.record{margin:14px 0;font-size:14px}.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
fieldset{margin:12px 0;padding:14px;background:var(--el-fill-color-lighter);border:1px solid var(--el-border-color);border-radius:12px;min-width:0}
label{display:block;margin-bottom:10px;font-size:13px}input,textarea,button{font:inherit;border:1px solid var(--el-border-color);border-radius:7px;padding:8px;color:inherit;background:var(--el-bg-color);box-sizing:border-box;min-width:0}
input:not([type=checkbox]),textarea{display:block;width:100%;margin:4px 0 0}textarea{resize:vertical}
button,summary{cursor:pointer}button:disabled{opacity:.65;cursor:wait}.action{color:var(--el-color-primary);border-color:var(--el-color-primary-light-5)}
details{padding:8px 0;border-top:1px solid var(--el-border-color-lighter)}.choices{max-height:200px;overflow:auto;margin:8px 0}.option{margin:0;padding:6px 0;overflow-wrap:anywhere;cursor:pointer}
small,details p{font-size:12px;color:var(--el-text-color-secondary)}.buttons{display:flex;gap:8px;margin-top:12px}.error{color:var(--el-color-danger)}
@media(max-width:480px){.pair{grid-template-columns:1fr;gap:0}}
</style>
