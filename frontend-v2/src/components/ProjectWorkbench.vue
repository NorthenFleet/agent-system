<template>
  <section class="workbench" :class="{embedded}" aria-label="项目工作台">
    <header v-if="!embedded" class="hero">
      <div><p class="eyebrow">项目中枢 / 工作台</p><h1>项目工作台</h1>
        <p class="subtitle">从项目跟进追到执行、复验与交付。</p></div>
      <button class="overview" type="button" @click="emit('overview')">项目概览 ↗</button>
    </header>
    <div v-if="loadError" class="notice" role="alert">项目数据暂不可用。<button class="link" type="button" @click="emit('retry')">重新加载</button></div>
    <template v-else>
      <div class="controls">
        <select v-if="!embedded" data-testid="project-choice" aria-label="项目" :value="projectId" @change="switchProject">
          <option v-if="!projects.length" value="">没有可用项目</option>
          <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }} · {{ p.tasks?.length || 0 }} 项</option>
        </select>
        <input data-testid="task-search" type="search" v-model.trim="query" aria-label="查找任务" placeholder="查找任务、负责人、智能体或目标" />
        <button type="button" class="overview" :disabled="loading || !project" @click="refresh()">{{ loading ? '加载中…' : '刷新记录' }}</button>
      </div>
      <section v-if="delivery && projectId" :key="projectId" class="project-sources" aria-label="项目执行与图谱">
        <details v-if="delivery.missions.length" class="source-missions">
          <summary>项目执行记录 <b>{{ delivery.missions.length }}</b>　<span>查看版本与执行详情</span></summary>
          <div class="source-list">
            <p>按项目编号汇集当前账号的执行记录。只有已核实的关联才会出现在具体任务下。</p>
            <a v-for="m in delivery.missions" :key="m.mission_id" :href="missionLink(m.mission_id, '')">
              <strong>{{ m.title || m.mission_id }} ↗</strong>
              <small>{{ m.mission_id }} · {{ m.plan_version ? '计划 V'+m.plan_version : '尚未生成计划' }} · {{ executionState(m.status) }}</small>
            </a>
          </div>
        </details>
        <GuidanceEvidence v-if="ownerInbox?.available" :project-id="projectId" />
      </section>
      <nav class="views" aria-label="项目工作台视图">
        <button v-for="item in views" :key="item.key" type="button" :data-testid="'view-'+item.key" :aria-pressed="view===item.key" @click="changeView(item.key)">{{ item.label }}</button>
        <small v-if="savedNotice && !apiError" role="status">{{ savedNotice }}</small>
      </nav>
      <div v-if="missingRoute" class="notice" role="alert">链接指向的项目或任务不可用，未自动打开其他任务。</div>
      <div v-if="apiError" class="notice" role="alert">交付记录暂不可用，仅显示原项目字段。<button type="button" class="link" @click="refresh()">重新加载</button></div>
      <section v-if="view==='followup'" class="metrics" aria-label="筛选任务">
        <button v-for="m in metrics" :key="m.key" type="button" :class="'metric-'+m.key" :data-testid="'metric-'+m.key" :aria-pressed="filter===m.key" @click="changeFilter(m.key)">
          <span>{{ m.label }}</span><strong>{{ m.count }}</strong><small>{{ m.caption }}</small>
        </button>
      </section>
      <div v-if="detail" class="selected-line">
        <span>已选任务</span>
        <button type="button" class="link" @click="openTask(detail)">{{ detail.title }} ↗</button>
        <span v-if="!selectedVisible">当前筛选未包含此任务</span>
        <button class="link" type="button" @click="selected=undefined;syncRoute()">取消选择</button>
      </div>
      <div class="workspace" :class="{'with-selection':detail}">
        <section v-if="view === 'followup'" class="panel" aria-label="项目跟进">
          <div class="panel-head">
            <h2>{{ filter==='risk'?'风险阻塞':filters.find(f=>f.key===filter)?.label || '任务跟进' }}</h2>
            <span aria-live="polite">{{ rows.length }} 项</span>
            <button v-if="filter!=='all' || query" class="link" type="button" @click="clearFilters();syncRoute()">清除筛选</button>
          </div>
          <p v-if="!rows.length" class="notice">{{ tasks.length?'没有匹配的任务。未登记日期的任务不计入日期类指标。':'当前项目还没有任务记录。' }}</p>
          <template v-else>
            <div class="desktop-columns" aria-hidden="true">
              <span>任务 / 优先级</span><span>负责人 / 执行方</span><span>状态 / 阻塞</span><span>下一步</span><span>下次跟进</span>
            </div>
            <ul class="task-list">
              <li v-for="task in rows" :key="task.id" class="task" :class="{picked:selected===task.id}" @click="openTask(task)">
                <div class="task-main">
                  <button class="task-title" type="button" @click.stop="openTask(task)">{{ task.title }}</button>
                  <p><b v-if="task.priority">{{ task.priority }} · </b>{{ contextText(task,'goal') || task.id }}</p>
                </div>
                <div><span class="mobile-label">负责人 / 执行方</span>{{ owner(task) }}<p>{{ agent(task) }}</p></div>
                <div><span class="status" :data-status="task.status">{{ displayStatus(task) }}</span>
                  <p v-if="contextText(task,'blocker')">{{ contextText(task,'blocker') }}</p></div>
                <div><span class="mobile-label">下一步</span>{{ text(task,'next') }}</div>
                <div :class="{late:matches(task,'follow')}"><span class="mobile-label">下次跟进</span>
                  {{ dateField(task,'next_follow_up_on') || (complete(task)?'—':'未登记') }}
                  <p v-if="matches(task,'follow')">{{ dateField(task,'next_follow_up_on')===today?'今天':'已到期' }}</p>
                </div>
              </li>
            </ul>
          </template>
        </section>
        <section v-else-if="view==='weekly'" class="panel" aria-labelledby="weekly-title">
          <div class="panel-head">
            <h2 id="weekly-title">周报与复盘</h2>
            <button type="button" class="link" @click="weekStart=shift(weekStart,-7)">上周</button>
            <input type="date" :value="weekStart" aria-label="选择周内日期" @change="setWeek" />
            <span>至 {{ weekEnd }}</span>
            <button type="button" class="link" @click="weekStart=shift(weekStart,7)">下周</button>
            <button v-if="weekStart!==weekOfToday" type="button" class="link" @click="weekStart=weekOfToday">本周</button>
          </div>
          <template v-if="weekly && delivery">
            <div class="totals">
              <div><span>{{ weekly.baseline_kind==='late'?'补录计划':'周初计划' }}</span><strong>{{ weekly.captured_at ? weekly.planned.length : '—' }}</strong></div>
              <div><span>计划内已验收</span><strong>{{ weekly.captured_at ? weekly.planned_accepted.length : '—' }}</strong></div>
              <div><span>本周新增</span><strong>{{ weekly.added.length }}</strong></div>
              <div><span>计划达成率</span><strong>{{ weekly.captured_at && weekly.rate!=null ? weekly.rate+'%' : '无法计算' }}</strong></div>
            </div>
            <p class="muted" v-if="weekly.captured_at">计划快照取自 {{ weekly.captured_at }}。{{ weekly.baseline_kind==='late'?'已标记为补录快照。':'' }}本周新增单列，达成率按计划内验收数除以计划数计算。</p>
            <p v-else class="muted">该周没有周初计划快照，无法计算达成率。系统在周一记录计划，保留当时的任务范围。</p>
            <div class="breakdown">
              <details v-for="list in weeklyLists" :key="list.label">
                <summary>{{ list.label }} · {{ list.ids.length }}</summary>
                <div v-if="list.ids.length" class="chips">
                  <button v-for="id in list.ids" :key="id" type="button" class="link" :disabled="!taskById.has(id)" @click="locate(id)">{{ titleFor(id) }}</button>
                </div>
              </details>
            </div>
            <ProjectReviewActions :key="projectId" :project-id="projectId" :tasks="tasks" :selected="selected"
              :today="today" :delivery="delivery" @saved="saved(projectId)" @locate="locate" />
          </template>
          <p class="muted">{{ query?'以下列表按搜索词筛选，计划指标与复盘仍按整个项目展示。':'' }}已验收按周期内回执统计。待验收与阻塞显示当前状态。</p>
          <div class="report-grid">
            <section data-testid="weekly-accepted"><h3>周期内已验收 · {{ accepted.length }}</h3>
              <p v-if="!accepted.length">没有同时具备验收日期和回执的记录。</p>
              <ul><li v-for="task in accepted" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button></li></ul>
            </section>
            <section><h3>当前待验收 · {{ reviewing.length }}</h3><p v-if="!reviewing.length">无待验收任务。</p>
              <ul><li v-for="task in reviewing" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button></li></ul>
            </section>
            <section><h3>当前阻塞 · {{ blocked.length }}</h3><p v-if="!blocked.length">无已标记阻塞任务。</p>
              <ul><li v-for="task in blocked" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button><small> · {{ text(task,'blocker') }}</small></li></ul>
            </section>
            <section><h3>下周期已排跟进 · {{ nextWeek.length }}</h3><p v-if="!nextWeek.length">没有登记跟进日期的任务。</p>
              <ul><li v-for="task in nextWeek" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button><small> · {{ text(task,'next') }}</small></li></ul>
            </section>
          </div>
        </section>
        <section v-else class="panel" aria-labelledby="gantt-title">
          <div class="panel-head"><h2 id="gantt-title">进度甘特图</h2><span v-if="bounds">{{ bounds.first }} 至 {{ bounds.last }}</span></div>
          <div class="totals">
            <div><span>已排期</span><strong>{{ scheduled.length }}</strong></div>
            <div><span>预计延期</span><strong class="late">{{ delivery?delayed.length:'—' }}</strong></div>
            <div><span>里程碑</span><strong>{{ milestones.length }}</strong></div>
            <div><span>未排期</span><strong>{{ unscheduled.length }}</strong></div>
          </div>
          <div class="legend"><span>原计划</span><span>最新预测</span><span>实际验收</span><span>今天</span><span>截止节点</span></div>
          <div data-testid="gantt-scheduled">
            <p v-if="!scheduled.length" class="notice">没有完整的起止日期。可从下方未排期任务进入详情补充。</p>
            <ul v-else class="timeline">
              <li v-for="item in scheduled" :key="item.task.id" :class="{picked:selected===item.task.id}">
                <div><button class="link" type="button" @click="openTask(item.task)">{{ item.task.title }}</button>
                  <small>{{ item.start }} 至 {{ item.end }}</small></div>
                <div class="track" aria-hidden="true">
                  <i :style="barStyle(item.start,item.end)" />
                  <i v-if="item.forecastStart && item.forecastEnd && item.forecastStart<=item.forecastEnd" class="forecast" :style="barStyle(item.forecastStart,item.forecastEnd)" />
                  <b v-if="marker(today)" :style="{left:marker(today)}" title="今天" />
                  <em v-if="item.actual" :style="{left:marker(item.actual)}" />
                </div>
                <div><span :class="{late:item.delta!=null && item.delta>0}">{{ item.actual?'验收':item.forecastEnd?'预计':'待核实' }} {{ item.actual || item.forecastEnd }}</span>
                  <small>{{ deltaLabel(item.delta) }} {{ item.meta?.affects.length?' · 影响 '+item.meta.affects.length+' 项':'' }}</small>
                </div>
              </li>
            </ul>
          </div>
          <section v-if="milestones.length">
            <h3>里程碑与截止节点</h3>
            <ul class="timeline">
              <li v-for="task in milestones" :key="task.id" :class="{picked:selected===task.id}">
                <div><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button>
                  <small>{{ milestone(task) || '任务截止' }}</small></div>
                <div class="track" aria-hidden="true">
                  <em v-if="deadline(task)" class="deadline" :style="{left:marker(deadline(task))}" />
                  <b v-if="marker(today)" :style="{left:marker(today)}" />
                </div>
                <div :class="{late:pastDue(task)}">{{ deadline(task) || '日期待补' }}
                  <small>{{ pastDue(task)?'已过截止日 '+(day(today)-day(deadline(task)))+' 天':displayStatus(task) }}</small>
                </div>
              </li>
            </ul>
          </section>
          <details v-if="dependent.length" open><summary>前置依赖 · {{ dependent.length }} 项任务</summary>
            <p v-for="t in dependent" :key="t.id" class="chips"><button type="button" class="link" @click="openTask(t)">{{ t.title }}</button>
              <small>依赖</small><button v-for="id in taskExtra(t)?.depends_on" :key="id" type="button" class="link" :disabled="!taskById.has(id)" @click="locate(id)">{{ titleFor(id) }}</button></p>
          </details>
          <section data-testid="gantt-unscheduled"><h3>未排期 · {{ unscheduled.length }}</h3><div class="chips"><button v-for="task in unscheduled" :key="task.id" class="link" type="button" @click="openTask(task)">{{ task.title }}</button></div></section>
        </section>
        <section v-if="detail" class="panel summary" aria-label="所选任务摘要">
          <p class="eyebrow">{{ detail.id }}</p>
          <h2>{{ detail.title }}</h2>
          <span class="status" :data-status="detail.status">{{ displayStatus(detail) }}</span>
          <p>{{ owner(detail) }} · {{ agent(detail) }}</p>
          <div class="next"><b>下一步</b><p>{{ text(detail,'next') }}</p><small>下次跟进　{{ dateField(detail,'next_follow_up_on') || '未登记' }}</small></div>
          <h3>执行与验收</h3>
          <p>{{ extra?.missions.length ? extra.missions.length + ' 条关联执行' : '暂无关联执行记录' }}</p>
          <p>{{ extra?.actual_on ? '验收日期　'+extra.actual_on : '暂无有效验收日期' }}</p>
          <p v-if="extra?.forecast_reason">{{ extra.forecast_reason }}</p>
          <button type="button" class="primary" @click="openTask(detail)">执行详情与指导依据 ↗</button>
        </section>
      </div>
    </template>
    <el-drawer v-model="detailOpen" title="任务详情" :size="drawerSize">
      <div v-if="detail" :key="projectId+'/'+detail.id" class="detail-body">
        <div class="detail-heading">
          <p class="eyebrow">{{ project?.name }} · {{ detail.id }}</p><h2>{{ detail.title }}</h2>
          <span class="status" :data-status="detail.status">{{ displayStatus(detail) }}</span>
          <span v-if="detail.priority">　{{ detail.priority }}</span>
        </div>
        <div class="chips"><button v-for="item in views.filter(x=>x.key!==view)" :key="item.key" class="link" type="button" @click="changeView(item.key)">转到{{ item.label }} →</button></div>
        <p v-if="savedNotice && !apiError" class="muted" role="status">{{ savedNotice }}</p>
        <p v-if="apiError" class="notice">交付记录暂不可用。<button type="button" class="link" @click="refresh()">重试</button></p>
        <section class="detail-section">
          <h3>当前跟进</h3>
          <dl><dt>负责人</dt><dd>{{ owner(detail) }}</dd><dt>执行智能体</dt><dd>{{ agent(detail) }}</dd>
            <dt>阻塞</dt><dd>{{ text(detail,'blocker') }}</dd><dt>下一步</dt><dd>{{ text(detail,'next') }}</dd>
            <dt>下次跟进</dt><dd>{{ dateField(detail,'next_follow_up_on') || '未登记' }}</dd>
            <dt>验收到期</dt><dd>{{ dateField(detail,'acceptance_due_on') || '未登记' }}</dd></dl>
          <ProjectTaskEditor v-if="delivery && extra && !loading" :project-id="projectId" :task="detail" :tasks="tasks" :delivery="delivery" :extra="extra" @saved="saved(projectId)" />
        </section>
        <section class="detail-section">
          <h3>关联执行与指导依据</h3>
          <p v-if="loading">正在核对执行记录…</p>
          <template v-else-if="extra?.missions.length">
            <div v-for="mission in extra.missions" :key="mission.mission_id" class="execution">
              <a class="link" :href="missionLink(mission.mission_id,detail.id)">{{ mission.title || mission.mission_id }} · 查看执行 ↗</a>
              <p>{{ mission.agent || '执行方待核实' }} · {{ statusLabel(mission.status) }} · {{ mission.step || '步骤待核实' }}</p>
              <small>{{ mission.mission_id }} · 计划 v{{ mission.plan_version }}</small>
              <GuidanceEvidence :mission-id="mission.mission_id" :plan-version="mission.plan_version" :project-id="projectId" />
            </div>
          </template>
          <template v-else-if="delivery">
            <p>暂无已核实的执行关联。不会按任务标题推断。</p>
            <GuidanceEvidence :project-id="projectId" />
          </template>
        </section>
        <section class="detail-section">
          <h3>验收标准与证据</h3>
          <ul v-if="detail.acceptance_criteria?.length"><li v-for="(c,i) in detail.acceptance_criteria" :key="i">{{ c }}</li></ul>
          <p v-else>验收标准未登记。</p>
          <p>验收证据　{{ text(detail,'acceptance_evidence') }}</p>
          <ul v-if="pointEvidence.length"><li v-for="p in pointEvidence" :key="p.id">{{ p.title }}　{{ p.completion_evidence }}</li></ul>
          <p>实际验收日　{{ plan(detail).actual || '未核实' }}</p>
        </section>
        <section v-if="extra" class="detail-section">
          <h3>排期与延期影响</h3>
          <dl>
            <dt>截止节点</dt><dd :class="{late:pastDue(detail)}">{{ deadline(detail) || '待补' }}　{{ milestone(detail) }} {{ pastDue(detail)?'已过截止日':'' }}</dd>
            <dt>原计划</dt><dd>{{ extra.baseline_start_on || '待补' }} 至 {{ extra.baseline_end_on || '待补' }}</dd>
            <dt>当前计划</dt><dd>{{ extra.start_on || '待补' }} 至 {{ extra.end_on || '待补' }}</dd>
            <dt>最新预测</dt><dd>{{ extra.forecast_end_on || '待核实' }} {{ extra.actual_on?'':deltaLabel(plan(detail).delta) }}</dd>
            <dt>预测依据</dt><dd>{{ extra.forecast_reason || '未登记' }}</dd>
            <dt>前置依赖</dt><dd><span v-if="!extra.depends_on.length">未登记</span><button v-for="id in extra.depends_on" :key="id" type="button" class="link" :disabled="!taskById.has(id)" @click="locate(id)">{{ titleFor(id) }} ↗</button></dd>
            <dt>影响任务</dt><dd><span v-if="!extra.affects.length">暂无已登记的下游任务</span><button v-for="id in extra.affects" :key="id" type="button" class="link" :disabled="!taskById.has(id)" @click="locate(id)">{{ titleFor(id) }} ↗</button></dd>
          </dl>
          <details v-if="extra.revisions.length"><summary>排期变更 · {{ extra.revisions.length }}</summary><p v-for="(r,i) in extra.revisions" :key="i">{{ r.start_on }} 至 {{ r.end_on }} · {{ r.reason }} <small>{{ r.at }}</small></p></details>
        </section>
        <section class="detail-section"><h3>需求与目标</h3><dl><dt>需求</dt><dd>{{ contextText(detail,'requirement') || detail.description || '未登记' }}</dd><dt>目标</dt><dd>{{ text(detail,'goal') }}</dd></dl></section>
        <section class="detail-section"><h3>历史记录</h3><p>{{ text(detail,'history_summary') }}</p></section>
      </div>
    </el-drawer>
  </section>
