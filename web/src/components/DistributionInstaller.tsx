import { useEffect, useRef, useState, type DragEvent } from 'react'
import { createPortal } from 'react-dom'
import { AlertTriangle, CheckCircle2, ChevronRight, Eye, FileArchive, FolderInput, FolderOpen } from 'lucide-react'
import { backend, waitTask } from '../lib/bridge'
import { formatCardTypeBadge } from '../lib/cardDisplay'
import {
  canInstallDistribution, conversionHint, distributionConfirmation, distributionCounts, distributionDropPath,
  distributionLocations, distributionNotice, distributionRowKey, distributionSize, dualTargetIssue, filterDistributionFiles, installGames,
  needsOverwriteConfirmation, overwriteConfirmation, sameConversions, toggleConversion, type ReviewedDistribution,
} from '../lib/distribution'
import type { AppConfig } from '../types/kk'
import type {
  DistributionAction, DistributionFile, DistributionGame, DistributionInstallResult, DistributionPreview, OverwriteMode,
} from '../types/distribution'
import { ConfirmModal } from './ConfirmModal'

const actions = { all: '全部', copy: '安装', overwrite: '覆盖', duplicate: '重复', skip: '跳过' }
const colors = { copy: 'primary', overwrite: 'danger', duplicate: 'text-muted', skip: 'warning' }
const overwriteHints = {
  keep: '先预览安装位置，确认后再复制。保留源文件和已有文件。',
  ask: '覆盖前会列出要替换的文件，确认后备份并覆盖。',
  silent: '确认安装后会先备份，再替换标为「覆盖」的文件，不再单独提醒。',
}
const kinds: Record<string, string> = { mod: 'Mod', png: 'PNG', jpg: '图片', txt: '文本', unknown: '未识别' }

