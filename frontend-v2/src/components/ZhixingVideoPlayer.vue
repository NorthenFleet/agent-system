<template>
  <section class="player">
    <p v-if="!mediaSize" class="unavailable">归档中只有分析，尚未取得原视频文件。</p>
    <template v-else>
      <ZhixingStreamPlayer :sha256="sha256" :title="title" :duration-ms="durationMs"
                           :markers="markers" :initial-marker="initial" @select-rule="emit('select-rule',$event)"/>
      <div class="info">
        <span>原文件 {{ Number((durationMs/1000).toFixed(2)) }} 秒 · {{ size }}</span>
        <button type="button" :disabled="busy" @click="download">下载原文件</button>
      </div>
      <p v-if="busy" role="status">正在读取原文件{{ progress }} <button type="button" @click="stop">取消</button></p>
      <p v-if="error" role="alert">{{ error }}</p>
    </template>
  </section>
</template>
<script setup lang="ts">
import {computed,onBeforeUnmount,ref,watch} from 'vue'
import apiClient from '@/api/client'
import ZhixingStreamPlayer from './ZhixingStreamPlayer.vue'
import type {VideoMarker} from '@/utils/zhixingVideoTime'

const props=defineProps<{sha256:string;mediaSize:number;durationMs:number;title:string;markers?:VideoMarker[];initialRule?:string}>()
const emit=defineEmits<{(e:'select-rule',id:string):void}>()
const initial=computed(()=>props.markers?.find(m=>m.id===props.initialRule))
const size = computed(()=>props.mediaSize>=1048576 ? (props.mediaSize/1048576).toFixed(1)+' MB' : Math.ceil(props.mediaSize/1024)+' KB')
const busy=ref(false),progress=ref(''),error=ref('')
let request:AbortController|undefined
function stop(){
  request?.abort()
  request=undefined
  busy.value=false
  progress.value=error.value=''
}
// Only an explicit file download retrieves a complete Blob. Playback uses native Range requests.
async function download(){
  stop()
  const session=localStorage.getItem('jwt_token')
  if (!session) {error.value='请登录后下载。';return}
  const current=request=new AbortController()
  const valid=()=>current===request && session===localStorage.getItem('jwt_token')
  busy.value=true
  try {
    const result=await apiClient.get<Blob>('/api/v3/command-center/zhixing/videos/'+props.sha256+'/original',{
      responseType:'blob',timeout:1800000,signal:current.signal,suppressErrorToast:true,
      onDownloadProgress:e=>{if(valid() && e.total) progress.value=' '+Math.floor(100*e.loaded/e.total)+'%'}
    })
    if(!valid()) return
    const file=result.data
    const extension=/filename="?original(\.[a-z0-9]{2,6})\b/i.exec(String(result.headers?.['content-disposition']))?.[1]
    if (file.size!==props.mediaSize || file.type!=='application/octet-stream' || !extension) throw Error()
    const link=document.createElement('a')
    link.href=URL.createObjectURL(file)
    link.download=props.title.replace(/[\\/:*?"<>|]/g,'_').slice(0,100)+extension
    link.click()
    window.setTimeout(()=>URL.revokeObjectURL(link.href),15000)
  } catch {
    if(valid()) error.value='未能读取原文件，请稍后重试。'
  } finally {
    if(current===request) busy.value=false
  }
}
watch(()=>props.sha256,stop,{flush:'sync'})
onBeforeUnmount(stop)
</script>
<style scoped>
.info,p{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;color:#68687c;font-size:13px;margin:12px 0;line-height:1.65}
.info button,p button{border:0;background:#f3f0ff;color:#513caa;padding:7px 11px;border-radius:7px;font-size:13px;cursor:pointer}
button:disabled{opacity:.7;cursor:wait}
p[role=alert]{color:#ab372b}
.unavailable{padding:24px;background:#f8f8fc;border-radius:10px}
</style>
