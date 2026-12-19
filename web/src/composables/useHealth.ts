/**
 * 健康检查与运行模式（Mock / 真实 LLM）全局状态。
 * 顶栏模式徽标与演示引导共用同一份数据，避免重复请求与状态漂移。
 */
import { computed, reactive } from 'vue'
import { getHealth } from '@/api'
import type { HealthData } from '@/api/types'

interface HealthState {
  loading: boolean
  loaded: boolean
  data: HealthData | null
  error: string
}

const state = reactive<HealthState>({
  loading: false,
  loaded: false,
  data: null,
  error: '',
})

let inflight: Promise<void> | null = null

async function refreshHealth(force = false): Promise<void> {
  if (!force && state.loaded && !state.error) return
  if (inflight) return inflight
  state.loading = true
  state.error = ''
  inflight = (async () => {
    try {
      state.data = await getHealth()
      state.loaded = true
    } catch (error) {
      state.error = error instanceof Error ? error.message : '健康检查失败'
      state.data = null
    } finally {
      state.loading = false
      inflight = null
    }
  })()
  return inflight
}

/** 组件内使用：首次调用自动触发健康检查（失败可手动刷新）。 */
export function useHealth() {
  if (!state.loaded && !state.loading && !state.error) {
    void refreshHealth()
  }
  const mode = computed(() => state.data?.mode || state.data?.llm_mode || '')
  const isMock = computed(() => mode.value === 'mock')
  const modeLabel = computed(() => {
    if (state.loading && !state.data) return '检测服务中'
    if (state.error && !state.data) return '后端未连接'
    if (isMock.value) return 'Mock 模式'
    if (mode.value) return '真实 LLM'
    return '未知模式'
  })
  return { state, mode, isMock, modeLabel, refreshHealth }
}