export function DistributionInstaller({ config, onBusyChange }: {
  config: AppConfig
  onBusyChange?: (busy: boolean) => void
}) {
  const [game, setGame] = useState<DistributionGame>(!config.kk_game_dir && config.kks_game_dir ? 'KKS' : 'KK')
  const [path, setPath] = useState('')
  const [conversions, setConversions] = useState<string[]>([])
  const [preview, setPreview] = useState<ReviewedDistribution | null>(null)
  const [result, setResult] = useState<DistributionInstallResult | null>(null)
  const [progress, setProgress] = useState<{ message: string; percent: number } | null>(null)
  const [error, setError] = useState('')
  const [mode, setMode] = useState<OverwriteMode>('keep')
  const [confirming, setConfirming] = useState<'install' | 'overwrite' | null>(null)
  const [dragging, setDragging] = useState(false)
  const pendingDrop = useRef<AbortController | null>(null)
  const locked = useRef(false)
  const roots = { KK: config.kk_game_dir.trim(), KKS: config.kks_game_dir.trim() }
  const dualIssue = dualTargetIssue(roots)
  const ready = game === 'BOTH' ? !dualIssue : !!roots[game]
  const canInstall = !progress && !error && canInstallDistribution(preview, path, game, roots, mode, conversions)
  const compact = !!(preview || result || progress)

  useEffect(() => {
    const preventNavigation = (event: globalThis.DragEvent) => {
      if (event.dataTransfer?.types.includes('Files')) event.preventDefault()
    }
    window.addEventListener('dragover', preventNavigation)
    window.addEventListener('drop', preventNavigation)
    return () => {
      pendingDrop.current?.abort()
      window.removeEventListener('dragover', preventNavigation)
      window.removeEventListener('drop', preventNavigation)
    }
  }, [])

  function reset() {
    pendingDrop.current?.abort()
    pendingDrop.current = null
    setDragging(false)
    setConversions([])
    setPreview(null)
    setResult(null)
    setError('')
    setConfirming(null)
  }

  async function choose(directory: boolean) {
    pendingDrop.current?.abort()
    const res = directory
      ? await backend.pickDirectory('选择配布包文件夹')
      : await backend.pickAnyFiles('选择配布包文件', false)
    if (!res.ok) return setError(res.error || '无法选择配布包')
    const value = Array.isArray(res.data) ? res.data[0] : res.data
    if (value) {
      reset()
      setPath(value)
    }
  }

  async function drop(event: DragEvent<HTMLButtonElement>) {
    event.preventDefault()
    setDragging(false)
    if (locked.current || confirming) return
    reset()
    setPath('')
    const request = new AbortController()
    pendingDrop.current = request
    try {
      const value = await distributionDropPath(event.nativeEvent, request.signal)
      if (request.signal.aborted) return
      setPath(value)
      if (ready) void run(false, value, [])
    } catch (err) {
      if (!request.signal.aborted) setError(err instanceof Error ? err.message : String(err))
    } finally {
      if (pendingDrop.current === request) pendingDrop.current = null
    }
  }

  async function run(install: boolean, source = path.trim(), selected = conversions) {
    if (locked.current || !source || !ready || (install && !canInstall)) return
    locked.current = true
    onBusyChange?.(true)
    // Keep the file list mounted while recalculating so search, filters and expanded rows survive.
    if (install) reset()
    else {
      setConversions(selected)
      setConfirming(null)
      setError('')
      setResult(null)
    }
    setProgress({ message: install ? '正在核对并复制文件…' : '正在读取配布包…', percent: 0 })
    try {
      const start = install && preview
        ? await backend.startDistributionInstall(source, game, preview.report.planHash, mode, confirming === 'overwrite')
        : await backend.startDistributionPreview(source, game, mode, selected)
      if (!start.ok || !start.data) throw new Error(start.error || '未能启动任务')
      const done = await waitTask<DistributionPreview | DistributionInstallResult>(
        start.data.taskId, ({ message, percent }) => setProgress({ message, percent }),
      )
      if (!done.ok || !done.data) throw new Error(done.error || '任务结果已失效，请重新预览')
      if ('files' in done.data) {
        setPreview({ source, report: done.data })
        if (!sameConversions(selected, done.data.conversions)) {
          setConversions(done.data.conversions ?? [])
          setError('可转换的卡片已变化，请核对选择并重新预览。')
        }
      } else setResult(done.data)
    } catch (err) {
      setError((install ? '安装未完成。' : '') + (err instanceof Error ? err.message : String(err)))
    } finally {
      locked.current = false
      setProgress(null)
      onBusyChange?.(false)
    }
  }

  return (
    <section className="kk-surface flex min-w-0 flex-col gap-3 p-5 text-[13px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex-auto">
          <h2 className="text-[14px] font-semibold text-[var(--text-strong)]">配布包智能安装</h2>
          <p className="mt-1 text-[12px] text-[var(--text-muted)]">{overwriteHints[mode]}</p>
        </div>
        <label className="flex items-center gap-2 whitespace-nowrap text-[12px] text-[var(--text-muted)]">
          目标游戏
          <select className="kk-input h-9 w-auto text-[13px]" value={game} disabled={!!progress}
            onChange={(e) => { reset(); setGame(e.target.value as DistributionGame) }}>
            <option value="KK">恋活 (KK)</option>
            <option value="KKS">恋活2 (KKS)</option>
            <option value="BOTH" disabled={!!dualIssue}>KK/KK2</option>
          </select>
        </label>
        <label className="flex items-center gap-2 whitespace-nowrap text-[12px] text-[var(--text-muted)]">
          覆盖安装
          <select className="kk-input h-9 w-auto text-[13px]" value={mode} disabled={!!progress}
            onChange={(e) => { reset(); setMode(e.target.value as OverwriteMode) }}>
            <option value="keep">不覆盖</option>
            <option value="ask">覆盖时提醒</option>
            <option value="silent">静默覆盖</option>
          </select>
        </label>
      </div>
      <div className="kk-surface-alt flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2.5 text-[12px]">
        <span className="text-[var(--text-muted)]">游戏根目录 · 来自「外观与设置」</span>
        {game === 'BOTH' ? installGames.map((key) => (
          <span key={key} className="break-all text-[var(--text-strong)]"><b>{key}</b> · {roots[key] || '未设置'}</span>
        )) : ready
          ? <span className="break-all text-[var(--text-strong)]">{roots[game]}</span>
          : <span role="status" className="text-[var(--warning)]">请先设置 {game} 游戏根目录，再预览配布包。</span>}
        {dualIssue && <span className="basis-full text-[var(--text-muted)]">{dualIssue}</span>}
      </div>
      <button type="button" disabled={!!progress || !!confirming} onClick={() => void choose(false)}
        onDragOver={(event) => {
          event.preventDefault()
          if (!event.dataTransfer.types.includes('Files') || locked.current) return
          event.dataTransfer.dropEffect = 'copy'
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => void drop(event)}
        className={`flex w-full cursor-pointer items-center justify-center gap-2 rounded-[var(--radius-md)] border-2 border-dashed px-4
          transition-colors focus-visible:outline-2 focus-visible:outline-[var(--primary)] disabled:cursor-wait disabled:opacity-60
          ${compact ? 'min-h-11 flex-wrap py-2' : 'min-h-[clamp(160px,24vh,240px)] flex-col py-5'}
          ${dragging ? 'border-[var(--primary)] bg-[var(--primary-soft)]' :
            'border-[var(--primary-border)] bg-[var(--surface-alt)] hover:border-[var(--primary)] hover:bg-[var(--primary-soft)]'}`}>
        <span className={`pointer-events-none flex items-center justify-center text-[var(--primary)] ${compact ? '' : 'mb-1 size-12 rounded-full bg-[var(--primary-soft)]'}`}>
          <FolderInput size={compact ? 17 : 25} />
        </span>
        <span className={`pointer-events-none font-semibold text-[var(--text-strong)] ${compact ? 'text-[12px]' : 'text-[15px]'}`}>
          {progress ? '正在处理配布包…' : dragging ? '松开以读取配布包' : '将配布包或文件夹拖到这里'}
        </span>
        {!compact && <span className="pointer-events-none text-[12px] text-[var(--text-muted)]">
          {ready ? '拖入后自动预览，确认安装后才会复制文件。' : '拖入后会填入路径，请先设置游戏根目录再预览。'}分卷压缩包请拖入首卷。
        </span>}
      </button>
      <fieldset disabled={!!progress} className="flex min-w-0 flex-wrap items-center gap-2">
        <input value={path} className="kk-input h-9 min-w-0 flex-[1_1_220px] text-[12.5px]"
          aria-label="配布包路径" placeholder="输入配布包文件或文件夹的路径"
          onChange={(e) => { reset(); setPath(e.target.value) }} />
        <button type="button" className="kk-btn h-9" onClick={() => void choose(true)}>
          <FolderOpen size={14} />选择文件夹
        </button>
        <button type="button" className="kk-btn h-9" onClick={() => void choose(false)}>
          <FileArchive size={14} />选择文件
        </button>
        <button type="button" className={`kk-btn h-9 ${canInstall ? '' : 'kk-btn-primary'}`}
          disabled={!ready || !path.trim()} onClick={() => void run(false, path.trim(), error ? [] : conversions)}>
          <Eye size={14} />{preview || result ? '重新预览' : '只读预览'}
        </button>
      </fieldset>

      {progress && !preview && (
        <div role="status" className="flex flex-col gap-2 text-[12px]">
          <div className="flex justify-between gap-3">
            <span className="break-all">{progress.message}</span>
            <span className="font-mono-num text-[var(--primary)]">{progress.percent}%</span>
          </div>
          <div className="kk-progress-bar"><div className="kk-progress-fill" style={{ width: `${progress.percent}%` }} /></div>
        </div>
      )}
      {error && <p role="alert" className="break-all text-[var(--danger)]">{error}</p>}
      {result && (
        <div role="status" className="kk-surface-alt flex items-start gap-2 p-3">
          <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-[var(--success)]" />
          <div className="min-w-0">
            <p className="font-semibold text-[var(--text-strong)]">安装完成 · 新增 {result.copied - (result.overwritten ?? 0)} 项 · 覆盖 {result.overwritten ?? 0} 项 · 重复 {result.duplicates} 项 · 跳过 {result.skipped} 项</p>
            {distributionLocations(result.targetRoot, result.targetRoots).map((line) => (
              <p key={line} className="mt-1 break-all text-[12px] text-[var(--text-muted)]">{line}</p>
            ))}
            {distributionLocations(result.backupRoot, result.backupRoots).map((line) => (
              <p key={line} className="mt-1 break-all text-[12px]">备份位置　{line}</p>
            ))}
          </div>
        </div>
      )}
      {preview && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
            <div>
              <h3 className="font-semibold text-[var(--text-strong)]">
                安装清单 · {preview.report.files.length} 项 · {distributionSize(preview.report.totalBytes)}
              </h3>
              <p role="status" className="mt-1 text-[12px] text-[var(--text-muted)]">
                {progress ? `正在更新清单… ${progress.percent}%` : error ? '清单待更新，请重新预览。' :
                  canInstall ? `预计写入 ${distributionSize(preview.report.installBytes)}` :
                  preview.report.installCount ? '请核对游戏目录并重新预览。' : '没有需要安装的文件。'}
              </p>
            </div>
            <button type="button" className="kk-btn kk-btn-primary" disabled={!canInstall} onClick={() => setConfirming('install')}>
              <FolderInput size={14} />安装 {preview.report.installCount} 项
            </button>
          </div>
          <PreviewFiles report={preview.report} conversions={conversions} busy={!!progress || !!confirming}
            onToggle={(id) => void run(false, path.trim(), toggleConversion(conversions, id))} />
        </>
      )}
      {/* The animated tab is a transformed containing block, often taller than the window. */}
      {confirming && preview && canInstall && createPortal(
        <ConfirmModal key={confirming} dialog={confirming === 'overwrite' ? {
          title: '确认覆盖已有文件', confirmLabel: '确认覆盖并安装', cancelLabel: '返回清单', danger: true,
          message: overwriteConfirmation(preview.report), onConfirm: () => void run(true),
        } : {
          title: '确认安装配布包', confirmLabel: '确认安装',
          message: distributionConfirmation(preview),
          onConfirm: () => needsOverwriteConfirmation(preview.report) ? setConfirming('overwrite') : void run(true),
        }} onClose={() => setConfirming(null)} />,
        document.body,
      )}
    </section>
  )
}

