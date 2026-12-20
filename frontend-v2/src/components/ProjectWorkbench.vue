<template>
  <main class="workbench" aria-labelledby="workbench-title">
    <header class="hero">
      <div><p class="eyebrow">项目中枢 / 工作台</p><h1 id="workbench-title">项目工作台</h1>
        <p class="subtitle">跟进当前任务，回看验收记录，查看项目排期。</p></div>
      <button class="overview" type="button" @click="$emit('overview')">项目概览 ↗</button>
    </header>
    <div v-if="loadError" class="notice" role="alert">项目数据暂不可用。<button class="link" type="button" @click="$emit('retry')">重新加载</button></div>
    <template v-else>
      <div class="controls">
        <label>项目
          <select data-testid="project-choice" :value="project?.id" @change="switchProject">
            <option v-if="!projects.length" value="">没有可用项目</option>
            <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option>
          </select>
        </label>
        <label>查找任务<input data-testid="task-search" type="search" v-model.trim="query" placeholder="任务、负责人或目标" /></label>
      </div>
      <nav class="views" aria-label="项目工作台视图">
        <button v-for="item in views" :key="item.key" type="button" :data-testid="'view-'+item.key" :aria-pressed="view===item.key" @click="changeView(item.key)">{{ item.label }}</button>
      </nav>
      <section v-if="view === 'followup'" aria-label="项目跟进">
        <div class="metrics">
          <button v-for="m in metrics" :key="m.key" type="button" :class="'metric-'+m.key" :data-testid="'metric-'+m.key" :aria-pressed="filter===m.key" @click="filter=filter===m.key?'all':m.key">
            <span>{{ m.label }}</span><strong>{{ m.count }}</strong><small>{{ m.caption }}</small>
          </button>
        </div>
        <div class="panel">
          <div class="panel-head"><h2>{{ filters.find(f=>f.key===filter)?.label || '任务跟进' }}</h2><span aria-live="polite">{{ rows.length }} 项</span>
            <button v-if="filter!=='all' || query" class="link" type="button" @click="clearFilters">清除筛选</button></div>
          <p v-if="!rows.length" class="notice">没有匹配的任务。未登记日期的任务不计入日期类指标。</p>
          <template v-else>
            <div class="desktop-columns" aria-hidden="true"><span>任务 / 目标</span><span>负责人</span><span>状态 / 阻塞</span><span>下一步</span><span>下次跟进</span></div>
            <ul class="task-list">
              <li v-for="task in rows" :key="task.id" class="task">
                <div class="task-main"><button class="task-title" type="button" @click="openTask(task)">{{ task.title }}</button><p>目标：{{ text(task,'goal') }}</p></div>
                <div><span class="mobile-label">负责人</span>{{ owner(task) }}</div>
                <div><span class="status" :data-status="task.status">{{ displayStatus(task) }}</span><p>阻塞：{{ text(task,'blocker') }}</p></div>
                <div><span class="mobile-label">下一步</span>{{ text(task,'next') }}</div>
                <div><span class="mobile-label">下次跟进</span>{{ dateOnly(task.context?.next_follow_up_on) || '未登记' }}</div>
              </li>
            </ul>
          </template>
        </div>
      </section>
      <section v-else-if="view==='weekly'" class="panel" aria-labelledby="weekly-title">
        <div class="panel-head"><h2 id="weekly-title">周报与复盘</h2><label>周期起始 <input type="date" v-model="weekStart" /></label><span v-if="weekEnd">至 {{ weekEnd }}</span></div>
        <p class="muted">已验收按实际验收日与回执统计。待验收和阻塞为当前状态，不冒充历史快照。</p>
        <div class="report-grid">
          <section data-testid="weekly-accepted">
            <h3>周期内已验收 · {{ accepted.length }}</h3>
            <p v-if="!accepted.length">没有同时具备验收日期和回执的记录。</p>
            <ul><li v-for="task in accepted" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button></li></ul>
          </section>
          <section><h3>当前待验收 · {{ reviewing.length }}</h3><p v-if="!reviewing.length">无待验收任务。</p>
            <ul><li v-for="task in reviewing" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button></li></ul></section>
          <section><h3>当前阻塞 · {{ blocked.length }}</h3><p v-if="!blocked.length">无已标记阻塞任务。</p>
            <ul><li v-for="task in blocked" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button><small> · {{ text(task,'blocker') }}</small></li></ul></section>
          <section><h3>下周期已排跟进 · {{ nextWeek.length }}</h3><p v-if="!nextWeek.length">没有登记跟进日期的任务。</p>
            <ul><li v-for="task in nextWeek" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button><small> · {{ text(task,'next') }}</small></li></ul></section>
        </div>
      </section>
      <section v-else class="panel" aria-labelledby="gantt-title">
        <div class="panel-head"><h2 id="gantt-title">进度甘特图</h2><span v-if="bounds">{{ bounds.first }} 至 {{ bounds.last }}</span></div>
        <p class="muted">仅使用明确的计划起止日期；时间条不是完成百分比。</p>
        <div data-testid="gantt-scheduled">
          <p v-if="!scheduled.length" class="notice">暂没有可绘制的排期。</p>
          <ul v-else class="timeline">
            <li v-for="item in scheduled" :key="item.task.id"><button class="link" type="button" @click="openTask(item.task)">{{ item.task.title }}</button>
              <span>{{ item.start }} 至 {{ item.end }}</span>
              <div class="track" aria-hidden="true"><i :style="barStyle(item.start,item.end)" /><b v-if="todayMarker !== null" :style="{left: todayMarker + '%'}" title="今天" /></div>
            </li>
          </ul>
        </div>
        <section v-if="milestones.length"><h3>关键里程碑</h3><ul><li v-for="task in milestones" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button> · {{ dateOnly(task.context?.milestone_on) }}</li></ul></section>
        <section data-testid="gantt-unscheduled"><h3>未排期 · {{ unscheduled.length }}</h3><ul><li v-for="task in unscheduled" :key="task.id"><button class="link" type="button" @click="openTask(task)">{{ task.title }}</button></li></ul></section>
      </section>
    </template>
    <el-drawer v-model="detailOpen" title="任务详情" :size="drawerSize" @closed="selected=undefined">
      <template v-if="detail">
        <div class="detail-heading"><p class="eyebrow">{{ project?.name }}</p><h2>{{ detail.title }}</h2><span class="status" :data-status="detail.status">{{ displayStatus(detail) }}</span></div>
        <section class="detail-section"><h3>需求与目标</h3><dl><dt>需求</dt><dd>{{ contextText(detail,'requirement') || detail.description || '未登记' }}</dd><dt>目标</dt><dd>{{ text(detail,'goal') }}</dd></dl></section>
        <section class="detail-section"><h3>当前跟进</h3><dl><dt>负责人</dt><dd>{{ owner(detail) }}</dd><dt>阻塞</dt><dd>{{ text(detail,'blocker') }}</dd><dt>下一步</dt><dd>{{ text(detail,'next') }}</dd><dt>下次跟进</dt><dd>{{ dateOnly(detail.context?.next_follow_up_on) || '未登记' }}</dd><dt>验收到期</dt><dd>{{ dateOnly(detail.context?.acceptance_due_on) || '未登记' }}</dd></dl></section>
        <section class="detail-section"><h3>验收标准与证据</h3><ul v-if="detail.acceptance_criteria?.length"><li v-for="(c,i) in detail.acceptance_criteria" :key="i">{{ c }}</li></ul><p v-else>验收标准未登记。</p>
          <p>验收证据：{{ text(detail,'acceptance_evidence') }}</p>
          <ul v-if="pointEvidence.length"><li v-for="p in pointEvidence" :key="p.id">{{ p.title }}：{{ p.completion_evidence }}</li></ul>
          <p>验收日期：{{ dateOnly(detail.context?.accepted_on) || '未登记' }}</p>
        </section>
        <section class="detail-section"><h3>历史记录</h3><p>{{ text(detail,'history_summary') }}</p></section>
      </template>
    </el-drawer>
  </main>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { Project, ProjectTask } from '@/api/projects'
