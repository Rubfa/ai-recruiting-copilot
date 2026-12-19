<script setup lang="ts">
/** 语义状态胶囊：把后端状态/决策/建议统一映射成颜色与中文标签。 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    status?: string | null
    label?: string
    tone?: 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'violet'
    size?: 'sm' | 'md'
  }>(),
  { status: '', label: '', tone: undefined, size: 'md' },
)

const STATUS_MAP: Record<string, { label: string; tone: string }> = {
  pending: { label: '待处理', tone: 'neutral' },
  in_progress: { label: '进行中', tone: 'info' },
  screening: { label: '筛选中', tone: 'info' },
  completed: { label: '已完成', tone: 'success' },
  done: { label: '已完成', tone: 'success' },
  awaiting_hr: { label: '待 HR 决策', tone: 'warning' },
  awaiting_decision: { label: '待 HR 决策', tone: 'warning' },
  awaiting_answer: { label: '等待回答', tone: 'info' },
  aborted: { label: '异常中止', tone: 'danger' },
  error: { label: '运行失败', tone: 'danger' },
  rejected_hard_gate: { label: '硬门槛未通过', tone: 'danger' },
  rejected_by_hr: { label: 'HR 已驳回', tone: 'danger' },
  needs_manual_education: { label: '学历待人工复核', tone: 'warning' },
  unqualified: { label: '不推荐', tone: 'danger' },
  locked: { label: '已锁版', tone: 'success' },
  draft: { label: '草稿', tone: 'neutral' },
  active: { label: '招聘中', tone: 'info' },
  archived: { label: '已归档', tone: 'neutral' },
  parsed: { label: '已解析', tone: 'success' },
  failed: { label: '解析失败', tone: 'danger' },
  通过: { label: '通过', tone: 'success' },
  待定: { label: '待定', tone: 'warning' },
  驳回: { label: '驳回', tone: 'danger' },
  淘汰: { label: '淘汰', tone: 'danger' },
  强烈推荐: { label: '强烈推荐', tone: 'success' },
  推荐: { label: '推荐', tone: 'success' },
  不推荐: { label: '不推荐', tone: 'danger' },
  建议推进: { label: '建议推进', tone: 'success' },
  建议面试: { label: '建议面试', tone: 'success' },
  人工复核: { label: '人工复核', tone: 'warning' },
  淘汰建议: { label: '淘汰建议', tone: 'danger' },
}

const resolved = computed(() => {
  const key = String(props.status || '')
  const hit = STATUS_MAP[key]
  return {
    label: props.label || hit?.label || key || '—',
    tone: props.tone || hit?.tone || 'neutral',
  }
})
</script>

<template>
  <span class="status-pill" :class="[`tone-${resolved.tone}`, `size-${size}`]">
    <span class="pill-dot" aria-hidden="true"></span>
    <span>{{ resolved.label }}</span>
  </span>
</template>

<style scoped>
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  border: 1px solid transparent;
  font-size: var(--text-xs);
  font-weight: 700;
  line-height: 1.5;
  white-space: nowrap;
}

.status-pill.size-sm {
  padding: 1px 8px;
  font-size: 11px;
}

.pill-dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.tone-neutral {
  background: #f1f5f9;
  border-color: var(--c-border);
  color: var(--c-text-secondary);
}

.tone-info {
  background: var(--c-info-soft);
  border-color: var(--c-info-border);
  color: var(--c-info);
}

.tone-success {
  background: var(--c-success-soft);
  border-color: var(--c-success-border);
  color: var(--c-success);
}

.tone-warning {
  background: var(--c-warning-soft);
  border-color: var(--c-warning-border);
  color: var(--c-warning);
}

.tone-danger {
  background: var(--c-danger-soft);
  border-color: var(--c-danger-border);
  color: var(--c-danger);
}

.tone-violet {
  background: var(--c-violet-soft);
  border-color: var(--c-violet-border);
  color: var(--c-violet);
}
</style>
