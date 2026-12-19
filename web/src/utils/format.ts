/**
 * 展示层格式化工具：仅做时间与哈希的只读呈现，不参与任何评分或业务判定。
 */

/** 把后端返回的 ISO 时间格式化为本地 `YYYY-MM-DD HH:mm`；无法解析时原样返回。 */
export function formatDateTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/** 截短哈希/长 ID 用于卡片摘要，完整值在详情页展示。 */
export function shortHash(value?: string | null, length = 12): string {
  if (!value) return '—'
  const text = String(value)
  return text.length > length ? text.slice(0, length) : text
}

/** 取文本前 N 个字符，超长补省略号（仅展示用）。 */
export function truncateText(value?: string | null, length = 80): string {
  if (!value) return ''
  const text = String(value)
  return text.length > length ? `${text.slice(0, length)}…` : text
}
