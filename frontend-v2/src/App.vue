<template>
  <el-config-provider :locale="zhCn">
    <router-view />
    <ZhixingInbox ref="inbox" />
  </el-config-provider>
</template>

<script setup lang="ts">
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { provide, ref } from 'vue'
import ZhixingInbox from '@/components/ZhixingInbox.vue'

const inbox = ref<InstanceType<typeof ZhixingInbox>>()
provide('zhixing-inbox', inbox)
</script>

<style>
html, body, #app {
  margin: 0;
  padding: 0;
  height: 100%;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;
}
</style>