</template>
<script setup lang="ts">
import { computed, inject, onMounted, onUnmounted, ref, watch } from 'vue'
import { routeLocationKey, routerKey } from 'vue-router'
import type { Project, ProjectTask } from '@/api/projects'
import { beijingDate, contextText, dateOnly, isVerified, matchesFollowup, statusLabel } from '@/utils/projectFollowup'
import GuidanceEvidence from './GuidanceEvidence.vue'
import ProjectTaskEditor from './ProjectTaskEditor.vue'
import ProjectReviewActions from './ProjectReviewActions.vue'
import { agentName, complete, day, loadDelivery, monday, shift, visible, withDelivery,
  type Delivery, type DeliveryFilter } from './projectDelivery'

const props = defineProps<{
  projects: Project[]; today?: string; loadError?: boolean; embedded?: boolean
  initialProject?: string; initialTask?: string; initialFilter?: string; initialView?: string
}>()
const emit = defineEmits<{ overview: []; retry: []; 'select-project': [id:string]; 'delivery-change': [id:string] }>()
const views = [
  {key:'followup',label:'项目跟进'}, {key:'weekly',label:'周报与复盘'}, {key:'gantt',label:'进度甘特图'}
] as const
type View = typeof views[number]['key']
const filters = [
  {key:'follow',label:'待跟进',caption:'已到跟进日'},
  {key:'overdue',label:'进行中逾期',caption:'超过验收到期日'},
  {key:'blocked',label:'受阻',caption:'已标记阻塞'},
  {key:'review',label:'待验收',caption:'等待验收结论'},
  {key:'incomplete',label:'信息待补',caption:'缺负责人或跟进日'},
  {key:'paused',label:'暂停',caption:'单列，不计入逾期'}
] as const
const route = inject(routeLocationKey, undefined), router = inject(routerKey, undefined)
function param(name:string) {
  if (props.embedded) return ''
  const value = route?.query[name]
  return typeof value === 'string' ? value : ''
}
const view = ref<View>('followup'), filter = ref<DeliveryFilter>('all'), query = ref('')
const chosen = ref(''), selected = ref<string>(), detailOpen = ref(false)
const today = ref(props.today || beijingDate()), weekStart = ref(monday(today.value))
const weekEnd = computed(()=>shift(weekStart.value,6))
const weekOfToday = computed(()=>monday(today.value))
const width = ref(typeof window==='undefined'?1024:window.innerWidth)
const resize = ()=>{width.value=window.innerWidth}
let timer: ReturnType<typeof setInterval> | undefined
onMounted(()=>{
  window.addEventListener('resize',resize)
  if (!props.today) timer = setInterval(()=>{
    const wasCurrent = weekStart.value === weekOfToday.value
    today.value = beijingDate()
    if (wasCurrent) weekStart.value = weekOfToday.value
  }, 30000)
})
onUnmounted(()=>{ window.removeEventListener('resize',resize); if(timer) clearInterval(timer); pending?.abort() })

