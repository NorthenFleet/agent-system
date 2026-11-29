<template>
  <div class="workspace-switcher">
    <el-select
      :model-value="store.activeId ?? undefined"
      class="switcher-select"
      size="small"
      placeholder="选择工作区"
      :loading="store.loading"
      @change="onSelect"
    >
      <el-option
        v-for="workspace in store.workspaces"
        :key="workspace.id"
        :label="workspace.name"
        :value="workspace.id"
      />
    </el-select>
    <el-button size="small" @click="openDialog">+ 添加目录</el-button>
    <el-button
      v-if="store.activeWorkspace"
      size="small"
      text
      type="danger"
      @click="removeActive"
    >
      移除
    </el-button>

    <el-dialog v-model="dialogVisible" title="添加工作区" width="480px">
      <el-form label-width="72px">
        <el-form-item label="名称">
          <el-input v-model="form.name" placeholder="例如 agent-system" maxlength="120" />
        </el-form-item>
        <el-form-item label="目录">
          <el-input v-model="form.rootPath" placeholder="/Users/you/Workspace/project" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="submit">添加</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useWorkspaceStore } from '@/stores/workspace'

const store = useWorkspaceStore()
const router = useRouter()

const dialogVisible = ref(false)
const saving = ref(false)
const form = reactive({ name: '', rootPath: '' })

function goToWorkspace(workspaceId: number | null) {
  router.push(
    workspaceId
      ? { name: 'Workspace', params: { workspaceId: String(workspaceId) } }
      : { name: 'Workspace', params: {} }
  )
}

function onSelect(value: number) {
  store.selectWorkspace(value)
  goToWorkspace(value)
}

function openDialog() {
  dialogVisible.value = true
}

async function submit() {
  if (!form.name.trim()) {
    ElMessage.warning('请填写工作区名称')
    return
  }
  if (!form.rootPath.trim()) {
    ElMessage.warning('请填写目录绝对路径')
    return
  }
  saving.value = true
  try {
    const created = await store.addWorkspace(form.name.trim(), form.rootPath.trim())
    dialogVisible.value = false
    form.name = ''
    form.rootPath = ''
    goToWorkspace(created.id)
  } catch {
    // 错误提示由 API 客户端统一处理
  } finally {
    saving.value = false
  }
}

async function removeActive() {
  const workspace = store.activeWorkspace
  if (!workspace) return
  try {
    await ElMessageBox.confirm(`确定移除工作区「${workspace.name}」吗？目录本身不会被删除。`, '移除工作区', {
      type: 'warning',
      confirmButtonText: '移除',
      cancelButtonText: '取消'
    })
  } catch {
    return
  }
  await store.removeWorkspace(workspace.id)
  goToWorkspace(store.activeId)
}
</script>

<style scoped>
.workspace-switcher {
  display: flex;
  align-items: center;
  gap: 8px;
}

.switcher-select {
  width: 200px;
}
</style>
