<script setup lang="ts">
/** 统一状态面板：加载骨架 / 空状态 / 错误 / 引导提示，避免各页各写一套。 */
import { computed } from 'vue'
import { CircleCloseFilled, InfoFilled, Loading, Search } from '@element-plus/icons-vue'

const props = withDefaults(
  defineProps<{
    variant?: 'loading' | 'empty' | 'error' | 'info'
    title: string
    description?: string
    compact?: boolean
    loadingRows?: number
  }>(),
  { variant: 'empty', description: '', compact: false, loadingRows: 3 },
)

const icon = computed(() => {
  if (props.variant === 'error') return CircleCloseFilled
  if (props.variant === 'info') return InfoFilled
  if (props.variant === 'loading') return Loading
  return Search
})
</script>

<template>
  <div
    class="state-panel"
    :class="[`is-${variant}`, { 'is-compact': compact }]"
    :role="variant === 'error' ? 'alert' : 'status'"
    data-testid="state-panel"
    :data-variant="variant"
  >
    <template v-if="variant === 'loading'">
      <div class="skeleton-list" aria-hidden="true">
        <div v-for="row in loadingRows" :key="row" class="skeleton-row">
          <span class="skeleton-bar is-title"></span>
          <span class="skeleton-bar"></span>
          <span class="skeleton-bar is-short"></span>
        </div>
      </div>
      <span class="sr-only">{{ title }}</span>
    </template>
    <template v-else>
      <span class="state-icon" aria-hidden="true">
        <el-icon :size="22"><component :is="icon" /></el-icon>
      </span>
      <div class="state-copy">
        <p class="state-title">{{ title }}</p>
        <p v-if="description" class="state-desc">{{ description }}</p>
      </div>
      <div v-if="$slots.default" class="state-actions">
        <slot />
      </div>
    </template>
  </div>
</template>

<style scoped>
.state-panel {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--space-3);
  padding: var(--space-10) var(--space-6);
  text-align: center;
  border: 1px dashed var(--c-border-strong);
  border-radius: var(--radius-lg);
  background: var(--c-surface-soft);
}

.state-panel.is-compact {
  padding: var(--space-6) var(--space-4);
}

.state-panel.is-error {
  border-color: var(--c-danger-border);
  background: var(--c-danger-soft);
}

.state-panel.is-info {
  border-color: var(--c-info-border);
  background: var(--c-info-soft);
}

.state-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border-radius: 50%;
  background: var(--c-surface);
  border: 1px solid var(--c-border);
  color: var(--c-text-muted);
}

.state-panel.is-error .state-icon {
  color: var(--c-danger);
  border-color: var(--c-danger-border);
}

.state-panel.is-info .state-icon {
  color: var(--c-info);
  border-color: var(--c-info-border);
}

.state-copy {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  max-width: 64ch;
}

.state-title {
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--c-text);
}

.state-desc {
  font-size: var(--text-sm);
  color: var(--c-text-secondary);
  white-space: pre-line;
}

.state-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--space-2);
  margin-top: var(--space-1);
}

.skeleton-list {
  width: 100%;
  max-width: 640px;
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.skeleton-row {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.skeleton-bar {
  height: 10px;
  width: 82%;
  border-radius: var(--radius-pill);
  background: linear-gradient(90deg, #e8eef8 25%, #f6f8fc 37%, #e8eef8 63%);
  background-size: 400% 100%;
  animation: shimmer 1.4s ease infinite;
}

.skeleton-bar.is-title {
  width: 38%;
  height: 14px;
}

.skeleton-bar.is-short {
  width: 55%;
}

@keyframes shimmer {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: 0 0;
  }
}
</style>
