<script setup lang="ts">
/** 运行模式徽标：显式区分 Mock 与真实 LLM，读取 /api/health；失败时可点击重试。 */
import { computed } from 'vue'
import { Refresh } from '@element-plus/icons-vue'
import { useHealth } from '@/composables/useHealth'

const { state, isMock, modeLabel, refreshHealth } = useHealth()

const tone = computed(() => {
  if (state.error && !state.data) return 'is-error'
  if (isMock.value) return 'is-mock'
  if (state.data) return 'is-real'
  return 'is-loading'
})
</script>

<template>
  <button
    v-if="state.error && !state.data"
    type="button"
    class="mode-badge is-error"
    data-testid="mode-badge"
    data-mode="unavailable"
    :aria-label="`${modeLabel}，点击重试健康检查`"
    @click="refreshHealth(true)"
  >
    <span class="mode-dot" aria-hidden="true"></span>
    <span class="mode-text">{{ modeLabel }}</span>
    <el-icon :size="13" aria-hidden="true"><Refresh /></el-icon>
  </button>
  <div
    v-else
    class="mode-badge"
    :class="tone"
    data-testid="mode-badge"
    :data-mode="isMock ? 'mock' : state.data?.mode || 'unknown'"
    :title="isMock ? '规则引擎模拟输出，未调用真实大模型；分数、门槛与预算仍由代码计算' : '已连接真实 LLM Provider'"
  >
    <span class="mode-dot" aria-hidden="true"></span>
    <span class="mode-text">{{ modeLabel }}</span>
  </div>
</template>

<style scoped>
.mode-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--radius-pill);
  border: 1px solid var(--c-border-dark);
  background: rgba(15, 23, 42, 0.45);
  color: var(--c-on-dark);
  font-size: var(--text-xs);
  font-weight: 700;
  letter-spacing: 0.02em;
  white-space: nowrap;
  transition: border-color var(--transition-fast), background var(--transition-fast);
}

.mode-badge.is-mock {
  border-color: rgba(251, 191, 36, 0.45);
  background: rgba(180, 83, 9, 0.22);
  color: #fde68a;
}

.mode-badge.is-real {
  border-color: rgba(52, 211, 153, 0.45);
  background: rgba(4, 120, 87, 0.22);
  color: #a7f3d0;
}

.mode-badge.is-error {
  cursor: pointer;
  border-color: rgba(248, 113, 113, 0.55);
  background: rgba(185, 28, 28, 0.28);
  color: #fecaca;
}

.mode-badge.is-error:hover {
  background: rgba(185, 28, 28, 0.42);
}

.mode-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.08);
}

.mode-badge.is-mock .mode-dot {
  animation: pulse 2.4s ease-in-out infinite;
}

@keyframes pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}
</style>
