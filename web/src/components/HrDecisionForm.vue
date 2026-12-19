<script setup lang="ts">
/**
 * HR 决策表单：通过 / 待定 / 淘汰 三态。
 * 前端强制三态均填写理由（淘汰空白由后端强制拒绝）；提交由父组件调用后端并回写状态。
 */
import { computed, ref } from 'vue'
import { CircleCheck, Warning } from '@element-plus/icons-vue'

const props = withDefaults(
  defineProps<{
    options?: string[]
    pendingRounds?: number
    submitting?: boolean
    disabled?: boolean
  }>(),
  {
    options: () => ['通过', '待定', '淘汰'],
    pendingRounds: 0,
    submitting: false,
    disabled: false,
  },
)

const emit = defineEmits<{
  submit: [payload: { decision: string; reason: string }]
}>()

const decision = ref('')
const reason = ref('')
const error = ref('')

const presets = computed<Record<string, string>>(() => ({
  通过: '综合达标：核心维度证据充分，建议进入下一轮。',
  待定: '待定：需补充关键维度证据后再行审议。',
  淘汰: '淘汰：核心岗位要求证据不足，与当前岗位不匹配。',
}))

const decisionHint = computed(() => {
  if (decision.value === '通过') return '通过后将结束面试并把决策写入 decision_feedback，之后不可再修改。'
  if (decision.value === '待定') return '待定不会结束面试，会累加待定轮次并继续挂起，可稍后再次决策。'
  if (decision.value === '淘汰') return '淘汰必须填写非空理由，写入 decision_feedback 并结束面试，终局后只读。'
  return '请选择一种决策并填写理由；理由必填，用于后续审计与决策反馈。'
})

function choose(option: string) {
  if (props.disabled || props.submitting) return
  decision.value = option
  error.value = ''
}

function applyPreset() {
  if (!decision.value || props.disabled) return
  reason.value = presets.value[decision.value] || ''
  error.value = ''
}

function submit() {
  if (props.disabled || props.submitting) return
  const cleanReason = reason.value.trim()
  if (!decision.value) {
    error.value = '请选择 HR 决策（通过 / 待定 / 淘汰）。'
    return
  }
  if (!cleanReason) {
    error.value =
      decision.value === '淘汰'
        ? '淘汰必须填写非空理由（仅空白字符不算理由）。'
        : '请填写 HR 决策理由：通过 / 待定 / 淘汰均需说明依据。'
    return
  }
  error.value = ''
  emit('submit', { decision: decision.value, reason: cleanReason })
}

function reset() {
  decision.value = ''
  reason.value = ''
  error.value = ''
}

defineExpose({ reset })
</script>

<template>
  <section class="hr-form card" data-testid="hr-decision-form" aria-label="HR 决策表单">
    <header class="hr-form-head">
      <div>
        <p class="eyebrow">终局决策</p>
        <h2>HR 决策</h2>
        <p class="muted hr-form-desc">
          请选择决策并填写理由；决策写入后端 <code>decision_feedback</code>，终局（通过 / 淘汰）后只读。
        </p>
      </div>
      <span v-if="pendingRounds > 0" class="pending-chip" data-testid="hr-pending-rounds">
        已待定 {{ pendingRounds }} 次
      </span>
    </header>

    <div class="hr-options" role="radiogroup" aria-label="HR 决策选项">
      <button
        v-for="option in props.options"
        :key="option"
        type="button"
        class="hr-option"
        :class="[`is-${option}`, { 'is-active': decision === option }]"
        role="radio"
        :aria-checked="decision === option"
        :disabled="props.disabled || props.submitting"
        :data-testid="`hr-decision-option-${option}`"
        @click="choose(option)"
      >
        <span class="hr-option-dot" aria-hidden="true"></span>
        <span class="hr-option-label">{{ option }}</span>
      </button>
    </div>
    <p class="hr-hint" data-testid="hr-decision-hint">{{ decisionHint }}</p>

    <div class="hr-reason-field">
      <div class="hr-reason-head">
        <label for="hr-reason-input">决策理由 <span class="required">*</span></label>
        <button
          type="button"
          class="link-btn"
          :disabled="!decision || props.disabled || props.submitting"
          data-testid="hr-reason-preset"
          @click="applyPreset"
        >
          填入示例理由
        </button>
      </div>
      <textarea
        id="hr-reason-input"
        v-model="reason"
        class="hr-reason-input"
        rows="4"
        maxlength="1000"
        placeholder="请写明判断依据（例如：核心维度证据充分 / 需补充项目深度证据 / 关键硬门槛不匹配）…"
        :disabled="props.disabled || props.submitting"
        data-testid="hr-reason-input"
        @input="error = ''"
      ></textarea>
      <div class="hr-reason-foot">
        <span>理由必填（通过 / 待定 / 淘汰均需说明依据）</span>
        <span>{{ reason.length }} / 1000</span>
      </div>
    </div>

    <p v-if="error" class="hr-error" role="alert" data-testid="hr-decision-error">
      <el-icon><Warning /></el-icon>
      <span>{{ error }}</span>
    </p>

    <button
      type="button"
      class="hr-submit"
      :disabled="props.disabled || props.submitting"
      data-testid="hr-decision-submit"
      @click="submit"
    >
      <el-icon v-if="!props.submitting"><CircleCheck /></el-icon>
      <span>{{ props.submitting ? '正在提交决策…' : '提交 HR 决策' }}</span>
    </button>
    <p v-if="props.disabled" class="hr-locked-note">面试已进入只读终局状态，不可重复提交决策。</p>
  </section>
