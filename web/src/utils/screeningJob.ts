/** A2 异步任务前端辅助：状态判定、阶段中文名与任务等待。 */
import { getScreening } from '@/api'
import type { ScreeningView } from '@/api/types'

export const ACTIVE_JOB_STATUSES = ['queued', 'running', 'cancelling'] as const
export const TERMINAL_JOB_STATUSES = ['succeeded', 'failed', 'error', 'cancelled'] as const

export function isActiveJobStatus(status?: string | null): boolean {
  return Boolean(status && (ACTIVE_JOB_STATUSES as readonly string[]).includes(String(status)))
}

const STAGE_LABELS: Record<string, string> = {
  starting: '准备开始',
  resume_extract: '解析简历画像',
  extract_profile: '抽取候选人画像',
  hard_gate: '硬门槛校验',
  match_score: '11 维匹配评分',
  match_draft: '匹配草稿评分',
  evidence_verify: '证据回验',
  repair_evidence: '证据修复',
  blue_team_review: '蓝军复核',
  blue_team_reflect: '蓝军复评',
  hr_gate: '等待 HR 决策',
  question_gen: '生成并锁版题单',
  persist: '保存结果与通知',
  persist_and_notify: '保存结果与通知',
  done: '已完成',
  cancelled: '已取消',
}

export function jobStageLabel(stage?: string | null): string {
  const key = String(stage || '').trim()
  if (!key) return '排队中'
  return STAGE_LABELS[key] || key
}

export function jobErrorText(view: Pick<ScreeningView, 'error' | 'error_code' | 'error_message'> | null | undefined): string {
  if (!view) return ''
  const raw = view.error
  if (raw && typeof raw === 'object') {
    const code = String((raw as Record<string, unknown>).code || '')
    const message = String((raw as Record<string, unknown>).message || '')
    return [code, message].filter(Boolean).join('：')
  }
  if (typeof raw === 'string' && raw.trim()) return raw.trim()
  const code = String(view.error_code || '')
  const message = String(view.error_message || '')
  return [code, message].filter(Boolean).join('：')
}

/** 轮询等待指定申请/版本的任务离开 queued/running/cancelling，返回最后一次视图。 */
export async function waitForScreeningJob(
  applicationId: string,
  runVersion: number,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<ScreeningView | null> {
  const intervalMs = Math.max(200, options.intervalMs ?? 1000)
  const timeoutMs = Math.max(intervalMs, options.timeoutMs ?? 180000)
  const deadline = Date.now() + timeoutMs
  let last: ScreeningView | null = null
  while (Date.now() < deadline) {
    try {
      const view = await getScreening(applicationId, runVersion)
      last = view
      if (!isActiveJobStatus(view.status) && view.job_status !== 'queued' && view.job_status !== 'running') {
        return view
      }
    } catch {
      // 任务尚未创建目标版本运行行（如驳回新版本）时短暂 404，继续等待
    }
    await new Promise((resolve) => window.setTimeout(resolve, intervalMs))
  }
  return last
}