import { beijingDate, contextText, dateOnly, isVerified, matchesFollowup, statusLabel, type FollowupFilter } from '@/utils/projectFollowup'
const props=defineProps<{ projects: Project[]; today?: string; loadError?:boolean }>()
defineEmits<{overview:[];retry:[]}>()
const views=[{key:'followup',label:'项目跟进'},{key:'weekly',label:'周报与复盘'},{key:'gantt',label:'进度甘特图'}] as const
type View=typeof views[number]['key']
const filters=[
  {key:'follow',label:'待跟进',caption:'已到跟进日'},
  {key:'overdue',label:'进行中逾期',caption:'超过验收到期日'},
  {key:'review',label:'待验收',caption:'等待验收结论'},
  {key:'paused',label:'暂停',caption:'单列，不计入逾期'}
] as const
const view=ref<View>('followup'), filter=ref<FollowupFilter>('all'), query=ref('')
const chosen=ref(''), selected=ref<string>(),detailOpen=ref(false)
const project=computed(()=>props.projects.find(p=>p.id===chosen.value)||props.projects.find(p=>p.id==='proj-b098ac3dbf')||props.projects[0])
const tasks=computed(()=>project.value?.tasks??[])
const today=ref(props.today||beijingDate())
const width=ref(typeof window==='undefined'?1024:window.innerWidth)
const resize=()=>{width.value=window.innerWidth}
let timer: ReturnType<typeof setInterval>|undefined
onMounted(()=>{window.addEventListener('resize',resize);if(!props.today) timer=setInterval(()=>{today.value=beijingDate()},30000)})
onUnmounted(()=>{window.removeEventListener('resize',resize);if(timer) clearInterval(timer)})
const drawerSize=computed(()=>width.value<=720?'100%':'560px')
const owner=(t:ProjectTask)=>t.assignee_agent||t.assignee_agent_id||'未分配'
const text=(t:ProjectTask,k:string)=>contextText(t,k)||'未登记'
const displayStatus=(t:ProjectTask)=>t.status==='accepted'&&!isVerified(t)?'标记已验收 · 缺证据':statusLabel(t.status)
const detail=computed(()=>tasks.value.find(t=>t.id===selected.value))
const pointEvidence=computed(()=>(detail.value?.development_points??[]).filter(p=>p.completion_evidence?.trim()))
const searched=computed(()=>{
  const q=query.value.toLocaleLowerCase()
  return !q?tasks.value:tasks.value.filter(t=>[t.title,owner(t),contextText(t,'goal')].some(v=>v.toLocaleLowerCase().includes(q)))
})
const metrics=computed(()=>filters.map(f=>({...f,count:searched.value.filter(t=>matchesFollowup(t,f.key,today.value)).length})))
function rank(t:ProjectTask) {
  if (matchesFollowup(t,'overdue',today.value)) return 0
  if (t.status==='blocked') return 1
  if (matchesFollowup(t,'follow',today.value)) return 2
  if (matchesFollowup(t,'review',today.value)) return 3
  if (['done','completed','accepted','archived','cancelled'].includes(t.status)) return 6
  return t.status==='paused'?5:4
}
const rows=computed(()=>searched.value.filter(t=>matchesFollowup(t,filter.value,today.value)).sort((a,b)=>rank(a)-rank(b)))
const ms=86400000, day=(d:string)=>Date.parse(d+'T00:00:00Z')/ms
const shift=(d:string,delta:number)=>dateOnly(d)?new Date((day(d)+delta)*ms).toISOString().slice(0,10):''
const weekday=(d:string)=>(new Date(d+'T00:00:00Z').getUTCDay()+6)%7
const weekStart=ref(shift(today.value,-weekday(today.value)))
const weekEnd=computed(()=>shift(weekStart.value,6))
const dateField=(t:ProjectTask,key:string)=>dateOnly(t.context?.[key])
const accepted=computed(()=>searched.value.filter(t=>{const d=dateField(t,'accepted_on');return isVerified(t)&&d&&d>=weekStart.value&&d<=weekEnd.value}))
const reviewing=computed(()=>searched.value.filter(t=>matchesFollowup(t,'review',today.value)))
const blocked=computed(()=>searched.value.filter(t=>t.status==='blocked'))
const nextWeek=computed(()=>searched.value.filter(t=>{const d=dateField(t,'next_follow_up_on');return Boolean(weekEnd.value)&&d>weekEnd.value&&d<=shift(weekEnd.value,7)&&matchesFollowup(t,'follow',d)}))
const plan=(task:ProjectTask)=>({task,start:dateField(task,'planned_start_on'),end:dateField(task,'planned_end_on')})
const valid=(p:ReturnType<typeof plan>)=>Boolean(p.start&&p.end&&p.end>=p.start)
const scheduled=computed(()=>searched.value.map(plan).filter(valid).sort((a,b)=>a.start.localeCompare(b.start)))
const unscheduled=computed(()=>searched.value.map(plan).filter(p=>!valid(p)).map(p=>p.task))
const milestones=computed(()=>searched.value.filter(t=>dateField(t,'milestone_on')))
const bounds=computed(()=>{
  if(!scheduled.value.length)return null
  const first=scheduled.value[0]!.start
  const last=scheduled.value.map(x=>x.end).sort().at(-1)!
  return {first,last,range:day(last)-day(first)+1}
})
function barStyle(start:string,end:string){
 const b=bounds.value
 return b?{left:(day(start)-day(b.first))/b.range*100+'%',width:(day(end)-day(start)+1)/b.range*100+'%'}:{}
}
const todayMarker=computed(()=>{const b=bounds.value;return !b||today.value<b.first||today.value>b.last?null:(day(today.value)-day(b.first))/b.range*100})
function openTask(t:ProjectTask){selected.value=t.id;detailOpen.value=true}
function clearFilters(){filter.value='all';query.value=''}
function switchProject(e:Event){chosen.value=(e.target as HTMLSelectElement).value;detailOpen.value=false;selected.value=undefined;clearFilters()}
function changeView(v:View){view.value=v;detailOpen.value=false;selected.value=undefined;filter.value='all'}
</script>
<style scoped>
.workbench{--panel:var(--el-bg-color);--edge:var(--el-border-color-light);--ink:var(--el-text-color-primary);--muted:var(--el-text-color-secondary);color:var(--ink);max-width:1500px;margin:auto}
.hero{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:clamp(15px,2.2vw,30px);border:1px solid var(--edge);border-radius:16px;background:linear-gradient(115deg,var(--el-color-primary-light-9),var(--panel) 65%);margin-bottom:14px}
.hero h1{margin:4px 0 8px;font-size:clamp(24px,3vw,34px);letter-spacing:-.03em}.eyebrow{font-size:12px;font-weight:700;margin:0;color:var(--el-color-primary)}.subtitle,.muted{margin:4px 0;color:var(--muted);font-size:14px}
button{font:inherit;cursor:pointer}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--el-color-primary);outline-offset:2px}
.overview,.views button,.controls select,.controls input,.panel-head input{border:1px solid var(--edge);background:var(--panel);color:var(--ink);border-radius:8px;padding:8px 12px}
.overview{white-space:nowrap}.controls{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}.controls label{display:grid;gap:4px;min-width:0;font-size:13px;color:var(--muted)}
.controls input,.controls select{width:100%;min-width:0;box-sizing:border-box;font:inherit}
.views{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}.views button[aria-pressed=true]{color:var(--el-color-primary);background:var(--el-color-primary-light-9);border-color:var(--el-color-primary);font-weight:700}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px}.metrics button{display:grid;gap:3px;text-align:left;border:1px solid var(--edge);border-radius:12px;padding:13px;color:var(--ink)}.metrics button[aria-pressed=true]{border-color:var(--el-color-primary);box-shadow:inset 0 0 0 1px var(--el-color-primary)}.metrics strong{font-size:29px;line-height:1.1}.metrics small{color:var(--muted)}
.metric-follow{background:var(--el-color-primary-light-9)}.metric-overdue{background:var(--el-color-danger-light-9)}.metric-review{background:var(--el-color-warning-light-9)}.metric-paused{background:var(--el-fill-color-light)}
.panel{border:1px solid var(--edge);background:var(--panel);padding:clamp(12px,1.7vw,22px);border-radius:14px}.panel-head{display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin:0 0 10px}.panel-head h2{margin:0 auto 0 0;font-size:18px}.panel-head span{color:var(--muted);font-size:13px}
.task-list,.timeline{list-style:none;margin:0;padding:0}.task,.desktop-columns{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,.8fr) minmax(0,1fr) minmax(0,1.4fr) minmax(0,.8fr);gap:11px;padding:11px 8px;font-size:14px}.desktop-columns{font-size:12px;color:var(--muted);background:var(--el-fill-color-light);border-radius:7px}.task{border-bottom:1px solid var(--edge)}.task:last-child{border:0}.task div,.detail-section dd{min-width:0;overflow-wrap:anywhere}.task p{margin:4px 0 0;color:var(--muted);font-size:12px}
.task-title,.link{padding:2px 0;border:0;background:transparent;color:var(--el-color-primary);text-align:left;overflow-wrap:anywhere}.task-title{font-weight:700}.mobile-label{display:none}
.status{display:inline-block;background:var(--el-fill-color-light);font-size:12px;padding:3px 7px;border-radius:7px}.status[data-status=blocked]{background:var(--el-color-danger-light-9)}.notice{padding:11px 0;color:var(--muted)}
.report-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px}.report-grid section{border:1px solid var(--edge);padding:12px;border-radius:10px}.report-grid h3,.detail-section h3{margin:0 0 8px;font-size:15px}.timeline li{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr) minmax(0,2fr);align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--edge);font-size:13px}.track{height:12px;background:var(--el-fill-color-light);position:relative;border-radius:4px}.track i,.track b{position:absolute;top:0;height:100%;background:var(--el-color-primary);border-radius:4px}.track b{width:2px;background:var(--el-color-danger)}
.detail-section{padding:13px 0;border-top:1px solid var(--edge);margin-top:12px}.detail-section dl{display:grid;grid-template-columns:5em minmax(0,1fr);gap:8px}.detail-section dd{margin:0;white-space:pre-wrap}
@media (max-width:720px){.controls,.metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.controls select,.controls input{padding:8px 5px}.hero{align-items:flex-start}.metrics button{padding:9px}.desktop-columns{display:none}.task{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;padding:12px 2px}.task-main{grid-column:1/-1}.mobile-label{display:block;color:var(--muted);font-size:11px}.report-grid{grid-template-columns:1fr}.timeline li{grid-template-columns:1fr 1fr}.track{grid-column:1/-1}}
</style>
