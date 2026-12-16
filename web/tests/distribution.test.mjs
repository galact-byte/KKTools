import assert from 'node:assert/strict'
import { test } from 'node:test'
import { backend, waitTask } from '../src/lib/bridge.ts'
import {
  canInstallDistribution, distributionConfirmation, distributionCounts, distributionDropPath,
  distributionLocations, distributionNotice, distributionRowKey, distributionSize, dualTargetIssue, filterDistributionFiles,
  needsOverwriteConfirmation, overwriteConfirmation, sameConversions, toggleConversion,
} from '../src/lib/distribution.ts'

const source = 'D:/Packages/夏日.7z'
const targetRoot = 'C:/Games/KK'
const files = [
  { action: 'copy', path: 'card.png', author: 'Alice', destination: 'C:/Games/KK/UserData/chara/female/card (2).png' },
  { action: 'duplicate', path: 'top.zipmod', guid: 'Test.Top', installReason: '内容相同' },
  { action: 'skip', path: 'heels.txt', reason: '鞋跟配置冲突' },
  { action: 'skip', path: 'overlay.png', reason: '贴图已匹配', duplicate: true },
]
const report = { targetRoot, game: 'KK', planHash: 'preview-hash', installCount: 1, installBytes: 1536,
  overwriteMode: 'keep', overwriteCount: 0, files }
const reviewed = { source, report }

test('unmapped properties leave the missing Mod count and warnings unchanged', () => {
  const missing = Array.from({ length: 8 }, (_, i) => 'mod-' + i)
  const card = { kind: 'character', action: 'copy', missing,
    refs: Array.from({ length: 4 }, () => ({ propertyState: 'unknown' })),
    modSummary: { total: 11, installing: 1, installed: 2, repository: [], blocked: 0, unmatchedItems: [] } }
  const info = distributionNotice(card)
  assert.equal(info.summary, '可安装，检测到 8 项 Mod 缺失，共 8 项问题。')
  assert.equal(info.issueCount, 8)
  assert.equal(info.detail, '检测到该卡引用 11 项 Mod，随本次配布一同安装 1 项，游戏已安装 2 项，可能缺失的 Mod 8 项：' + missing.join('、'))
  assert.deepEqual(info.warnings, [])
  const ok = distributionNotice({ ...card, missing: [], modSummary: { ...card.modSummary, total: 3 } })
  assert.equal(ok.issueCount, 0)
  assert.deepEqual(ok.warnings, [])
  assert.equal(ok.summary, '可安装')
  assert.match(ok.detail, /可能缺失的 Mod 0 项。$/)
})

test('conflicts and warehouse-only mods are separate from missing, and skipping retains the reason', () => {
  const info = distributionNotice({ action: 'skip', installReason: '卡片有误', errors: ['解析失败'], textureErrors: ['解析失败'],
    refs: [{ propertyState: 'unknown' }, { propertyState: 'conflict' }], conflicts: ['A'], missing: [],
    modSummary: { total: 2, installing: 0, installed: 0, repository: ['B'], blocked: 1, unmatchedItems: [] } })
  assert.equal(info.summary, '卡片有误，共 4 项问题。')
  assert.match(info.detail, /仅仓库有 1 项，因冲突未安装 1 项，可能缺失的 Mod 0 项。/)
  assert.equal(info.warnings.length, 4)
  assert.ok(info.warnings.includes('1 条物品属性与类别不匹配。'))
})

test('a drop waits for the matching native path, ignoring unrelated events', async () => {
  const target = new EventTarget()
  const event = { dataTransfer: { files: [{ name: '夏日.7z' }] } }
  const path = distributionDropPath(event, new AbortController().signal, target)
  assert.ok(event.kkDistributionDropId)
  for (const [id, value] of [['old', 'other'], [event.kkDistributionDropId, source]]) {
    target.dispatchEvent(new CustomEvent('kk-distribution-drop', { detail: { id, path: value } }))
  }
  assert.equal(await path, source)
})

