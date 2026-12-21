<template>
  <section class="delivery-deck" aria-label="交付总览">
    <div class="deck-head">
      <div class="view-switch" aria-label="指挥中心视图">
        <button v-if="canProject" type="button" :aria-pressed="projectsOpen" @click="$emit('projects','all')">
          <el-icon><Grid /></el-icon>项目跟进
        </button>
        <button type="button" :aria-pressed="!projectsOpen" @click="$emit('execute', false)">
          <el-icon><Operation /></el-icon>任务执行
        </button>
      </div>
      <label v-if="canProject" class="picker">
        <span>跟进项目</span>
        <select aria-label="跟进项目" :value="project?.id" @change="$emit('project',($event.target as HTMLSelectElement).value)">
          <option v-if="!projects.length" value="">{{ failed ? '项目加载失败' : '暂无可选项目' }}</option>
          <option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
      </label>
      <div v-if="inbox?.available" class="shortcuts">
        <router-link to="/zhixing-rules">知行图谱 ↗</router-link>
        <router-link to="/zhixing-videos">视频知识库 ↗</router-link>
      </div>
    </div>
    <div class="cards">
      <button v-if="inbox?.available" type="button" class="stat pending" aria-haspopup="dialog" @click="inbox.open()">
        <span><el-icon><Bell /></el-icon>待我确认</span><b>{{ inbox.problem && !inbox.count ? '—' : inbox.count }}</b>
        <small>{{ inbox.problem ? '部分读取失败，点击查看' : '图谱变更与规则建议' }}</small>
      </button>
      <template v-if="canProject">
        <button v-for="item in items" :key="item.key" type="button" class="stat" :class="item.key"
              :disabled="!project" :data-delivery="item.key" @click="$emit('projects',item.key)">
          <span><el-icon><component :is="item.icon" /></el-icon>{{ item.label }}</span>
          <b>{{ project && !failed && !summaryError ? metrics[item.key] : '—' }}</b><small>{{ item.hint }}</small>
        </button>
      </template>
      <button type="button" class="stat running" @click="$emit('execute', true)">
        <span><el-icon><Cpu /></el-icon>执行中</span><b>{{ running ?? '—' }}</b><small>全部项目 · 智能体任务</small>
      </button>
    </div>
    <div v-if="failed || summaryError" class="delivery-status" role="alert">
      {{ failed ? '未能读取项目' : '交付汇总暂不可用' }}，可继续使用任务执行。
      <button type="button" @click="$emit('retry')">重新加载</button>
    </div>
    <div v-else-if="openActions" class="delivery-status">
      {{ project?.name }} 有 {{ openActions }} 项改进待跟踪
      <button type="button" @click="$emit('weekly')">查看周报与复盘 →</button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { inject, ref, type Ref } from 'vue'
import { Bell, Calendar, CircleCheck, Cpu, Grid, Operation, Warning } from '@element-plus/icons-vue'
import type { Project } from '@/api/projects'
import type { DeliveryFilter } from '@/composables/useDeliveryOverview'
const inbox = inject<Ref<{available:boolean;count:number;problem:boolean;open:()=>void}|undefined>>('zhixing-inbox',ref())
defineProps<{
  projectsOpen:boolean; projects:Project[]; project?:Project; canProject:boolean
  failed:boolean; summaryError:boolean; metrics:Record<'follow'|'review'|'risk',number>
  running?:number; openActions?:number
}>()
defineEmits<{
  projects:[filter:DeliveryFilter]; execute:[running:boolean]; project:[id:string]; retry:[]; weekly:[]
}>()
const items = [
  {key:'follow',label:'今日跟进',hint:'当前项目 · 含逾期跟进',icon:Calendar},
  {key:'risk',label:'风险阻塞',hint:'当前项目 · 受阻或逾期',icon:Warning},
  {key:'review',label:'待验收',hint:'当前项目 · 需要复核',icon:CircleCheck}
] as const
</script>

<style scoped>
.delivery-deck{margin:0 0 10px;color:var(--el-text-color-primary);min-width:0}
.deck-head,.picker,.shortcuts,.view-switch,.view-switch button,.stat span{display:flex;align-items:center;gap:8px}
.deck-head{gap:12px 18px;flex-wrap:wrap;margin-bottom:13px}
.view-switch{border:1px solid var(--el-border-color-light);padding:3px;border-radius:10px;background:var(--el-fill-color-light);gap:2px}
button,select{font:inherit;color:inherit;cursor:pointer;background:none;border:none}
.view-switch button{font-size:14px;font-weight:600;border-radius:7px;padding:8px 16px;color:var(--el-text-color-regular)}
.view-switch button[aria-pressed=true]{background:var(--el-bg-color);color:var(--view-color,#4058cf);box-shadow:0 1px 4px #212b451a}
.picker{color:var(--el-text-color-secondary);font-size:13px;min-width:0}
.picker select{max-width:min(39vw,370px);text-overflow:ellipsis;border-radius:7px;color:var(--el-text-color-primary);background:var(--el-bg-color);border:1px solid var(--el-border-color);padding:7px}
.shortcuts{margin-left:auto;gap:16px}
.shortcuts a,.delivery-status button{color:var(--view-color,#4058cf);font-size:13px;text-decoration:none;font-weight:600}
.shortcuts a:hover,.delivery-status button:hover{text-decoration:underline}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(146px,100%),1fr));gap:10px}
.stat{--accent:#405ac9;position:relative;display:grid;align-items:center;gap:3px;grid-template-columns:1fr auto;padding:14px 15px;text-align:left;border:1px solid var(--el-border-color-light);background:var(--el-bg-color);border-radius:12px;transition:border-color .15s,box-shadow .15s;min-width:0}
.stat:not(:disabled):hover,.stat:focus-visible{border-color:var(--accent);box-shadow:0 3px 10px #2332500c}
.stat:disabled{cursor:default}
.stat span{font-size:14px;font-weight:600;gap:6px}
.stat .el-icon{color:var(--accent);font-size:17px}
.stat b{color:var(--accent);font-size:25px;line-height:1.2;font-weight:650;font-variant-numeric:tabular-nums}
.stat small{grid-column:1/-1;color:var(--el-text-color-secondary);font-size:12px}
.pending{--accent:#7854bf}.risk{--accent:#c25239}.review{--accent:#ae6a0f}.running{--accent:#078271}
.delivery-status{font-size:13px;margin-top:10px;color:var(--el-text-color-regular)}
@media(max-width:850px){.cards{grid-template-columns:repeat(3,minmax(0,1fr))}.stat{padding:10px}.shortcuts{margin-left:0}.picker select{max-width:65vw}}
@media(max-width:580px){.cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:7px}.stat:last-child:nth-child(odd){grid-column:1/-1}.stat small{font-size:11px}.stat span{font-size:13px}.stat b{font-size:21px}.deck-head{gap:9px}.picker{order:3;width:100%}.picker select{flex:1;max-width:100%;min-width:0}.view-switch button{font-size:13px;padding:7px 11px}.shortcuts{gap:12px}}
</style>