const activeCount = (p:Project)=>(p.tasks||[]).filter(t=>!complete(t)).length
const preferred = computed(()=>[...props.projects].sort((a,b)=>activeCount(b)-activeCount(a) || (b.tasks?.length||0)-(a.tasks?.length||0))[0])
const project = computed(()=>props.projects.find(p=>p.id===chosen.value) || preferred.value)
const projectId = computed(()=>project.value?.id || '')
const ownerInbox = inject<import('vue').Ref<{ available: boolean } | undefined> | null>('zhixing-inbox',null)
function executionState(s:string) {
  const names:Record<string,string> = {waiting_feedback:'等待反馈', awaiting_approval:'等待批准', running:'执行中', planning:'规划中', evaluating:'评估中', received:'待规划', failed:'失败'}
  return names[s] || statusLabel(s)
}

const delivery = ref<Delivery>(), loading = ref(false), apiError = ref(false), savedNotice = ref('')
let pending: AbortController | undefined
async function refresh(reset=false) {
  pending?.abort()
  if (reset) { delivery.value = undefined; savedNotice.value = '' }
  apiError.value = false
  if (!projectId.value || props.loadError || !weekStart.value) { loading.value = false; return }
  const controller = pending = new AbortController()
  loading.value = true
  try {
    const {data} = await loadDelivery(projectId.value, weekStart.value, controller.signal)
    if (!data?.tasks || !data?.weekly || data.weekly.week_start!==weekStart.value) throw new Error('invalid response')
    if (!controller.signal.aborted) delivery.value = data
  } catch {
    if (!controller.signal.aborted) { apiError.value = true; delivery.value = undefined }
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}
function saved(id:string) {
  emit('delivery-change', id)
  if (id!==projectId.value) return
  savedNotice.value = '记录已保存'
  void refresh()
}
watch([projectId, weekStart, ()=>props.loadError], ()=>{void refresh(true)}, { immediate:true })
function clearFilters(){ filter.value='all'; query.value='' }
function syncRoute() {
  if (props.embedded || !router || !route || !projectId.value) return
  void router.replace({ query: { ...route.query, project_id:projectId.value, task_id:selected.value,
    view:view.value, filter:filter.value==='all' ? undefined : filter.value } })
}
function switchProject(e: Event) {
  chosen.value = (e.target as HTMLSelectElement).value
  selected.value = undefined
  detailOpen.value = false
  clearFilters()
  emit('select-project', chosen.value)
  syncRoute()
}
function changeView(v:View){ view.value=v; detailOpen.value=false; syncRoute() }
function changeFilter(f:DeliveryFilter){ filter.value=filter.value===f?'all':f; syncRoute() }
function setWeek(e:Event) {
  const input = e.target as HTMLInputElement
  if (dateOnly(input.value)) weekStart.value = monday(input.value)
  input.value = weekStart.value
}
const taskExtra = (t:ProjectTask)=>delivery.value?.tasks[t.id]
const tasks = computed(()=>(project.value?.tasks||[]).map(t=>withDelivery(t,taskExtra(t))))
const taskById = computed(()=>new Map(tasks.value.map(t=>[t.id,t])))
const titleFor = (id:string)=>taskById.value.get(id)?.title || id
const detail = computed(()=>selected.value ? taskById.value.get(selected.value) : undefined)
const extra = computed(()=>detail.value ? taskExtra(detail.value) : undefined)
const drawerSize = computed(()=>width.value <= 760 ? '100%' : 'min(720px, 92vw)')
const owner = (t:ProjectTask)=>taskExtra(t)?.owner || contextText(t,'owner') || '待指定'
const agent = (t:ProjectTask)=>agentName(t,taskExtra(t))
const text = (t:ProjectTask,key:string)=>contextText(t,key)||'未登记'
const dateField = (t:ProjectTask,key:string)=>dateOnly(t.context?.[key])
const displayStatus = (t:ProjectTask)=>t.status==='accepted'&&!isVerified(t)?'标记已验收 · 缺证据':statusLabel(t.status)
const pointEvidence = computed(()=>(detail.value?.development_points??[]).filter(p=>p.completion_evidence?.trim()))
const missionLink = (id:string, task:string)=>'/command-center?' + new URLSearchParams({mission_id:id,project_id:projectId.value,task_id:task})
const missingRoute = ref(false)
watch(()=>[props.initialProject || param('project_id'), props.initialTask || param('task_id'),
  props.initialFilter || param('filter'), props.initialView || param('view'), Boolean(props.projects.length)] as const,
  ([p,t,f,v,ready],prev)=>{
    if (!ready) return
    const projectChanged = p && p !== chosen.value
    if (projectChanged) {
      query.value = ''
      chosen.value = p
      selected.value = undefined
      detailOpen.value = false
    }
    const stale = Boolean(p && projectId.value!==p)
    missingRoute.value = stale || Boolean(t && (!p || !taskById.value.has(t)))
    if (t && !missingRoute.value && selected.value !== t) { selected.value=t; detailOpen.value=true }
    if (!props.embedded && !t && prev?.[1]) { selected.value=undefined; detailOpen.value=false }
    if (props.embedded && prev && f!==prev[2]) {
      const keepDetail = Boolean(t && detailOpen.value && t===selected.value)
      focusFilter(f)
      if (keepDetail) detailOpen.value = true
      if (v && v!==prev[3]) view.value = views.find(x=>x.key===v)?.key || 'followup'
    }
    else if (!prev || f!==prev[2] || v!==prev[3] || !prev[4]) {
      filter.value = f==='risk'?'risk':filters.find(x=>x.key===f)?.key || 'all'
      view.value = views.find(x=>x.key===v)?.key || 'followup'
    }
  },{immediate:true})
watch(projectId, (id, prev)=>{
  if (!prev || id===prev) return
  if (chosen.value!==id) { selected.value=undefined; detailOpen.value=false; clearFilters() }
})
function openTask(task: ProjectTask) {
  selected.value = task.id
  detailOpen.value = true
  syncRoute()
}
function locate(id:string) {
  const t=taskById.value.get(id)
  if (t) openTask(t)
}
const searched = computed(()=>{
  const q=query.value.toLocaleLowerCase()
  return !q ? tasks.value : tasks.value.filter(t=>[t.id,t.title,owner(t),agent(t),contextText(t,'goal'),contextText(t,'next'),contextText(t,'blocker')]
    .some(v=>v.toLocaleLowerCase().includes(q)))
})
const matches = (t:ProjectTask,f:DeliveryFilter)=>visible(t,taskExtra(t),f,today.value)
const metrics = computed(()=>filters.map(f=>({...f,count:searched.value.filter(t=>matches(t,f.key)).length})))
function rank(t: ProjectTask) {
  if (matches(t,'overdue')) return 0
  if (t.status==='blocked') return 1
  if (matches(t,'follow')) return 2
  if (matches(t,'review')) return 3
  if (complete(t)) return 6
  return t.status==='paused'?5:4
}
const rows = computed(()=>searched.value.filter(t=>matches(t,filter.value)).sort((a,b)=>rank(a)-rank(b)))
const selectedVisible = computed(()=>(view.value==='followup'?rows.value:searched.value).some(t=>t.id===selected.value))
const weekly = computed(()=>delivery.value?.weekly)
const accepted = computed(()=>searched.value.filter(t=>{
  const d = dateField(t,'accepted_on')
  return weekly.value ? weekly.value.accepted.includes(t.id) : isVerified(t) && d && d>=weekStart.value && d<=weekEnd.value
}))
const reviewing = computed(()=>searched.value.filter(t=>matches(t,'review')))
const blocked = computed(()=>searched.value.filter(t=>t.status==='blocked'))
const nextWeek = computed(()=>searched.value.filter(t=>{
  const d = dateField(t,'next_follow_up_on')
  return Boolean(weekEnd.value) && d>weekEnd.value && d<=shift(weekEnd.value,7) && matchesFollowup(t,'follow',d)
}))
const weeklyLists = computed(()=>{
  const w = weekly.value
  if (!w) return []
  const lists = [
    {label:'本周新增',ids:w.added},
    {label:'当前缺少验收日期或凭据',ids:w.missing_evidence}
  ]
  if (w.captured_at) lists.unshift(
    {label:'计划内已验收',ids:w.planned_accepted},
    {label:'计划内未验收',ids:w.planned.filter(id=>!w.planned_accepted.includes(id) && !w.version_changed?.includes(id))},
    {label:'已验收但版本变更',ids:w.version_changed || []},
    {label:'跨期验收',ids:w.carryover}
  )
  return lists
})
function plan(task:ProjectTask) {
  const meta = taskExtra(task)
  const start = dateOnly(meta?.baseline_start_on) || dateOnly(meta?.start_on) || dateField(task,'planned_start_on')
  const end = dateOnly(meta?.baseline_end_on) || dateOnly(meta?.end_on) || dateField(task,'planned_end_on')
  const forecastStart = dateOnly(meta?.forecast_start_on)
  const forecastEnd = dateOnly(meta?.forecast_end_on)
  const actual = meta ? dateOnly(meta.actual_on) : isVerified(task) ? dateField(task,'accepted_on') : ''
  const delta = end && (actual || forecastEnd) ? day(actual || forecastEnd) - day(end) : null
  return {task,start,end,forecastStart,forecastEnd,actual,delta,meta}
}
const valid = (p:ReturnType<typeof plan>)=>Boolean(p.start && p.end && p.end>=p.start)
const scheduled = computed(()=>searched.value.map(plan).filter(valid).sort((a,b)=>a.start.localeCompare(b.start)))
const unscheduled = computed(()=>searched.value.map(plan).filter(p=>!valid(p)).map(p=>p.task))
const deadline = (task:ProjectTask)=>dateField(task,'milestone_on') || dateField(task,'deadline') || dateOnly(taskExtra(task)?.deadline)
const milestone = (task:ProjectTask)=>contextText(task,'milestone') || taskExtra(task)?.milestone || ''
const milestones = computed(()=>searched.value.filter(t=>deadline(t) || milestone(t))
  .sort((a,b)=>(deadline(a)||'9999').localeCompare(deadline(b)||'9999')))
const pastDue = (t:ProjectTask)=>!complete(t) && !!deadline(t) && deadline(t)<today.value
const dependent = computed(()=>searched.value.filter(t=>taskExtra(t)?.depends_on?.length))
const delayed = computed(()=>scheduled.value.filter(t=>!t.actual && t.delta!==null && t.delta>0))
const bounds = computed(()=>{
  const dates = scheduled.value.flatMap(p=>[p.start,p.end,p.actual,p.forecastStart,p.forecastEnd]).concat(milestones.value.map(deadline)).filter(Boolean).sort()
  if(!dates.length) return null
  const first=dates[0]!,last=dates[dates.length-1]!
  return {first,last,range:day(last)-day(first)+1}
})
function barStyle(start:string,end:string){
  const b=bounds.value
  return b?{left:(day(start)-day(b.first))/b.range*100+'%',width:(day(end)-day(start)+1)/b.range*100+'%'}:{}
}
function marker(d:string) {
  const b=bounds.value
  return b && d>=b.first && d<=b.last ? ((day(d)-day(b.first)+.5)/b.range*100)+'%' : undefined
}
function deltaLabel(value:number|null) {
  return value===null?'':value===0?'按期':(value>0?'延期 ':'提前 ')+Math.abs(value)+' 天'
}
function focusFilter(key:string) {
  view.value = 'followup'
  filter.value = key==='risk'?'risk':filters.find(x=>x.key===key)?.key || 'all'
  query.value = ''
  detailOpen.value = false
}
function focusView(key:string) {
  const target = views.find(x=>x.key===key)
  if (target) changeView(target.key)
}
defineExpose({ focusFilter, focusView })
</script>
<style scoped>
.workbench{--panel:var(--el-bg-color);--edge:var(--el-border-color-light);--ink:var(--el-text-color-primary);--muted:var(--el-text-color-secondary);color:var(--ink);max-width:1500px;margin:auto}
.hero{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:clamp(15px,2.2vw,30px);border:1px solid var(--edge);border-radius:16px;background:linear-gradient(115deg,var(--el-color-primary-light-9),var(--panel) 65%);margin-bottom:14px}
.hero h1{margin:4px 0 8px;font-size:clamp(24px,3vw,34px);letter-spacing:-.03em}.eyebrow{font-size:12px;font-weight:700;margin:0;color:var(--el-color-primary)}.subtitle,.muted{margin:4px 0;color:var(--muted);font-size:14px}
button{font:inherit;cursor:pointer}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--el-color-primary);outline-offset:2px}
.overview,.views button,.controls select,.controls input,.panel-head input{border:1px solid var(--edge);background:var(--panel);color:var(--ink);border-radius:8px;padding:8px 12px}
.overview{white-space:nowrap}.controls{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) auto;gap:12px}.controls label{display:grid;gap:4px;min-width:0;font-size:13px;color:var(--muted)}
.controls input,.controls select{width:100%;min-width:0;box-sizing:border-box;font:inherit}
.views{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.views button[aria-pressed=true]{color:var(--el-color-primary);background:var(--el-color-primary-light-9);border-color:var(--el-color-primary);font-weight:700}
.metrics{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;margin-bottom:14px}.metrics button{display:grid;gap:3px;text-align:left;border:1px solid var(--edge);border-radius:12px;padding:13px;color:var(--ink)}.metrics button[aria-pressed=true]{border-color:var(--el-color-primary);box-shadow:inset 0 0 0 1px var(--el-color-primary)}.metrics strong{font-size:29px;line-height:1.1}.metrics small{color:var(--muted)}
.metric-follow{background:var(--el-color-primary-light-9)}.metric-overdue{background:var(--el-color-danger-light-9)}.metric-review{background:var(--el-color-warning-light-9)}.metric-paused{background:var(--el-fill-color-light)}
.panel{border:1px solid var(--edge);background:var(--panel);padding:clamp(12px,1.7vw,22px);border-radius:14px}.panel-head{display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin:0 0 10px}.panel-head h2{margin:0 auto 0 0;font-size:18px}.panel-head span{color:var(--muted);font-size:13px}
.task-list,.timeline{list-style:none;margin:0;padding:0}.task,.desktop-columns{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,.8fr) minmax(0,1fr) minmax(0,1.4fr) minmax(0,.8fr);gap:11px;padding:11px 8px;font-size:14px}.desktop-columns{font-size:12px;color:var(--muted);background:var(--el-fill-color-light);border-radius:7px}.task{border-bottom:1px solid var(--edge)}.task:last-child{border:0}.task div,.detail-section dd{min-width:0;overflow-wrap:anywhere}.task p{margin:4px 0 0;color:var(--muted);font-size:12px}
.task-title,.link{padding:2px 0;border:0;background:transparent;color:var(--el-color-primary);text-align:left;overflow-wrap:anywhere}.task-title{font-weight:700}.mobile-label{display:none}
.status{display:inline-block;background:var(--el-fill-color-light);font-size:12px;padding:3px 7px;border-radius:7px}.status[data-status=blocked]{background:var(--el-color-danger-light-9)}.notice{padding:11px 0;color:var(--muted)}
.report-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px}.report-grid section{border:1px solid var(--edge);padding:12px;border-radius:10px}.report-grid h3,.detail-section h3{margin:0 0 8px;font-size:15px}.timeline li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) minmax(0,2fr);align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--edge);font-size:13px}.track{height:12px;background:var(--el-fill-color-light);position:relative;border-radius:4px}.track i,.track b{position:absolute;top:0;height:100%;background:var(--el-color-primary);border-radius:4px}.track b{width:2px;background:var(--el-color-danger)}
.detail-section{padding:13px 0;border-top:1px solid var(--edge);margin-top:12px}.detail-section dl{display:grid;grid-template-columns:5em minmax(0,1fr);gap:8px}.detail-section dd{margin:0;white-space:pre-wrap}

