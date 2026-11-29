<template>
  <div class="file-tree">
    <div v-if="error" class="tree-error">{{ error }}</div>
    <ul v-else class="tree-list" data-test="file-tree">
      <li
        v-for="row in flatRows"
        :key="row.entry.path"
        class="tree-row"
        :style="{ paddingLeft: `${row.depth * 14 + 6}px` }"
      >
        <button
          type="button"
          class="tree-item"
          :class="{ 'is-dir': row.entry.is_dir, 'is-selected': selectedPath === row.entry.path }"
          :data-path="row.entry.path"
          @click="onRowClick(row)"
        >
          <span class="tree-icon">
            {{ row.entry.is_dir ? (expandedPaths.has(row.entry.path) ? '▾' : '▸') : '·' }}
          </span>
          <span class="tree-name">{{ row.entry.name }}</span>
          <span v-if="loadingPaths.has(row.entry.path)" class="tree-loading">…</span>
        </button>
      </li>
    </ul>
    <div v-if="!flatRows.length && !loading && !error" class="tree-empty">目录为空</div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { listTree, type FileTreeEntry } from '@/api/workspace'

interface TreeRow {
  entry: FileTreeEntry
  depth: number
}

const props = defineProps<{
  workspaceId: number
  selectedPath?: string
}>()

const emit = defineEmits<{
  (event: 'select', entry: FileTreeEntry): void
}>()

const childrenMap = ref<Record<string, FileTreeEntry[]>>({})
const expandedPaths = ref<Set<string>>(new Set())
const loadingPaths = ref<Set<string>>(new Set())
const loading = ref(false)
const error = ref('')

function visibleEntries(path: string): FileTreeEntry[] {
  return (childrenMap.value[path] ?? []).filter(entry => entry.name !== '.wbsnap')
}

const flatRows = computed<TreeRow[]>(() => {
  const rows: TreeRow[] = []
  const walk = (path: string, depth: number) => {
    for (const entry of visibleEntries(path)) {
      rows.push({ entry, depth })
      if (entry.is_dir && expandedPaths.value.has(entry.path)) {
        walk(entry.path, depth + 1)
      }
    }
  }
  walk('', 0)
  return rows
})

async function loadDirectory(path: string) {
  loadingPaths.value = new Set(loadingPaths.value).add(path)
  try {
    const response = await listTree(props.workspaceId, path)
    childrenMap.value = { ...childrenMap.value, [path]: response.entries }
    error.value = ''
  } catch {
    error.value = '目录加载失败'
  } finally {
    const next = new Set(loadingPaths.value)
    next.delete(path)
    loadingPaths.value = next
  }
}

async function reset() {
  childrenMap.value = {}
  expandedPaths.value = new Set()
  error.value = ''
  if (!props.workspaceId) return
  loading.value = true
  try {
    await loadDirectory('')
  } finally {
    loading.value = false
  }
}

async function onRowClick(row: TreeRow) {
  if (!row.entry.is_dir) {
    emit('select', row.entry)
    return
  }
  const path = row.entry.path
  if (!(path in childrenMap.value)) {
    await loadDirectory(path)
  }
  const next = new Set(expandedPaths.value)
  if (next.has(path)) {
    next.delete(path)
  } else {
    next.add(path)
  }
  expandedPaths.value = next
}

watch(() => props.workspaceId, reset, { immediate: true })
</script>

<style scoped>
.file-tree {
  font-size: 13px;
  color: var(--text-primary, #c9d1d9);
  overflow-y: auto;
}

.tree-list {
  list-style: none;
  margin: 0;
  padding: 4px 0;
}

.tree-row {
  margin: 0;
}

.tree-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 4px 8px 4px 0;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  border-radius: 4px;
}

.tree-item:hover {
  background: var(--view-color-soft, rgba(88, 166, 255, 0.08));
}

.tree-item.is-selected {
  background: var(--view-color-panel, rgba(88, 166, 255, 0.14));
  color: var(--view-color, #58a6ff);
}

.tree-icon {
  width: 12px;
  flex-shrink: 0;
  color: var(--text-secondary, #8b949e);
}

.tree-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-loading {
  margin-left: auto;
  color: var(--text-secondary, #8b949e);
}

.tree-empty,
.tree-error {
  padding: 12px;
  color: var(--text-secondary, #8b949e);
  font-size: 12px;
}
</style>