test('drops reject extra files, missing paths and stale requests', async () => {
  const target = new EventTarget()
  const controller = new AbortController()
  const drop = (event) => distributionDropPath(event, controller.signal, target)
  await assert.rejects(drop({ dataTransfer: { files: [{}, {}] } }), /一次拖入一个/)
  await assert.rejects(drop({ dataTransfer: { files: [] } }), /选择文件夹/)
  const event = { dataTransfer: { files: [{ name: 'demo' }] } }
  const missing = drop(event)
  target.dispatchEvent(new CustomEvent('kk-distribution-drop', { detail: { id: event.kkDistributionDropId, path: '' } }))
  await assert.rejects(missing, /选择文件/)
  const late = drop(event)
  controller.abort()
  await assert.rejects(late, /选择文件夹/)
})

test('installation requires the exact source, target and game used for preview', () => {
  assert.equal(canInstallDistribution(reviewed, source, 'KK', targetRoot), true)
  assert.equal(canInstallDistribution(reviewed, '  ' + source, 'KK', 'c:\\games\\kk\\'), true)
  assert.equal(canInstallDistribution(reviewed, source + '.001', 'KK', targetRoot), false)
  assert.equal(canInstallDistribution(reviewed, source, 'KKS', targetRoot), false)
  assert.equal(canInstallDistribution(reviewed, source, 'KK', targetRoot + 'S'), false)
  assert.equal(canInstallDistribution(reviewed, source, 'KK', ''), false)
  assert.equal(canInstallDistribution(null, source, 'KK', targetRoot), false)
})

test('empty, duplicate-only and incomplete previews never enable installation', () => {
  for (const patch of [
    { planHash: '' }, { targetRoot: '' }, { files: [], installCount: 0 }, { installCount: 2 },
    { files: files.slice(1), installCount: 0 }, { files: [{ action: 'copy', destination: '' }] },
  ]) {
    const input = { source, report: { ...report, ...patch } }
    assert.equal(canInstallDistribution(input, source, 'KK', targetRoot), false)
  }
})

test('dual mode requires two distinct configured roots and checks the preview against both', () => {
  const roots = { KK: targetRoot, KKS: 'C:/Games/KKS' }
  assert.ok(dualTargetIssue({ KK: targetRoot }))
  assert.ok(dualTargetIssue({ KK: ' ', KKS: roots.KKS }))
  assert.ok(dualTargetIssue({ KK: targetRoot, KKS: targetRoot + '/KKS' }))
  assert.ok(dualTargetIssue({ KK: targetRoot, KKS: 'c:\\games\\KK\\' }))
  assert.equal(dualTargetIssue(roots), '')
  const card = { ...files[0], installGame: 'KK' }
  const dual = { ...report, targetRoot: '', targetRoots: roots, game: 'BOTH', files: [card] }
  const valid = (target, patch = {}) =>
    canInstallDistribution({ source, report: { ...dual, ...patch } }, source, 'BOTH', target)
  assert.equal(valid({ KK: 'C:\\games\\kk\\', KKS: roots.KKS }), true)
  assert.equal(valid(targetRoot), false)
  assert.equal(valid({ ...roots, KKS: roots.KK }), false)
  assert.equal(valid({ ...roots, KKS: 'C:/other' }), false)
  assert.equal(valid(roots, { targetRoots: { KKS: roots.KKS } }), false)
  assert.equal(valid(roots, { files: [{ ...card, installGame: 'KKS' }] }), false)
  assert.equal(valid(roots, { files: [{ ...card, destination: roots.KKS + '/card.png' }] }), false)
  assert.equal(valid(roots, { files: [files[0]] }), false)
  assert.equal(canInstallDistribution(reviewed, source, 'KK', roots), true)
})

