<template>
  <section class="impact" aria-label="规则效果">
    <div class="line">
      <h3>{{ preview ? '当前基线预览' : '规则效果对比' }}</h3>
      <span v-if="preview" class="tag">尚未生效</span>
      <span v-else class="tag">{{ archived ? '历史版本' : recommendationLabels[impact.recommendation] }}</span>
    </div>
    <p v-if="preview">仅统计当前同项目、同类型任务，尚无应用效果。发布后才会开始记录。</p>
    <p v-else>
      {{ impact.started_at ? '启用时间 ' + dateText(impact.started_at) : '暂无启用时间' }}
      {{ impact.ended_at ? ' · 停用时间 ' + dateText(impact.ended_at) : '' }}
      <span v-if="impact.excluded"> · 已排除 {{ impact.excluded }} 项</span>
    </p>
    <p v-if="impact.prior_id || impact.successor_id" class="lineage">
      <span v-if="impact.prior_id">上一版编号 {{ impact.prior_id.slice(0,12) }}</span>
      <span v-if="impact.successor_id">后续版编号 {{ impact.successor_id.slice(0,12) }}</span>
    </p>
    <p v-if="impact.change">{{ impact.change }}</p>
    <table>
      <thead>
        <tr>
          <th scope="col">指标</th>
          <th scope="col">基线 · {{ impact.before.n }} 项</th>
          <th v-if="!preview" scope="col">启用后 · {{ impact.after.n }} 项</th>
          <th v-if="!preview" scope="col">变化<small>百分点</small></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.key">
          <th scope="row">{{ row.label }}</th>
          <td v-for="group in groups" :key="group.name">
            <strong>{{ percent(group.data,row) }}</strong>
            <small>{{ group.data[row.key] }}/{{ group.data[row.base] }}</small>
          </td>
          <td v-if="!preview">{{ delta(row) }}</td>
        </tr>
      </tbody>
    </table>
    <p class="note">每组最多取最近 20 项。强制验收通过率仅统计有强制交付验收的任务。分母为 0 时显示“—”。<span v-if="!preview">前后差异仅表示相关变化，不能证明因果关系。</span></p>
    <details v-for="group in groups" :key="group.name" class="group">
      <summary>{{ group.name }}回执 · {{ group.data.sources.length }} 项</summary>
      <div class="links">
        <p v-if="!group.data.sources.length">暂无纳入统计的任务。</p>
        <router-link v-for="src in group.data.sources" :key="src.mission_id+':'+src.plan_version"
                     :to="{path:'/zhixing-receipts',query:{mission_id:src.mission_id,plan_version:String(src.plan_version)}}"
                     target="_blank" rel="noopener noreferrer">
          <span>{{ src.mission_id }} · 计划 V{{ src.plan_version }} ↗</span>
          <span>{{ sourceLabel(src.verdict) }} · {{ src.evidence_count }} 条证据 · {{ src.artifact_count }} 个产物</span>
        </router-link>
      </div>
    </details>
    <div v-if="!preview" class="advice">
      <h3>{{ archived ? '历史记录' : recommendationLabels[impact.recommendation] }}</h3>
      <p>{{ impact.reason }}</p>
      <template v-if="!archived && impact.recommendation === 'optimize'">
        <h4>优化后原文 · 待确认</h4>
        <p>{{ impact.proposed_content || '未提供优化原文，暂不能采纳。' }}</p>
        <p class="note">确认后新版本替代当前规则。历史任务保留原来的版本。</p>
      </template>
      <p v-else-if="!archived && impact.recommendation === 'retire'">淘汰后，新任务将停止引用本规则，历史版本与回执仍可查阅。</p>
    </div>
  </section>
</template>

<script lang="ts">
export interface Source {
  mission_id:string; plan_version:number; verdict:string; evidence_count:number; artifact_count:number
}
interface Metrics {
  n:number; completed:number; verified:number; blocked:number; retried:number; issue:number
  comparable:number; pass_count:number; sources:Source[]
}
export interface Impact {
  status:'preview'|'observing'|'sufficient'|'archived'; started_at:string; started_revision?:number; ended_at:string
  before:Metrics; after:Metrics; excluded:number
  recommendation:'observe'|'keep'|'optimize'|'retire'|'dismissed'|'archived'
  reason:string; proposed_content:string; token:string; prior_id:string; successor_id:string
  change:string; focus:string
}
</script>

<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{
  impact:Impact; state:string; sourceLabel:(verdict:string) => string; dateText:(date:string) => string
}>()
const recommendationLabels = {
  observe:'继续观察', keep:'建议保留', optimize:'建议优化', retire:'建议淘汰',
  dismissed:'本批建议已忽略', archived:'历史版本'
}
const preview = computed(() => props.state === 'pending' || props.state === 'rejected' || props.impact.status === 'preview')
const archived = computed(() => props.state === 'revoked' || props.impact.status === 'archived')
const groups = computed(() => {
  const result = [{name:'基线', data:props.impact.before}]
  if (!preview.value) result.push({name:'启用后',data:props.impact.after})
  return result
})
interface Row {
  key:'completed'|'blocked'|'retried'|'pass_count'|'issue'
  base:'n'|'comparable'; label:string
}
const rows = computed<Row[]>(() => [
  {key:'completed',base:'n',label:'执行完成率'},
  {key:'blocked',base:'n',label:'受阻率'},
  {key:'retried',base:'n',label:'重试率'},
  {key:'issue',base:'n',label:props.impact.focus || '规则目标命中率'},
  {key:'pass_count',base:'comparable',label:'强制验收通过率'}
])
function percent(data:Metrics, row:Row) {
  return data[row.base] > 0 ? +(100 * data[row.key] / data[row.base]).toFixed(1) + '%' : '—'
}
function delta(row:Row) {
  const {before, after} = props.impact
  if (!before[row.base] || !after[row.base]) return '—'
  const diff = +(100 * (after[row.key]/after[row.base] - before[row.key]/before[row.base])).toFixed(1)
  return (diff > 0 ? '+' : '') + diff
}
</script>

<style scoped>
.impact {margin:18px 0 20px;min-width:0}
h3,h4,p {margin:0}
h3 {font-size:16px}
h4 {margin:10px 0 2px}
.line,.links a,.lineage {display:flex;justify-content:space-between;align-items:center;gap:4px 12px;flex-wrap:wrap}
.line {margin-bottom:5px}
.tag {padding:3px 9px;background:#edf3ff;color:#244788;border-radius:8px;font-size:13px;font-weight:600}
p,small {color:var(--muted);font-size:13px}
table {margin:10px 0 8px;width:100%;border-spacing:0;font-variant-numeric:tabular-nums}
thead {background:#f4f6fa;color:var(--muted);font-size:13px}
th,td {padding:6px 10px;text-align:right;border-bottom:1px solid var(--line)}
th:first-child {text-align:left;max-width:145px}
th {font-weight:500}
small {margin-left:6px}
.note {margin:6px 0 10px}
.group {border-top:1px solid var(--line);padding:6px 0}
summary {cursor:pointer;color:var(--accent)}
.links {max-height:190px;overflow:auto}
.links a {text-decoration:none;padding:5px 0;color:#294d99;font-size:13px}
.links a:hover {text-decoration:underline}
.advice {margin-top:10px;padding:12px 16px;border-radius:10px;background:#f4f6fa}
.advice p:not(.note) {color:var(--ink);font-size:14px;white-space:pre-wrap}
@media(max-width:640px) {
  table {font-size:13px}
  th,td {padding:6px 3px}
  th:first-child {max-width:90px}
  small {display:block;margin:0;font-size:12px}
}
</style>
