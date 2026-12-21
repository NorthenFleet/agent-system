<template>
  <span ref="host" class="video-cover" aria-hidden="true">
    <img v-if="url" :src="url" alt="" />
    <svg v-else width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">
      <rect x="2" y="4" width="20" height="16" rx="3"/><path d="m10 9 5 3-5 3z" fill="currentColor"/>
    </svg>
  </span>
</template>
<script setup lang="ts">
import {onBeforeUnmount,onMounted,ref} from 'vue'
import apiClient from '@/api/client'

const props = defineProps<{sha256:string}>()
const host = ref<HTMLElement>()
const url = ref('')
const controller = new AbortController()
let observer: IntersectionObserver | undefined
async function load() {
  observer?.disconnect()
  const session = localStorage.getItem('jwt_token')
  if (!session) return
  try {
    const {data} = await apiClient.get<Blob>('/api/v3/command-center/zhixing/videos/'+props.sha256+'/cover',{
      responseType:'blob',suppressErrorToast:true,signal:controller.signal,timeout:95000
    })
    if (!controller.signal.aborted && session===localStorage.getItem('jwt_token') &&
        data instanceof Blob && data.type==='image/jpeg' && data.size) url.value=URL.createObjectURL(data)
  } catch { /* An unreadable frame does not block the report. */ }
}
onMounted(() => {
  if (typeof IntersectionObserver==='undefined' || !host.value) { void load(); return }
  observer=new IntersectionObserver(entries => {
    if (entries.some(e=>e.isIntersecting)) void load()
  },{rootMargin:'120px'})
  observer.observe(host.value)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  controller.abort()
  if (url.value) URL.revokeObjectURL(url.value)
})
</script>
<style scoped>
.video-cover {display:grid;place-items:center;width:100%;height:100%;color:#aca8c2;background:#262437;overflow:hidden}
img {display:block;object-fit:cover;width:100%;height:100%;min-height:0;min-width:0}
</style>
