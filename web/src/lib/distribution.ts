import type {
  DistributionChoices, DistributionFile, DistributionFilter, DistributionGame, DistributionPreview, DistributionRoots, OverwriteMode,
} from '../types/distribution'

export interface ReviewedDistribution {
  source: string
  report: DistributionPreview
}

const dropFallback = '无法读取拖入的路径，请使用「选择文件」或「选择文件夹」。'

// pywebview adds the full path only in its native document-level drop callback.
// Mark this particular event before it bubbles, and ignore late or unrelated replies.
export function distributionDropPath(event: DragEvent, signal: AbortSignal, target: EventTarget = window): Promise<string> {
  const files = event.dataTransfer?.files
  if (!files?.length) return Promise.reject(new Error(dropFallback))
  if (files.length !== 1) return Promise.reject(new Error('请一次拖入一个文件或文件夹。多个配布包可以放在同一文件夹中一起拖入。'))
  const id = crypto.randomUUID()
  Object.assign(event, { kkDistributionDropId: id })
  return new Promise((resolve, reject) => {
    const finish = (path?: string) => {
      clearTimeout(timer)
      target.removeEventListener('kk-distribution-drop', receive)
      signal.removeEventListener('abort', cancel)
      if (path) resolve(path)
      else reject(new Error(dropFallback))
    }
    const receive = (reply: Event) => {
      const detail = (reply as CustomEvent).detail
      if (detail?.id === id) finish(detail.path)
    }
    const cancel = () => finish()
    const timer = setTimeout(cancel, 3500)
    signal.addEventListener('abort', cancel, { once: true })
    target.addEventListener('kk-distribution-drop', receive)
  })
}

export function distributionSize(bytes: number) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  let n = 0
  while (bytes >= 1024 && n < units.length - 1) {
    bytes /= 1024
    n++
  }
  return `${Number(bytes.toFixed(1))} ${units[n]}`
}

export function isNotRecommended(item: DistributionFile) {
  return !!(item.notRecommended || item.installWarning)
}

export function isRiskyInstall(item: DistributionFile) {
  return isNotRecommended(item) && (item.action === 'copy' || item.action === 'overwrite')
}

export function distributionCounts(files: DistributionFile[]) {
  const counts = { all: files.length, copy: 0, overwrite: 0, optional: 0, duplicate: 0, skip: 0, notRecommended: 0 }
  for (const file of files) {
    counts[file.action]++
    if (isNotRecommended(file)) counts.notRecommended++
  }
  return counts
}

function rootKey(path: string) {
  return path.trim().replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase()
}

export const installGames = ['KK', 'KKS'] as const
export const conversionHint = '转换副本命名为「原名-KKTools自动转换.png」。请核对目标游戏的 Mod 兼容性。'

export function dualTargetIssue(roots: DistributionRoots) {
  if (!roots.KK?.trim() || !roots.KKS?.trim()) return '使用 KK/KK2 前，请先在「外观与设置」中设置两个游戏根目录。'
  const kk = rootKey(roots.KK) + '/'
  const kks = rootKey(roots.KKS) + '/'
  if (kk.startsWith(kks) || kks.startsWith(kk)) return '请为 KK 和 KKS 设置两个互不重叠的游戏根目录。'
  return ''
}

export function distributionLocations(root?: string, roots?: DistributionRoots) {
  const lines = installGames.flatMap((game) => roots?.[game] ? [`${game} · ${roots[game]}`] : [])
  return lines.length ? lines : root ? [root] : []
}

export function toggleConversion(selected: string[], id: string) {
  return selected.includes(id) ? selected.filter((key) => key !== id) : [...selected, id]
}

export function sameConversions(selected: string[], actual: string[] = []) {
  const ids = new Set(actual)
  return ids.size === actual.length && ids.size === selected.length && selected.every((id) => ids.delete(id))
}

export function distributionRowKey(file: DistributionFile) {
  // A single-game conversion replaces the original row. In dual mode the new copy is a separate row.
  return JSON.stringify([file.source, file.path, file.installGame, file.conversionId || (file.convertedFrom ? 'copy' : '')])
}