test('only the last reviewed conversion selection can be confirmed, independent of order', () => {
  const selected = toggleConversion([], 'card A')
  const both = toggleConversion(selected, 'card B')
  assert.deepEqual(selected, ['card A'])
  assert.deepEqual(toggleConversion(both, 'card A'), ['card B'])
  assert.deepEqual(both, ['card A', 'card B'])
  assert.equal(sameConversions(both, ['card B', 'card A']), true)
  assert.equal(sameConversions(both, ['card A', 'card A']), false)
  assert.equal(sameConversions(['card B', 'card B'], both), false)
  const update = { source, report: { ...report, conversions: selected } }
  assert.equal(canInstallDistribution(reviewed, source, 'KK', targetRoot, 'keep', selected), false)
  assert.equal(canInstallDistribution(update, source, 'KK', targetRoot, 'keep', selected), true)
  assert.equal(canInstallDistribution(update, source, 'KK', targetRoot, 'keep', []), false)
  assert.equal(canInstallDistribution(update, source, 'KK', targetRoot, 'keep', both), false)
})

test('a single-game conversion keeps its row while dual copies and target games have distinct keys', () => {
  const row = { source, path: 'card.png', game: 'KKS', installGame: 'KK', conversionId: 'A', conversionTarget: 'KK' }
  const copy = { ...row, game: 'KK', convertedFrom: 'KKS' }
  assert.equal(distributionRowKey(row), distributionRowKey(copy))
  const native = { ...row, installGame: 'KKS' }
  const extra = { ...copy, conversionId: undefined, conversionTarget: undefined }
  const plain = { ...row, conversionId: undefined, conversionTarget: undefined }
  const keys = [native, extra, plain, { ...plain, installGame: 'KKS' }].map(distributionRowKey)
  assert.equal(new Set(keys).size, keys.length)
  const failed = { ...row, action: 'skip', conversionError: '无法转换该卡' }
  assert.deepEqual(filterDistributionFiles([failed], 'skip', '无法转换'), [failed])
})

test('dual confirmation and results show each install and backup path, including filtered-out copies', () => {
  const roots = { KKS: 'D:/Games/KKS', KK: targetRoot }
  const backups = { KK: targetRoot + '/.kktools-backups/1', KKS: roots.KKS + '/.kktools-backups/1' }
  const native = { ...files[0], installGame: 'KK' }
  const copy = { ...native, installGame: 'KKS', action: 'overwrite', destination: roots.KKS + '/card-KKTools自动转换.png' }
  const dual = { ...report, targetRoot: '', game: 'BOTH', targetRoots: roots, conversions: ['A'],
    files: [native, copy], overwriteMode: 'ask', overwriteCount: 1, installCount: 2 }
  assert.deepEqual(filterDistributionFiles(dual.files, 'copy', ''), [native])
  assert.equal(canInstallDistribution({ source, report: dual }, source, 'BOTH', roots, 'ask', ['A']), true)
  const confirmation = distributionConfirmation({ source, report: dual })
  assert.ok(confirmation.includes('KK · ' + roots.KK) && confirmation.includes('KKS · ' + roots.KKS))
  assert.match(confirmation, /原名-KKTools自动转换\.png.*Mod 兼容性/)
  assert.match(confirmation, /新增 1 项，覆盖 1 项/)
  assert.ok(overwriteConfirmation(dual).includes(copy.destination))
  assert.deepEqual(distributionLocations('', backups), ['KK · ' + backups.KK, 'KKS · ' + backups.KKS])
  assert.deepEqual(distributionLocations('', { KKS: backups.KKS }), ['KKS · ' + backups.KKS])
  assert.deepEqual(distributionLocations(backups.KK), [backups.KK])
  assert.deepEqual(distributionLocations(), [])
})

test('filtering the list never changes which files the confirmation covers', () => {
  assert.deepEqual(filterDistributionFiles(files, 'all', ' ALICE '), [files[0]])
  assert.deepEqual(filterDistributionFiles(files, 'copy', 'card (2)'), [files[0]])
  assert.deepEqual(filterDistributionFiles(files, 'duplicate', 'test.top'), [files[1]])
  assert.deepEqual(filterDistributionFiles(files, 'skip', '鞋跟'), [files[2]])
  assert.deepEqual(filterDistributionFiles(files, 'copy', '贴图'), [])
  assert.deepEqual(distributionCounts(files), { all: 4, copy: 1, overwrite: 0, duplicate: 1, skip: 2 })
  const message = distributionConfirmation(reviewed)
  assert.ok(message.includes(source) && message.includes(targetRoot) && message.includes('KK'))
  assert.match(message, /复制 1 项.*1\.5 KiB.*重复 1 项.*跳过 2 项/)
  assert.match(message, /筛选.*所有.*安装/)
  assert.match(message, /关闭.*游戏.*启动器/)
  assert.match(message, /不覆盖/)
})