.workbench{container-type:inline-size;min-width:0;overflow-wrap:anywhere}
.workbench *, .detail-body *{box-sizing:border-box}
.workspace{display:grid;align-items:start;grid-template-columns:minmax(0,1fr);gap:14px}
.summary{display:none}.selected-line,.chips,.legend{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;margin:10px 0;font-size:13px}
.selected-line{padding:8px 12px;background:var(--el-color-primary-light-9);border-radius:9px}
.selected-line button:last-child{margin-left:auto}
input,button,select{font:inherit}button:disabled{cursor:default;opacity:.6}
.views{gap:18px;border-bottom:1px solid var(--edge);align-items:center;margin:14px 0}
.views button,.views button[aria-pressed=true]{padding:6px 2px 10px;border:0;border-radius:0;border-bottom:3px solid transparent;background:none}
.views button[aria-pressed=true]{border-color:var(--el-color-primary)}
.views small{margin-left:auto;color:var(--el-color-success)}
.metric-blocked{background:var(--el-color-danger-light-9)}.metric-incomplete{background:var(--el-color-warning-light-9)}
.metric-blocked strong,.metric-overdue strong,.late{color:var(--el-color-danger)}
.metric-review strong{color:var(--el-color-warning)}
.embedded .controls{grid-template-columns:minmax(0,1fr) auto}
.embedded .metrics{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
.embedded .metrics button{padding:4px 10px;display:flex;align-items:center;gap:6px;font-size:12px;border-radius:20px;background:var(--panel);box-shadow:none}
.embedded .metrics button[aria-pressed=true]{color:var(--el-color-primary);background:var(--el-color-primary-light-9)}
.embedded .metrics strong{font-size:13px}.embedded .metrics small{display:none}
.panel{min-width:0}.panel-head{font-size:14px}.panel-head input{max-width:100%}.panel h3{font-size:15px;margin:14px 0 8px}
.task,.desktop-columns{grid-template-columns:minmax(0,1.65fr) minmax(0,1.14fr) minmax(0,1fr) minmax(0,1.3fr) minmax(80px,.8fr);align-items:center;padding:14px 10px;font-size:13px}
.desktop-columns{font-size:12px;padding:9px 10px}.task{cursor:pointer}.task-title{color:var(--ink);font-size:14px}
.task:hover,.timeline li:hover,.picked{background:var(--el-color-primary-light-9)}
.picked{box-shadow:inset 3px 0 var(--el-color-primary)}
.task p{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.status[data-status=blocked]{color:var(--el-color-danger)}
.status[data-status=accepted]{color:var(--el-color-success);background:var(--el-color-success-light-9)}
.status[data-status=review]{background:var(--el-color-warning-light-9);color:var(--el-color-warning)}
.link{text-decoration:none}.link:hover,.task-title:hover{text-decoration:underline}
.report-grid ul{padding-left:16px;margin:0}.report-grid p,.muted{font-size:13px;margin:10px 0}.report-grid{font-size:14px}
.totals,.breakdown{display:grid;gap:10px;grid-template-columns:repeat(4,minmax(0,1fr));margin:10px 0}
.totals>div{padding:14px;background:var(--el-fill-color-light);border-radius:10px;font-size:13px}
.totals strong{font-size:22px;display:block;margin-top:6px}
.breakdown{grid-template-columns:repeat(2,minmax(0,1fr))}summary{cursor:pointer;font-size:14px;font-weight:600;padding:8px 0}
.legend{color:var(--muted);font-size:12px}.legend span:before{content:'';display:inline-block;width:14px;height:7px;margin-right:6px;border-radius:4px;background:var(--el-text-color-placeholder)}
.legend span:nth-child(2):before{background:var(--el-color-primary)}
.legend span:nth-child(3):before,.legend span:nth-child(5):before{background:var(--el-color-success);transform:rotate(45deg);width:8px;height:8px;border-radius:1px}
.legend span:nth-child(4):before{width:2px;height:10px;background:var(--el-color-danger)}
.legend span:nth-child(5):before,.track em.deadline{background:var(--el-color-warning)}
.timeline li{grid-template-columns:minmax(0,1.2fr) minmax(0,2fr) minmax(0,1fr);gap:15px;padding:11px 9px}
.timeline small{display:block;font-size:12px;color:var(--muted);margin:4px 0}
.track{height:36px;background:repeating-linear-gradient(90deg,var(--edge) 0 1px,transparent 1px 14.28%)}
.track i{height:7px;top:6px;background:var(--el-text-color-placeholder);min-width:2px}
.track i.forecast{top:21px;background:var(--el-color-primary)}
.track em{position:absolute;top:20px;transform:translateX(-50%) rotate(45deg);border-radius:1px;background:var(--el-color-success);width:10px;height:10px}
.track em.deadline{top:12px}.summary h2{font-size:18px}.summary p{font-size:14px}
.next{background:var(--el-color-primary-light-9);padding:12px;border-radius:8px;font-size:14px}
.primary{width:100%;background:var(--el-color-primary);border-radius:8px;color:#fff;padding:10px 12px;border:none;font-size:14px}
.detail-body{overflow-wrap:anywhere;--edge:var(--el-border-color-light);--muted:var(--el-text-color-secondary);font-size:14px;line-height:1.55}
.detail-heading h2{margin:4px 0 9px;font-size:21px}.detail-section{padding:12px 0 0}
.detail-section dt{color:var(--muted)}.detail-section p{white-space:pre-wrap}.detail-section dd .link{display:block}
.execution{background:var(--el-fill-color-lighter);padding:12px;border-radius:9px;margin-top:10px}
.execution small{color:var(--muted)}
@container (min-width:1060px){.workspace.with-selection{grid-template-columns:minmax(0,1fr) minmax(265px,26%)}.summary{display:block;position:sticky;top:12px}}
@container (max-width:960px){.metrics{grid-template-columns:repeat(3,minmax(0,1fr))}.metrics button{padding:9px}.metrics strong{font-size:22px}}
@container (max-width:740px){
  .controls{grid-template-columns:minmax(0,1fr) auto;gap:8px}.controls select{grid-column:1/-1}.controls select,.controls input{padding:8px;font-size:13px}
  .views{font-size:13px;gap:12px}.overview{font-size:13px}.hero{align-items:flex-start}.hero .subtitle,.desktop-columns{display:none}
  .task{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;padding:12px 7px}.task-main{grid-column:1/-1}
  .mobile-label{display:block;color:var(--muted);font-size:11px}.report-grid,.breakdown{grid-template-columns:1fr}
  .timeline li{grid-template-columns:1fr 1fr;gap:5px}.timeline li div:last-child{text-align:right}.track{grid-column:1/-1;grid-row:2}
  .metrics,.totals{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.totals>div{padding:9px}.totals strong{font-size:18px}
}
.project-sources{display:flex;flex-wrap:wrap;align-items:flex-start;gap:8px;margin:10px 0}
.project-sources:empty{display:none}
.project-sources>*{flex:1 1 285px;min-width:0}
.project-sources:deep(.guidance-evidence){margin:0}
.project-sources:deep(.guidance-evidence:has(.body)),.source-missions[open]{flex-basis:100%}
.source-missions{border:1px solid var(--el-border-color-lighter);border-radius:10px;background:var(--el-bg-color)}
.source-missions summary{font-size:14px;cursor:pointer;line-height:22px;padding:12px 14px;font-weight:600;color:var(--el-text-color-primary)}
.source-missions summary span{font-size:12px;color:var(--el-text-color-secondary);font-weight:400}
.source-missions summary b{color:var(--view-color,#385ac5);margin-left:5px}
.source-list{padding:0 14px 10px;max-height:330px;overflow:auto}
.source-list p,.source-list small{display:block;font-size:12px;color:var(--el-text-color-secondary)}
.source-list a{display:block;font-size:13px;line-height:1.7;overflow-wrap:anywhere;color:var(--view-color,#385ac5);padding:9px 0;text-decoration:none;border-top:1px solid var(--el-border-color-lighter)}
.source-list a:hover strong{text-decoration:underline}

</style>