// The backend revalidates the hash, source and destination at install time.
// Do not offer confirmation for a different form or an incomplete preview.
export function canInstallDistribution(
  reviewed: ReviewedDistribution | null, source: string, game: DistributionGame, target: string | DistributionRoots,
  mode: OverwriteMode = 'keep', conversions: string[] = [], choices: DistributionChoices = {},
) {
  if (!reviewed || !source.trim() || reviewed.source !== source.trim()) return false
  const { report } = reviewed
  if (report.installBlocked || !report.planHash || report.game !== game || !sameConversions(conversions, report.conversions)) return false
  if (game === 'BOTH') {
    if (typeof target === 'string' || dualTargetIssue(target)) return false
    if (installGames.some((key) => rootKey(report.targetRoots?.[key] || '') !== rootKey(target[key] || ''))) return false
  } else {
    const root = typeof target === 'string' ? target : target[game]
    if (!root?.trim() || !report.targetRoot || rootKey(report.targetRoot) !== rootKey(root)) return false
    if (report.targetRoots && rootKey(report.targetRoots[game] || '') !== rootKey(root)) return false
  }
  if (report.overwriteMode !== mode || !['keep', 'ask', 'silent'].includes(mode)) return false
  const { copy, overwrite } = distributionCounts(report.files)
  if (overwrite !== report.overwriteCount || !report.installCount || copy + overwrite !== report.installCount) return false
  const reviewedChoices = report.choices ?? {}
  const pending = new Set(Object.keys(choices))
  if (pending.size !== Object.keys(reviewedChoices).length) return false
  for (const id of pending) {
    if (typeof choices[id] !== 'boolean' || choices[id] !== reviewedChoices[id]) return false
  }
  return report.files.every((item) => {
    if (item.choiceId) {
      if (typeof item.selected !== 'boolean') return false
      if (pending.delete(item.choiceId) && item.selected !== choices[item.choiceId]) return false
    }
    if (item.action === 'optional') return !!item.choiceId && item.selected === false
    if (item.action !== 'copy' && item.action !== 'overwrite') return true
    if (item.selected === false) return false
    if (isNotRecommended(item) && (!item.choiceId || choices[item.choiceId] !== true)) return false
    if (mode === 'keep' && item.action === 'overwrite' && !isModUpgrade(item)) return false
    if (!item.destination) return false
    if (game !== 'BOTH') return !item.installGame || item.installGame === game
    const root = item.installGame && report.targetRoots?.[item.installGame]
    return !!root && rootKey(item.destination).startsWith(rootKey(root) + '/')
  }) && pending.size === 0
}

export function distributionVersionWarnings(item: DistributionFile) {
  const warnings = [...(item.versionWarnings ?? [])]
  for (const [guid, items] of Object.entries(item.removedItems ?? {})) {
    if (!items.length) continue
    const slots = items.map(([category, slot]) => `${category}/${slot}`).join('、')
    warnings.push(`${guid} · 新版缺少的物品（类别/原始 Slot）　${slots}`)
  }
  return warnings
}

function isModUpgrade(item: DistributionFile) {
  return item.kind === 'mod' && item.action === 'overwrite' && !!item.upgradeFrom && !!item.version
}

function overwriteLine(item: DistributionFile) {
  if (!isModUpgrade(item)) return item.destination
  const game = item.installGame ? item.installGame + ' · ' : ''
  return `${game}${item.guid || item.path}　${item.upgradeFrom} → ${item.version}\n${item.destination}`
}

function installationRiskLines(report: DistributionPreview) {
  const items = report.files.filter(isRiskyInstall)
  if (!items.length) return []
  return [
    '以下文件已手动勾选，仍不建议安装。',
    ...items.map((item) => {
      const name = item.name === item.path ? '' : item.name
      const label = [item.installGame, item.path, name].filter(Boolean).join(' · ')
      return item.installWarning ? `${label}\n${item.installWarning}` : label
    }),
    '',
  ]
}