test('overwrite warnings follow the reviewed mode, count and complete destination list', () => {
  const replacements = ['a.png', 'b.png'].map((name) => ({ action: 'overwrite', destination: targetRoot + '/' + name }))
  const ask = { ...report, files: [...files, ...replacements], installCount: 3, overwriteCount: 2, overwriteMode: 'ask' }
  const valid = (mode, patch = {}) => canInstallDistribution(
    { source, report: { ...ask, ...patch } }, source, 'KK', targetRoot, mode,
  )
  assert.equal(valid('ask'), true)
  assert.equal(valid('silent'), false)
  assert.equal(valid('keep', { overwriteMode: 'keep' }), false)
  assert.equal(valid('ask', { overwriteCount: 0 }), false)
  assert.equal(valid('silent', { overwriteMode: 'silent' }), true)
  assert.equal(needsOverwriteConfirmation(ask), true)
  assert.equal(needsOverwriteConfirmation({ ...ask, overwriteMode: 'silent' }), false)
  assert.equal(needsOverwriteConfirmation({ ...report, overwriteMode: 'ask' }), false)
  assert.deepEqual(filterDistributionFiles(ask.files, 'overwrite', 'a.png'), [replacements[0]])
  const message = distributionConfirmation({ source, report: ask })
  assert.match(message, /新增 1 项，覆盖 2 项.*备份/)
  const warning = overwriteConfirmation(ask)
  assert.match(warning, /覆盖以下 2 个文件.*\.kktools-backups/)
  for (const item of replacements) assert.ok(warning.includes(item.destination))
  assert.ok(!warning.includes(files[0].destination))
})

test('the size estimate preserves zero and uses binary units', () => {
  assert.equal(distributionSize(0), '0 B')
  assert.equal(distributionSize(900), '900 B')
  assert.equal(distributionSize(1024 ** 2), '1 MiB')
  assert.equal(distributionSize(3.75 * 1024 ** 3), '3.8 GiB')
})

test('the bridge forwards the reviewed hash and releases both tasks on a stale plan', async (t) => {
  const calls = []
  const previous = globalThis.window
  t.after(() => {
    if (previous === undefined) delete globalThis.window
    else globalThis.window = previous
  })
  const start = (taskId) => (...args) => {
    calls.push([taskId, ...args])
    return { ok: true, data: { taskId } }
  }
  globalThis.window = { pywebview: { api: {
    start_distribution_preview: start('preview'),
    start_distribution_install: start('install'),
    poll_task: (id) => ({ ok: true, data: id === 'preview'
      ? { status: 'done', result: report } : { status: 'error', error: '请重新预览' } }),
    release_task: (id) => { calls.push(['release', id]); return { ok: true } },
  } } }
  const preview = await backend.startDistributionPreview(source, 'KK', 'keep')
  const plan = await waitTask(preview.data.taskId)
  const updated = await backend.startDistributionPreview(source, 'BOTH', 'keep', ['card-id'])
  await waitTask(updated.data.taskId)
  const install = await backend.startDistributionInstall(source, 'KK', plan.data.planHash, 'keep', false)
  const result = await waitTask(install.data.taskId)
  assert.deepEqual(result, { ok: false, error: '请重新预览' })
  assert.deepEqual(calls, [
    ['preview', source, 'KK', 'keep', []], ['release', 'preview'],
    ['preview', source, 'BOTH', 'keep', ['card-id']], ['release', 'preview'],
    ['install', source, 'KK', 'preview-hash', 'keep', false], ['release', 'install'],
  ])
})
