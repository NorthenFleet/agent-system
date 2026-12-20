export const domainTitles = {
  person: '人', project: '项目', software: '程序', tactics: '战术', planning: '筹划'
} as const

export type Domain = keyof typeof domainTitles
export type ZhixingFocus = Domain | ''
export type MissionMode = 'software' | 'document'

export interface ZhixingCatalog {
  status: 'live' | 'snapshot' | 'unavailable'
  version: string
  sha256: string
  governance: string[]
  modes: Record<MissionMode, Domain[]>
  families: Array<{
    id: Domain
    title: string
    focus: string
    question: string
    boundary: string
    objects: Array<{ name: string; constraint: string; permission: string }>
  }>
}

export function asDomain(value: unknown): ZhixingFocus {
  return typeof value === 'string' && Object.hasOwn(domainTitles, value) ? value as Domain : ''
}

// Only the optional domain travels from the client. The server binds the rules and version.
export function zhixingContext(focus: ZhixingFocus) {
  return focus ? { context: { zhixing_focus: focus } } : {}
}

export function missionGuidance(value: unknown) {
  if (!value || typeof value !== 'object') return null
  const { status, version, sha256, domains, content } = value as Record<string, unknown>
  if ((status !== 'live' && status !== 'snapshot') ||
      typeof version !== 'string' || !version || typeof sha256 !== 'string' || !sha256 ||
      !Array.isArray(domains) || !domains.length || typeof content !== 'string' || !content.trim()) return null
  const labels = domains.map(asDomain).map(id => id && domainTitles[id]).filter(Boolean)
  return { status, version, sha256, content, labels: labels.join(' · ') }
}