interface ConversionControls {
  conversions: string[]
  busy: boolean
  onToggle: (id: string) => void
}

function PreviewFiles({ report, ...controls }: ConversionControls & { report: DistributionPreview }) {
  const [action, setAction] = useState<DistributionAction | 'all'>('all')
  const [search, setSearch] = useState('')
  const [limit, setLimit] = useState(50)
  const counts = distributionCounts(report.files)
  const files = filterDistributionFiles(report.files, action, search)
  const dual = report.game === 'BOTH'
  return (
    <>
      {installGames.map((game) => {
        const plugin = report.stilettos?.[game] ?? (game === report.game ? report.stiletto : undefined)
        if (!plugin || !report.files.some((item) => item.stiletto && (item.installGame ?? report.game) === game)) return null
        return (
          <p key={game} className="text-[12px] text-[var(--text-muted)]">
            {dual && `${game} · `}高跟鞋插件 Stiletto · {plugin.status} {plugin.version}
          </p>
        )
      })}
      {report.files.some((item) => item.conversionId && item.conversionTarget) &&
        <p className="text-[12px] text-[var(--text-muted)]">{conversionHint}</p>}
      {report.issues.length > 0 && (
        <div role="status" className="max-h-28 space-y-1 overflow-y-auto rounded-[var(--radius-sm)] bg-[var(--warning-soft)] p-3 text-[12px] text-[var(--warning)]">
          {report.issues.map((issue, i) => (
            <p className="flex items-start gap-2 break-all" key={i}><AlertTriangle size={13} className="mt-0.5 shrink-0" />{issue}</p>
          ))}
        </div>
      )}
      {report.files.length > 0 && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {(Object.keys(actions) as Array<keyof typeof actions>).map((key) => (
              <button type="button" key={key} aria-pressed={key === action}
                className={`kk-btn h-8 rounded-full px-3 text-[12px] ${key === action ? 'kk-btn-primary' : ''}`}
                onClick={() => { setAction(key); setLimit(50) }}>
                {actions[key]} {counts[key]}
              </button>
            ))}
            <input type="search" className="kk-input ml-auto h-8 w-56 text-[12px]" value={search}
              aria-label="搜索安装清单" placeholder="文件名 / 作者 / GUID"
              onChange={(e) => { setSearch(e.target.value); setLimit(50) }} />
          </div>
          <div className="kk-surface-alt divide-y divide-[var(--border)] px-3 text-[12px]">
            {!files.length && <p className="py-4 text-center text-[var(--text-muted)]">没有符合条件的文件</p>}
            {files.slice(0, limit).map((item) => (
              <FileRow key={distributionRowKey(item)} item={item} dual={dual} {...controls} />
            ))}
            {files.length > limit && (
              <button type="button" className="kk-btn kk-btn-ghost my-1 w-full" onClick={() => setLimit(limit + 50)}>
                显示更多（{limit} / {files.length}）
              </button>
            )}
          </div>
        </>
      )}
    </>
  )
}

