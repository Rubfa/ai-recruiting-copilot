/**
 * 面试展示层辅助：动作中文名、紧凑评分归一化、事件 id 轮次解析。
 * 仅做只读展示转换，不参与任何评分或业务判定。
 */

export const ACTION_LABELS: Record<string, string> = {
  ask_new: '新题',
  follow_up: '追问',
  probe_evidence: '证据追问',
  challenge_contradiction: '矛盾质询',
  transition_phase: '阶段切换',
  end_interview: '结束面试',
}

export function actionLabel(action?: string | null): string {
  const key = String(action || '')
  return ACTION_LABELS[key] || key || '—'
}

export function levelLabel(level?: string | null): string {
  switch (String(level || '')) {
    case 'excellent':
      return '优秀'
    case 'pass':
      return '合格'
    case 'fail':
      return '待提升'
    case 'unexamined':
      return '未充分考察'
    default:
      return String(level || '—')
  }
}

export interface CompactEvaluationDimension {
  dimension_id: string
  score: number | null
  level: string
}

export interface CompactEvaluation {
  dimension_scores: CompactEvaluationDimension[]
  communication_score: number | null
  communication_level: string
  unexamined_dimension_ids: string[]
}

function asNumberOrNull(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  return null
}

/** 归一化图状态里的紧凑评分（turns[].evaluation / 消息 analysis.evaluation）。 */
export function normalizeEvaluation(raw: unknown): CompactEvaluation | null {
  if (!raw || typeof raw !== 'object') return null
  const obj = raw as Record<string, unknown>
  const dimsRaw = obj.dimension_scores
  if (!Array.isArray(dimsRaw) && obj.communication_score === undefined) return null
  const dimension_scores: CompactEvaluationDimension[] = []
  if (Array.isArray(dimsRaw)) {
    for (const item of dimsRaw) {
      if (!item || typeof item !== 'object') continue
      const row = item as Record<string, unknown>
      const did = String(row.dimension_id || '')
      if (!did) continue
      dimension_scores.push({
        dimension_id: did,
        score: asNumberOrNull(row.score),
        level: String(row.level || ''),
      })
    }
  }
  const unexamined = Array.isArray(obj.unexamined_dimension_ids)
    ? (obj.unexamined_dimension_ids as unknown[]).map((v) => String(v))
    : []
  return {
    dimension_scores,
    communication_score: asNumberOrNull(obj.communication_score),
    communication_level: String(obj.communication_level || ''),
    unexamined_dimension_ids: unexamined,
  }
}

/** 从事件 id（`3.2` / `3.complete` / `3.start`）提取轮次；无轮次返回 0。 */
export function parseTurnFromEventId(id?: string | null): number {
  const match = /^(\d+)(?:\.|$)/.exec(String(id || '').trim())
  if (!match) return 0
  const turn = Number(match[1])
  return Number.isFinite(turn) && turn > 0 ? turn : 0
}

/** 分数色阶：>=7 通过（绿），4–7 待核实（黄），<4 风险（红），空为未考察。 */
export function scoreTone(score?: number | null): 'ok' | 'warn' | 'bad' | 'none' {
  if (typeof score !== 'number' || !Number.isFinite(score)) return 'none'
  if (score >= 7) return 'ok'
  if (score >= 4) return 'warn'
  return 'bad'
}