export function distributionConfirmation({ source, report }: ReviewedDistribution) {
  const { copy, overwrite, optional, duplicate, skip } = distributionCounts(report.files)
  const upgrades = report.files.filter(isModUpgrade)
  const warnings = report.files.flatMap((item) =>
    item.action === 'copy' || item.action === 'overwrite'
      ? distributionVersionWarnings(item).map((warning) => [item.installGame, item.path, warning].filter(Boolean).join(' · '))
      : [],
  )
  return [
    ...installationRiskLines(report),
    `来源　${source}`,
    ...distributionLocations(report.targetRoot, report.game === 'BOTH' ? report.targetRoots : { [report.game]: report.targetRoot })
      .map((line) => `目标　${line}`),
    '',
    '请先关闭游戏、工作室和启动器。',
    overwrite ? '筛选只影响列表显示，所有标为「安装」和「覆盖」的文件都会复制。' : '筛选只影响列表显示，所有标为「安装」的文件都会复制。',
    `将复制 ${report.installCount} 项（${distributionSize(report.installBytes)}），重复 ${duplicate} 项，跳过 ${skip} 项。`,
    ...(optional ? [`另有 ${optional} 项未勾选，本次不安装。`] : []),
    ...(report.conversions?.length ? [conversionHint] : []),
    overwrite ? `其中新增 ${copy} 项，覆盖 ${overwrite} 项。覆盖前会备份原文件。` : '保留源文件，不覆盖已有文件。',
    ...(upgrades.length ? [
      '',
      report.overwriteMode === 'keep' ? '仅以下 Mod 升级会覆盖原文件。' : '本次升级以下 Mod。',
      '原文件将先备份到游戏根目录下的 .kktools-backups 文件夹。',
      ...upgrades.map(overwriteLine),
    ] : []),
    ...(warnings.length ? ['', '请核对以下版本提示。', ...warnings] : []),
  ].join('\n')
}

export function needsOverwriteConfirmation(report: DistributionPreview) {
  return report.overwriteMode === 'ask' && report.overwriteCount > 0
}

export function overwriteConfirmation(report: DistributionPreview) {
  const paths = report.files.filter((item) => item.action === 'overwrite').map(overwriteLine)
  return [
    ...installationRiskLines(report),
    `将覆盖以下 ${paths.length} 个文件。原文件会先备份到游戏根目录下的 .kktools-backups 文件夹。`,
    '选择「返回清单」可取消本次安装，不会写入任何文件。',
    '', ...paths,
  ].join('\n')
}

export function distributionNotice(item: DistributionFile) {
  const mods = item.modSummary
  const warnings = [...new Set([...(item.errors ?? []), ...(item.textureErrors ?? [])])]
  let issueCount = warnings.length + Object.keys(item.removedItems ?? {}).length
  let summary = item.installReason || item.reason
  if (isRiskyInstall(item)) summary = item.action === 'overwrite' ? '已手动勾选覆盖' : '已手动勾选安装'
  let detail = ''
  if (mods) {
    const missing = item.missing ?? []
    const conflicts = item.conflicts ?? []
    issueCount += missing.length + conflicts.length + mods.repository.length
    if (!isNotRecommended(item)) {
      if (item.action === 'copy') summary = item.kind === 'coordinate' && item.game === '?' ? '按指定游戏安装' : '可安装'
      if (item.action === 'overwrite') summary = '可覆盖安装'
    }
    if (missing.length) summary += `，检测到 ${missing.length} 项 Mod 缺失`
    if (mods.total || !item.errors?.length) {
      detail = `检测到该卡引用 ${mods.total} 项 Mod，随本次配布一同安装 ${mods.installing} 项，游戏已安装 ${mods.installed} 项`
      if (mods.repository.length) detail += `，仅仓库有 ${mods.repository.length} 项`
      if (mods.blocked) detail += `，因冲突未安装 ${mods.blocked} 项`
      detail += `，可能缺失的 Mod ${missing.length} 项` + (missing.length ? `：${missing.join('、')}` : '。')
    }
    if (mods.repository.length) warnings.push(`仅在 Mod 仓库中找到，游戏尚未安装：${mods.repository.join('、')}`)
    if (conflicts.length) warnings.push(`版本冲突　${conflicts.join('、')}`)
  }
  if (issueCount) summary += `，共 ${issueCount} 项问题。`
  return { summary, detail, issueCount, warnings }
}

export function filterDistributionFiles(files: DistributionFile[], action: DistributionFilter, search: string) {
  const term = search.trim().toLowerCase()
  return files.filter((item) => (action === 'all' || item.action === action || (action === 'notRecommended' && isNotRecommended(item))) &&
    (!term || [item.source, item.path, item.name, item.author, item.guid, item.destination, item.reason, item.installReason,
      item.installGame, item.conversionError, item.version, item.upgradeFrom, item.choiceLabel, item.installWarning,
      ...distributionVersionWarnings(item), ...(item.refs?.map(ref => ref.guid) ?? [])]
      .join(' ').toLowerCase().includes(term)))
}
