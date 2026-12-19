/**
 * 11 维匹配 rubric 的前端只读映射（展示用，不参与评分逻辑）。
 * 名称与 config/rubrics/match_11d.yaml 保持一致；评分与门槛完全由后端计算。
 */

export interface RubricDimension {
  id: string
  name: string
  core: boolean
}

export const RUBRIC_DIMENSIONS: RubricDimension[] = [
  { id: 'd01', name: '核心技能匹配', core: true },
  { id: 'd02', name: '技能深度', core: true },
  { id: 'd03', name: '项目相关度', core: true },
  { id: 'd04', name: '项目成果与量化影响', core: true },
  { id: 'd05', name: '年限与职级匹配', core: true },
  { id: 'd06', name: '职责范围与协作复杂度', core: true },
  { id: 'd07', name: '领域/行业背景', core: true },
  { id: 'd08', name: '论文/专利/开源与公开成果', core: false },
  { id: 'd09', name: '专业资质/技术认证', core: false },
  { id: 'd10', name: '教育专业相关度', core: true },
  { id: 'd11', name: '成长轨迹与学习敏锐度', core: true },
]

export function dimensionName(id: string): string {
  return RUBRIC_DIMENSIONS.find((item) => item.id === id)?.name || id
}

/** 把后端 flag 原始值翻译成可读中文说明。 */
export function flagLabel(flag: string): string {
  if (flag.startsWith('optional_dim_zeroed:')) {
    const id = flag.slice('optional_dim_zeroed:'.length)
    return `${id} ${dimensionName(id)}：可选维无证据，按规则记 0 分`
  }
  if (flag.startsWith('evidence_downgraded:')) {
    const id = flag.slice('evidence_downgraded:'.length)
    return `${id} ${dimensionName(id)}：证据回验失败，已降级为证据不足`
  }
  if (flag.startsWith('evidence_repair_started:')) {
    return `证据补检已启动（${flag.slice('evidence_repair_started:'.length)}）`
  }
  if (flag.startsWith('education_bonus:')) {
    const rest = flag.slice('education_bonus:'.length)
    const [level, delta] = rest.split(':')
    return `学历加分：${degreeLabel(level)} ${delta || ''}`.trim()
  }
  if (flag === 'reflection_triggered') return '蓝军复核已触发'
  if (flag === 'reflection_unresolved') return '蓝军复核后评分分歧仍未收敛'
  if (flag === 'prompt_injection_detected') return '检测到提示词注入信号'
  if (flag === 'repair_failed') return '证据补检失败'
  if (flag === 'blue_team_failed') return '蓝军复核调用失败'
  if (flag === 'reeval_failed') return '蓝军复核重评失败'
  return flag
}

export function degreeLabel(value?: string | null): string {
  const map: Record<string, string> = {
    high_school: '高中',
    associate: '大专',
    bachelor: '本科',
    master: '硕士',
    doctorate: '博士',
  }
  if (!value) return '—'
  return map[value] || value
}

export function seniorityLabel(value?: string | null): string {
  const map: Record<string, string> = {
    junior: '初级',
    mid: '中级',
    senior: '高级',
    lead: '专家 / 负责人',
  }
  if (!value) return '—'
  return map[value] || value
}

/** 决策建议的语义色调，用于总分环与状态胶囊。 */
export function suggestionTone(suggestion?: string | null): 'success' | 'warning' | 'danger' | 'brand' {
  const value = String(suggestion || '')
  if (value === '强烈推进' || value === '建议面试' || value === '建议推进') return 'success'
  if (value === '待定' || value === '待人工核实') return 'warning'
  if (value === '不推进' || value === '淘汰建议') return 'danger'
  return 'brand'
}

/** 把状态码映射成中文，便于只读说明与操作禁用提示。 */
export function runStatusLabel(status?: string | null): string {
  const map: Record<string, string> = {
    pending: '待处理',
    in_progress: '进行中',
    awaiting_hr: '待 HR 决策',
    completed: '已完成',
    rejected_hard_gate: '硬门槛未通过',
    rejected_by_hr: 'HR 已驳回',
    needs_manual_education: '学历待人工复核',
    unqualified: '校验未通过',
    error: '运行失败',
    aborted: '异常中止',
  }
  if (!status) return '—'
  return map[status] || status
}