</template>

<style scoped>
.hr-form {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}
.hr-form-head {
  display: flex;
  justify-content: space-between;
  gap: var(--space-3);
  align-items: flex-start;
}
.hr-form-head h2 {
  margin: 2px 0 6px;
  font-size: var(--text-lg);
  color: var(--c-text);
}
.hr-form-desc {
  margin: 0;
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}
.hr-form-desc code {
  font-family: var(--font-mono);
  font-size: 11px;
  background: var(--c-surface-soft);
  border-radius: 4px;
  padding: 1px 4px;
}
.pending-chip {
  flex: none;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-warning);
  background: var(--c-warning-soft);
  border: 1px solid var(--c-warning-border);
  border-radius: var(--radius-pill);
  padding: 3px 10px;
}
.hr-options {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-2);
}
.hr-option {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  padding: 10px 8px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--c-border);
  background: var(--c-surface);
  color: var(--c-text-secondary);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  transition: all var(--transition-fast);
}
.hr-option:hover:not(:disabled) {
  border-color: var(--c-border-strong);
  background: var(--c-surface-hover);
}
.hr-option:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.hr-option:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.hr-option-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  border: 2px solid var(--c-border-strong);
  background: transparent;
}
.hr-option.is-active {
  border-color: var(--c-primary);
  background: var(--c-primary-soft);
  color: var(--c-primary-strong);
  box-shadow: 0 0 0 1px var(--c-primary);
}
.hr-option.is-通过.is-active {
  border-color: var(--c-success);
  background: var(--c-success-soft);
  color: var(--c-success);
  box-shadow: 0 0 0 1px var(--c-success);
}
.hr-option.is-淘汰.is-active {
  border-color: var(--c-danger);
  background: var(--c-danger-soft);
  color: var(--c-danger);
  box-shadow: 0 0 0 1px var(--c-danger);
}
.hr-option.is-待定.is-active .hr-option-dot,
.hr-option.is-active .hr-option-dot {
  border-color: currentColor;
  background: currentColor;
}
.hr-hint {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--c-text-muted);
  line-height: var(--leading-normal);
}
.hr-reason-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.hr-reason-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--c-text);
}
.required {
  color: var(--c-danger);
}
.hr-reason-input {
  width: 100%;
  resize: vertical;
  min-height: 86px;
  padding: 10px 12px;
  border: 1px solid var(--c-border);
  border-radius: var(--radius-sm);
  background: var(--c-surface);
  color: var(--c-text);
  font-family: inherit;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  transition: border-color var(--transition-fast), box-shadow var(--transition-fast);
}
.hr-reason-input:focus {
  outline: none;
  border-color: var(--c-primary);
  box-shadow: var(--focus-ring);
}
.hr-reason-input:disabled {
  background: var(--c-surface-soft);
  color: var(--c-text-muted);
}
.hr-reason-foot {
  display: flex;
  justify-content: space-between;
  gap: var(--space-2);
  font-size: 11px;
  color: var(--c-text-faint);
}
.hr-error {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--c-danger-soft);
  border: 1px solid var(--c-danger-border);
  color: var(--c-danger);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}
.hr-error .el-icon {
  margin-top: 2px;
  flex: none;
}
.hr-submit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  padding: 11px 14px;
  border: none;
  border-radius: var(--radius-sm);
  background: var(--grad-brand);
  color: #fff;
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
  transition: filter var(--transition-fast), transform var(--transition-fast);
}
.hr-submit:hover:not(:disabled) {
  filter: brightness(1.06);
}
.hr-submit:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.hr-submit:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.hr-locked-note {
  margin: 0;
  font-size: 11px;
  color: var(--c-text-faint);
  text-align: center;
}
@media (max-width: 900px) {
  .hr-options {
    grid-template-columns: 1fr;
  }
}
</style>
