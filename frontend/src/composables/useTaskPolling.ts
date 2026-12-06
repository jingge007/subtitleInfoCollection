import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

import type { TaskState } from '@/api/bridge'

const ACTIVE = new Set(['starting', 'running', 'pausing', 'paused', 'aborting'])
const IDLE_INTERVAL_MS = 2000

// 轮询后台任务并按游标增量累积日志
export function useTaskPolling(fetcher: (cursor: number) => Promise<TaskState>, intervalMs = 500) {
  const state = ref<TaskState>({
    status: 'idle',
    current: 0,
    total: 0,
    currentItem: '',
    stats: {},
    error: '',
    outputPaths: [],
    logs: [],
    nextLogCursor: 0,
    verification: null,
    startedAt: 0,
    finishedAt: 0,
  })
  const logs = ref<string[]>([])
  const cursor = ref(0)
  const loading = ref(false)
  const active = ref(false)
  let timer = 0
  let generation = 0
  let inFlight = false

  // 拉取最新状态并合并新增日志，丢弃旧代次响应
  async function refresh() {
    const currentGeneration = generation
    if (inFlight) {
      return state.value
    }
    inFlight = true
    loading.value = true
    try {
      const next = await fetcher(cursor.value)
      if (currentGeneration !== generation) {
        return state.value
      }
      if (next.logs.length > 0) {
        logs.value.push(...next.logs)
        if (logs.value.length > 2000) {
          logs.value = logs.value.slice(-2000)
        }
      }
      cursor.value = next.nextLogCursor || cursor.value
      state.value = { ...next, logs: [] }
      active.value = ACTIVE.has(next.status)
      return state.value
    } finally {
      if (currentGeneration === generation) {
        inFlight = false
        loading.value = false
      }
    }
  }

  // 新一轮任务开始时清空旧日志，并允许后续请求立即发出
  function reset() {
    generation += 1
    inFlight = false
    logs.value = []
    cursor.value = 0
    active.value = true
  }

  // 强制从服务端重新读取全部状态
  function reload() {
    generation += 1
    inFlight = false
    cursor.value = 0
    logs.value = []
    return refresh()
  }

  function stopPolling() {
    window.clearInterval(timer)
    timer = 0
  }

  function startPolling() {
    stopPolling()
    const period = active.value ? intervalMs : IDLE_INTERVAL_MS
    timer = window.setInterval(() => {
      void refresh().catch(() => undefined)
    }, period)
  }

  // 页面重新可见时立即刷新，避免隐藏期间完成的任务延迟展示
  function onVisibilityChange() {
    if (document.visibilityState === 'visible') {
      void refresh().catch(() => undefined)
    }
  }

  watch(active, () => startPolling())

  onMounted(() => {
    void refresh().catch(() => undefined)
    startPolling()
    document.addEventListener('visibilitychange', onVisibilityChange)
  })

  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', onVisibilityChange)
    stopPolling()
  })

  return {
    state,
    logs,
    cursor,
    loading,
    active,
    refresh,
    reload,
    reset,
    startPolling,
    stopPolling,
  }
}