function FileRow({ item, dual, conversions, busy, onToggle }: ConversionControls & { item: DistributionFile; dual: boolean }) {
  const { kind, game, action, conversionId, conversionTarget } = item
  const label = item.stiletto ? '鞋跟配置'
    : kind === 'character' || kind === 'coordinate' || kind === 'scene'
      ? formatCardTypeBadge(kind, game) : kinds[kind] || '其他'
  const { summary, detail, issueCount, warnings } = distributionNotice(item)
  return (
    <details className="group break-all py-2.5">
      <summary className="flex cursor-pointer list-none items-start gap-3">
        <span className="shrink-0 font-semibold" style={{ color: `var(--${colors[action]})` }}>{actions[action]}</span>
        <div className="min-w-0 flex-1 space-y-0.5">
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 font-medium text-[var(--text-strong)]">
            {dual && item.installGame && (
              <span className="rounded bg-[var(--primary-soft)] px-1.5 text-[var(--primary)]">目标 {item.installGame}</span>
            )}
            <span>{item.path}</span>
            <span className="font-normal text-[var(--text-muted)]">
              {label}{game && game !== '?' && ` · ${game}`}{item.convertedFrom && ' · 自动转换副本'}
            </span>
            {kind === 'character' && conversionId && conversionTarget && (
              <label className="inline-flex cursor-pointer items-center gap-1.5 text-[var(--primary)]"
                onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
                <input type="checkbox" className="h-3.5 w-3.5 accent-[var(--primary)]" checked={conversions.includes(conversionId)}
                  disabled={busy} onChange={() => onToggle(conversionId)} />
                创建 {conversionTarget} 自动转换副本并安装
              </label>
            )}
          </p>
          {item.destination && <p className="text-[var(--text-muted)]">→ {item.destination}</p>}
          {item.conversionError && <p className="text-[var(--danger)]">{item.conversionError}</p>}
          <p className={issueCount || action === 'skip' ? 'text-[var(--warning)]' : 'text-[var(--text-muted)]'}>
            {summary}
          </p>
        </div>
        <span className="font-mono-num shrink-0 text-[var(--text-muted)]">{distributionSize(item.bytes)}</span>
        <ChevronRight size={14} className="mt-0.5 shrink-0 text-[var(--text-muted)] group-open:rotate-90" />
      </summary>
      <div className="mt-2 ml-9 space-y-1 border-l-2 border-[var(--border)] pl-3 text-[var(--text-muted)]">
        <p>来源　{item.source}</p>
        {item.name && <p>名称　{item.name}{item.version && ` · ${item.version}`}</p>}
        {item.author && <p>作者　{item.author}</p>}
        {item.guid && <p>GUID　{item.guid}</p>}
        {!!item.shaders?.length && <p>{kind === 'mod' ? '提供的着色器' : '引用的着色器'}　{item.shaders.join('、')}</p>}
        {detail && <p className={item.missing?.length ? 'text-[var(--warning)]' : undefined}>{detail}</p>}
        {warnings.map((msg, i) => <p key={i} className="text-[var(--warning)]">{msg}</p>)}
        {item.reason && (item.convertedFrom || (item.installReason && item.reason !== item.installReason)) && <p>{item.reason}</p>}
        {item.referencedBy?.map((ref, i) => (
          <p key={i}>{ref.card} · {ref.references} 处引用{ref.slot !== undefined && ` · ${ref.guid} · Slot ${ref.slot}`}</p>
        ))}
        {item.matches?.map((match, i) => (
          <p key={i}>{match.card} · {match.plugin} · {match.id} · {match.match === 'bytes' ? '字节相同' : '像素相同'}</p>
        ))}
        {!!item.unmatchedCards?.length && <p>贴图未匹配　{item.unmatchedCards.join('、')}</p>}
        {!!item.unknownCards?.length && <p>贴图待核对　{item.unknownCards.join('、')}</p>}
        {Object.entries(item.textureCounts || {}).map(([plugin, count]) => <p key={plugin}>{plugin} · {count} 个内嵌贴图</p>)}
        {!!item.refs?.length && (
          <details>
            <summary className="cursor-pointer">换装引用 · {item.refs.length} 处</summary>
            {item.refs.map((ref, i) => <p key={i}>{ref.guid} · {ref.property} · {ref.category}/{ref.slot}</p>)}
          </details>
        )}
      </div>
    </details>
  )
}
