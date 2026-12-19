<script setup lang="ts">
/** SVG 分数环：无图表库依赖，支持 0-100 分与空值（未评分）状态。 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    value?: number | null
    max?: number
    size?: number
    stroke?: number
    label?: string
    sublabel?: string
    tone?: 'brand' | 'success' | 'warning' | 'danger'
  }>(),
  { value: null, max: 100, size: 120, stroke: 10, label: '', sublabel: '', tone: 'brand' },
)

const radius = computed(() => (props.size - props.stroke) / 2)
const circumference = computed(() => 2 * Math.PI * radius.value)
const ratio = computed(() => {
  if (props.value === null || props.value === undefined || Number.isNaN(Number(props.value))) return 0
  return Math.max(0, Math.min(1, Number(props.value) / props.max))
})
const dash = computed(() => `${circumference.value * ratio.value} ${circumference.value}`)
const display = computed(() => {
  if (props.value === null || props.value === undefined || Number.isNaN(Number(props.value))) return '—'
  const n = Number(props.value)
  return Number.isInteger(n) ? String(n) : n.toFixed(1)
})
const gradientId = computed(() => `ring-${props.tone}-${props.size}`)
</script>

<template>
  <div
    class="score-ring"
    :class="[`tone-${tone}`, { 'is-empty': value === null || value === undefined }]"
    role="img"
    :aria-label="`${label || '总分'}：${display} / ${max}`"
  >
    <svg :width="size" :height="size" :viewBox="`0 0 ${size} ${size}`" aria-hidden="true">
      <defs>
        <linearGradient :id="gradientId" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="var(--ring-from)" />
          <stop offset="100%" stop-color="var(--ring-to)" />
        </linearGradient>
      </defs>
      <circle
        class="ring-track"
        :cx="size / 2"
        :cy="size / 2"
        :r="radius"
        fill="none"
        :stroke-width="stroke"
      />
      <circle
        class="ring-value"
        :cx="size / 2"
        :cy="size / 2"
        :r="radius"
        fill="none"
        :stroke="`url(#${gradientId})`"
        :stroke-width="stroke"
        stroke-linecap="round"
        :stroke-dasharray="dash"
        :transform="`rotate(-90 ${size / 2} ${size / 2})`"
      />
    </svg>
    <div class="ring-center">
      <span class="ring-number">{{ display }}</span>
      <span v-if="label" class="ring-label">{{ label }}</span>
      <span v-if="sublabel" class="ring-sub">{{ sublabel }}</span>
    </div>
  </div>
</template>

<style scoped>
.score-ring {
  --ring-from: #3b82f6;
  --ring-to: #7c3aed;
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
}

.score-ring.tone-success {
  --ring-from: #10b981;
  --ring-to: #059669;
}

.score-ring.tone-warning {
  --ring-from: #f59e0b;
  --ring-to: #d97706;
}

.score-ring.tone-danger {
  --ring-from: #f87171;
  --ring-to: #dc2626;
}

.ring-track {
  stroke: #e8eef8;
}

.ring-value {
  transition: stroke-dasharray 600ms ease;
}

.is-empty .ring-value {
  opacity: 0;
}

.ring-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1px;
  padding: 0 14px;
  text-align: center;
}

.ring-number {
  font-size: 28px;
  font-weight: 800;
  line-height: 1.1;
  letter-spacing: -0.02em;
  color: var(--c-text);
  font-variant-numeric: tabular-nums;
}

.ring-label {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text-secondary);
}

.ring-sub {
  font-size: 11px;
  color: var(--c-text-muted);
}
</style>
