/**
 * 本地 JD 文本启发式解析（仅用于表单预填，最终以 HR 编辑确认的字段为准）。
 * 不调用任何外部服务；解析失败时返回空字段，由用户手动补全。
 */

export interface ParsedJd {
  title: string
  seniority: string
  domain: string
  years_required: number | null
  min_degree: string
  must_have: string[]
  nice_to_have: string[]
  responsibilities: string[]
  soft_skills: string[]
  disqualifiers: string[]
}

const DEGREE_RULES: Array<{ keyword: RegExp; value: string }> = [
  { keyword: /博士/, value: 'doctorate' },
  { keyword: /硕士|研究生/, value: 'master' },
  { keyword: /大专|专科/, value: 'associate' },
  { keyword: /高中/, value: 'high_school' },
  { keyword: /本科|学士/, value: 'bachelor' },
]

function cleanLine(line: string): string {
  return line
    .replace(/^[\s>*\-•·]+/, '')
    .replace(/^\d+[.、)]\s*/, '')
    .replace(/^\（?\d+\）?[.、)]?\s*/, '')
    .trim()
}

function uniq(items: string[]): string[] {
  return Array.from(new Set(items.filter((item) => item.length > 0)))
}

function splitInline(text: string): string[] {
  return text
    .split(/[；;。]/)
    .map((item) => item.replace(/[，,、]$/, '').trim())
    .filter((item) => item.length >= 2)
}

function inferSeniority(text: string): string {
  if (/总监|负责人|技术专家|架构师|CTO/i.test(text)) return 'lead'
  if (/高级|资深|senior/i.test(text)) return 'senior'
  if (/初级|助理|应届|junior/i.test(text)) return 'junior'
  return 'mid'
}

function inferDomain(text: string): string {
  const rules: Array<[RegExp, string]> = [
    [/算法|大模型|LLM|AIGC|机器学习|人工智能/, '人工智能 / 大模型'],
    [/前端|Vue|React|Web/i, '前端工程'],
    [/后端|服务端|Java|Go|Python|分布式/, '后端工程'],
    [/数据|数仓|分析|BI/i, '数据'],
    [/产品/, '产品'],
    [/测试|QA/i, '质量保障'],
    [/运维|SRE|DevOps/i, '基础设施'],
  ]
  for (const [pattern, domain] of rules) {
    if (pattern.test(text)) return domain
  }
  return ''
}

/** 从粘贴的 JD 文本中抽取结构化字段；抽取不到的字段为空，留给表单编辑。 */
export function parseJdText(raw: string): ParsedJd {
  const text = (raw || '').replace(/\r\n/g, '\n').trim()
  const lines = text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
  const result: ParsedJd = {
    title: '',
    seniority: inferSeniority(text),
    domain: inferDomain(text),
    years_required: null,
    min_degree: 'bachelor',
    must_have: [],
    nice_to_have: [],
    responsibilities: [],
    soft_skills: [],
    disqualifiers: [],
  }
  if (!text) return result

  const titleLine =
    /(?:岗位名称|职位名称|岗位|职位)\s*[:：]\s*(.+)/.exec(text)?.[1] ||
    lines.find((line) => !/[:：]$/.test(line) && line.length <= 24 && !/要求|职责|描述/.test(line)) ||
    ''
  result.title = titleLine.replace(/^#+\s*/, '').trim()

  const years = /(\d+)\s*年(?:以上)?(?:的)?(?:相关)?(?:工作)?经验/.exec(text)?.[1]
  if (years) result.years_required = Number(years)

  for (const rule of DEGREE_RULES) {
    if (rule.keyword.test(text)) {
      result.min_degree = rule.value
      break
    }
  }

  let section: 'must' | 'nice' | 'resp' | 'soft' | 'disq' | '' = ''
  for (const line of lines) {
    const isHeading = /^[#\d（(]*\s*(?:【|\*\*)?[^。！？]{0,14}(?:要求|职责|描述|加分|资格|技能|能力|福利|待遇)[^。！？]{0,6}(?:】|\*\*)?\s*[:：]?\s*$/.test(
      line,
    )
    if (isHeading) {
      if (/加分|优先|nice/i.test(line)) section = 'nice'
      else if (/职责|工作内容|岗位描述|你会做/.test(line)) section = 'resp'
      else if (/软技能|素质|综合能力|能力要求/.test(line) && !/任职|岗位/.test(line)) section = 'soft'
      else if (/淘汰|一票否决|不符合/.test(line)) section = 'disq'
      else if (/要求|资格|技能|任职|能力/.test(line)) section = 'must'
      else section = ''
      continue
    }

    const cleaned = cleanLine(line)
    if (!cleaned) continue
    const inlineMust = /^(?:必须|硬性要求|任职要求|要求)[:：]\s*(.+)$/.exec(cleaned)
    const inlineNice = /^(?:加分项|优先条件)[:：]\s*(.+)$/.exec(cleaned)
    if (inlineMust) {
      result.must_have.push(...splitInline(inlineMust[1]))
      section = 'must'
      continue
    }
    if (inlineNice) {
      result.nice_to_have.push(...splitInline(inlineNice[1]))
      section = 'nice'
      continue
    }

    const items = cleaned.length > 48 ? splitInline(cleaned) : [cleaned]
    if (section === 'must') result.must_have.push(...items)
    else if (section === 'nice') result.nice_to_have.push(...items)
    else if (section === 'resp') result.responsibilities.push(...items)
    else if (section === 'soft') result.soft_skills.push(...items)
    else if (section === 'disq') result.disqualifiers.push(...items)
  }

  // 没写小标题的 JD：从全文里做最小兜底抽取，避免整段丢失
  if (!result.must_have.length) {
    const firstSentence = lines.find((line) => /熟悉|掌握|精通|具备|要求/.test(line))
    if (firstSentence) result.must_have.push(cleanLine(firstSentence).slice(0, 80))
  }
  result.must_have = uniq(result.must_have).slice(0, 12)
  result.nice_to_have = uniq(result.nice_to_have).slice(0, 10)
  result.responsibilities = uniq(result.responsibilities).slice(0, 10)
  result.soft_skills = uniq(result.soft_skills).slice(0, 8)
  result.disqualifiers = uniq(result.disqualifiers).slice(0, 6)
  return result
}

export function linesFromText(text: string): string[] {
  return uniq(
    text
      .replace(/\r\n/g, '\n')
      .split(/[\n；;]/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0),
  )
}
