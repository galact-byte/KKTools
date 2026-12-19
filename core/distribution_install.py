"""按同一份已确认的清单安装到 KK、KKS 或两个独立实例。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from core import card_convert, distributions, kk_card, resource_index, settings, write_guard
from core.inventory import additional_dirs, check_cancel, digest_file, fingerprint, inspect_stiletto, linked, overlaps, walk
from core.mod_index import MOD_SUFFIXES, read_manifest_with_games
from core.mod_versions import select_latest, version_key, warn_removed_items


_INSTALL = threading.Lock()
_WRITES = ('copy', 'overwrite')
_BACKUPS = '.kktools-backups'
_UAR_WARNING = 'UAR数据存在问题，可能会导致游戏崩溃，请谨慎安装。'
_CONVERT_SUFFIX = '-KKTools自动转换'
_FOLDERS = {
    'character': ('UserData/chara/female', 'UserData/chara/male'),
    'coordinate': ('UserData/coordinate',),
    'scene': ('UserData/studio/scene',),
    'txt': ('BepInEx/config/Stiletto/Heels', 'BepInEx/Stiletto'),
    'mod': ('mods/KKTools',),
}


def _plain(path: Path) -> Path:
    """先检查每一层，再解析绝对路径，避免跟随联接或符号链接。"""
    for parent in (*reversed(path.parents), path):
        if os.path.lexists(parent) and linked(parent.lstat()):
            raise ValueError(f'不允许链接或重解析点 {parent}')
    return path.resolve()


def _target(source, game):
    if game not in ('KK', 'KKS'):
        raise ValueError('请明确选择 KK 或 KKS')
    value = str(settings.load().get(game.lower() + '_game_dir') or '').strip()
    if not value or not Path(value).is_absolute() or not Path(value).is_dir():
        raise ValueError(f'请先在设置中选择有效的 {game} 游戏目录')
    root = _plain(Path(value))
    if source is not None and overlaps(root, source):
        raise ValueError('配布包所在位置不能与游戏目录重叠')
    write_guard.ensure_writable(root)
    return root


def _id(path):
    st = path.stat()
    return st.st_dev, st.st_ino


def _mod_eligible(row, game):
    if row.get('error') or not row.get('guid') or row.get('supersededBy'):
        return False
    games = {resource_index.game_code(s) for s in row['games']}
    if games and game not in games:
        return False
    links = row['referencedBy']
    return not links or any(ref['game'] == game and ref.get('selected', True) for ref in links)


def _mod_files(root, source, event):
    """游戏 mods 和 Sideloader 额外目录都参与依赖和冲突核对，额外目录只读。"""
    files = {}
    _plain(root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg')
    for directory in [root / 'mods', *map(Path, additional_dirs(root))]:
        directory = _plain(directory)
        if overlaps(source, directory) or root.is_relative_to(directory):
            raise ValueError('Sideloader 扫描范围与配布包或暂存区重叠')
        if not directory.is_dir():
            continue
        for path, st in walk(directory, event, skip_links=True):
            if path.suffix.lower() in MOD_SUFFIXES:
                files[path] = fingerprint(path, st)
    return files


def _visible_mods(files, candidates, game, event):
    """按目标游戏读取已安装 GUID。仅为待写入的同 GUID 文件求哈希。"""
    found = defaultdict(dict)
    installed = set()
    for path, stamp in files.items():
        check_cancel(event)
        entry = read_manifest_with_games(path)
        if entry:
            meta, games = entry
            if not games or game in map(resource_index.game_code, games):
                installed.add(meta.guid)
            # 保持原有覆盖保护，即使清单标了其他游戏也不能绕过同 GUID 冲突。
            if meta.guid in candidates:
                found[meta.guid][path] = digest_file(path, event)
        if stamp != fingerprint(path):
            raise ValueError(f'核验时已有 Mod 发生变化 {path}')
    return found, installed


def _repository_guids(wanted, game, visible_files, event):
    """独立仓库中找到的资源可供补装，不代表当前游戏能直接加载。"""
    found = set()
    if not wanted:
        return found
    for directory in settings.load().get('mod_dirs') or []:
        if not directory or not Path(directory).is_dir():
            continue
        root = distributions._source_path(directory)
        if root is None:
            continue
        for path, _ in walk(root, event, skip_links=True):
            if path in visible_files or path.suffix.lower() not in MOD_SUFFIXES:
                continue
            entry = read_manifest_with_games(path)
            if not entry:
                continue
            meta, games = entry
            if meta.guid in wanted and (not games or game in map(resource_index.game_code, games)):
                found.add(meta.guid)
                if found == wanted:
                    return found
    return found


def _card_dependencies(cards, copies, installed, conflicts, game, mod_files, event):
    """每张卡按 GUID 去重，按目标游戏现场和最终安装动作归类。"""
    writing = {r['guid'] for r in copies if r['kind'] == 'mod'}
    wanted = {ref['guid'] for card in cards for ref in card['refs']}
    warehouse = _repository_guids(wanted - writing - installed - conflicts.keys(), game, mod_files, event)
    for card in cards:
        check_cancel(event)
        guids = dict.fromkeys(ref['guid'] for ref in card['refs'])
        pending = guids.keys() & writing
        present = (guids.keys() & installed) - pending
        blocked = guids.keys() & conflicts.keys()
        issues = set(card['conflicts']) | blocked
        unresolved = guids.keys() - pending - present - warehouse - blocked
        card['missing'] = [g for g in guids if g in unresolved]
        card['conflicts'] = [g for g in guids if g in issues]
        card['modSummary'] = {
            'total': len(guids), 'installing': len(pending), 'installed': len(present),
            'repository': [g for g in guids if g in warehouse],
            'blocked': len(blocked - present - pending),
        }


def _protected(root, game):
    """覆盖和备份均不得进入其他游戏或额外资源目录。"""
    cfg = settings.load()
    other = cfg.get('kks_game_dir' if game == 'KK' else 'kk_game_dir')
    dirs = [*additional_dirs(root), *cfg.get('mod_dirs', [])]
    if other:
        dirs.extend([other, *additional_dirs(Path(other))])
    return [Path(p).resolve() for p in dirs if p]


def _backup_parent(root, protected):
    parent = root / _BACKUPS
    write_guard.ensure_writable(parent)
    if any(overlaps(parent, directory) for directory in protected) or (parent.exists() and not parent.is_dir()):
        raise ValueError('备份目录不可用或与游戏、Mod 扫描范围重叠')
    return parent


def _replaceable(dest, protected):
    """仅允许替换受管位置内的普通单链接文件。"""
    if _plain(dest).name != dest.name or not dest.is_file() or dest.stat().st_nlink != 1:
        return False
    if any(dest.is_relative_to(folder) for folder in protected):
        return False
    write_guard.ensure_writable(dest)
    return True


def _replacement(dest, row, game, protected, event):
    """核验同位置的同类卡片或 Stiletto 配置。"""
    if not _replaceable(dest, protected):
        return None
    stamp = fingerprint(dest)
    existing = distributions._group(dest.parent, [(dest.name, dest)], game, event)
    if stamp != fingerprint(dest):
        raise ValueError('安装目标已变化，请重新预览')
    if not existing:
        return None
    old, = existing
    if (old['kind'] != row['kind'] or old['sha256'] == row['sha256']
            or 'broken' in (old.get('state'), row.get('state'))):
        return None
    if row['kind'] == 'txt':
        if not old['_shoe']:
            return None
    elif old['game'] != game or row['game'] != game or old['target'] != row['target']:
        # 目标目录可来自用户选择，不能据此认定两张卡的原始游戏相同。
        return None
    return stamp, old['sha256']


def _filename(row):
    name = Path(distributions._member_name(row['path'])).name
    if row.get('convertedFrom'):
        return f'{Path(name).stem}{_CONVERT_SUFFIX}.png'
    return name


def _route(row, game, conflicts):
    kind = row['kind']
    folder = row['target']
    if row.get('fileError'):
        return '', row['fileError']
    if kind == 'mod':
        if row.get('supersededBy'):
            return '', f"同 GUID 已选择较新版本 {row['supersededBy']}"
        if not _mod_eligible(row, game):
            if row.get('error'):
                return '', row['error']
            if row['games'] and game not in {resource_index.game_code(g) for g in row['games']}:
                return '', f"指定的目标游戏为 {'、'.join(row['games'])}，未匹配所选 {game}"
            if any(r['game'] == game and r.get('selected') is False for r in row['referencedBy']):
                return '', '仅未勾选的卡片引用该 Mod'
            return '', f'未找到适用于所选 {game} 的卡片引用'
        if row['guid'] in conflicts:
            row['installConflict'] = True
            return '', conflicts[row['guid']]
        if not row['referencedBy']:
            row['reason'] = (f"独立 Mod，清单适用于 {'、'.join(row['games'])}" if row['games']
                             else f'独立 Mod，清单未限制游戏，按所选 {game} 安装')
        folder = _FOLDERS['mod'][0]
    elif kind == 'txt':
        if not row.get('stiletto'):
            return '', row['reason']
        if any(ref['guid'] in conflicts for ref in row['referencedBy']):
            return '', '所需 Mod 版本冲突'
    elif row.get('targetGame') != game:
        return '', row['reason']
    if folder not in _FOLDERS.get(kind, ()):
        return '', row['reason']
    name = _filename(row)
    valid = {'mod': ('.zip', '.zipmod'), 'txt': ('.txt',)}.get(kind, ('.png',))
    if not name.lower().endswith(valid):
        return '', '文件类型与扩展名不符'
    return folder, name


def _existing_cards(folder, sizes, event):
    existing = {}
    if folder.is_dir():
        for file in sorted(folder.iterdir()):
            check_cancel(event)
            if file.suffix.lower() != '.png':
                continue
            st = file.lstat()
            if not linked(st) and stat.S_ISREG(st.st_mode) and st.st_size in sizes:
                existing.setdefault(digest_file(_plain(file), event), file)
    return existing


def _destination(folder, name, reserved):
    """按原始文件名编号，不把名称中的括号或方括号当作 glob。"""
    path = folder / name
    n = 2
    while os.path.lexists(path) or str(path).casefold() in reserved:
        _plain(path)
        path = folder / f'{Path(name).stem} ({n}){Path(name).suffix}'
        n += 1
    return path


def _sources(source, rows, event):
    """目录增删、分卷替换和内容修改均需重新预览。"""
    if not rows:
        return {}
    _plain(source)
    if source.is_dir():
        return {str(p): fingerprint(p, st) for p, st in distributions._source_files(source, event)}
    if (archive := Path(rows[0]['source'])).is_file():
        return {str(p): stamp for p, stamp in distributions._volumes(archive).items()}
    return {str(source): fingerprint(source)}


@dataclass
class _TargetPlan:
    root: Path
    root_id: tuple[int, int]
    report: dict
    inputs: dict
    occupied: dict
    mod_files: dict | None
    previous: dict


def _converted_bytes(raw: bytes, game: str) -> bytes:
    # 自动副本在预览、写入和重复安装时必须产生相同的 KKS dataID。
    data_id = uuid.uuid5(uuid.NAMESPACE_URL, 'KKTools/card/' + hashlib.sha256(raw).hexdigest())
    return card_convert.convert_card_bytes(raw, game, data_id=data_id)[0]


def _prepare_conversion(row, member, roots, selected):
    if (row['game'] not in ('KK', 'KKS') or row['sex'] is None or row.get('fileError')
            or Path(row['path']).suffix.lower() != '.png'):
        return
    target = 'KKS' if row['game'] == 'KK' else 'KK'
    if target not in roots:
        return
    identity = [row['source'], row['path'], row['sha256'], target]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    row.update(conversionId=key, conversionTarget=target)
    if key not in selected:
        return
    # 读取前的文件大小已由 PNG 检查限定。再次读取时最多多取一字节以识别变化。
    with member.open('rb') as stream:
        raw = stream.read(row['bytes'] + 1)
    if hashlib.sha256(raw).hexdigest() != row['sha256']:
        raise ValueError('配布包已变化，请重新预览')
    try:
        data = _converted_bytes(raw, target)
    except (kk_card.KKCardError, ValueError, TypeError, OverflowError) as exc:
        row['conversionError'] = f'无法转换为 {target}，{exc}'
        return
    row['_converted'] = dict(convertedFrom=row['game'], game=target, originalSha256=row['sha256'],
                             bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def _uar_choice(row, root, choices):
    """风险卡只允许对本次核对的文件和目标逐项勾选，转换选择不能代替安装授权。"""
    if row.get('uarState') not in ('broken', 'unreadable') or row.get('fileError') or not row['target']:
        return
    if not _filename(row).lower().endswith('.png'):
        return
    identity = ['uar', row['source'], row['path'], row['sha256'], row.get('originalSha256'),
                row['installGame'], str(root), row['uarState']]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    row.update(notRecommended=True, installWarning=_UAR_WARNING,
               choiceId=key, choiceLabel='仍安装此卡', selected=choices.get(key, False))


def _target_rows(originals, game, dual, root, choices):
    # 共享只读的物品表，引用、冲突和去向则分别按游戏计算。
    for original in originals:
        row = dict(original, installGame=game)
        converted = row.pop('_converted', None)
        if row['kind'] in ('character', 'coordinate', 'scene'):
            if row.get('conversionTarget') == game:
                if converted:
                    row.update(converted)
                if dual:
                    row.pop('conversionId')
                    row.pop('conversionTarget')
            row['refs'] = [dict(ref) for ref in row['refs']]
            distributions._assign_card_target(row, game)
            _uar_choice(row, root, choices)
            if row.get('convertedFrom'):
                row['reason'] = f"已预览 {row['convertedFrom']} → {game} 自动转换副本，" + row['reason']
        elif row['kind'] == 'mod':
            row['referencedBy'] = []
            distributions._assign_shaders(row, game)
            row.pop('shaderGames', None)
            row.pop('incompleteShaderGames', None)
            row.pop('shaderOnly', None)
        yield row


def _mod_choice(row, choices, affected, earlier, dest=None):
    # 来源、旧版或受影响卡片变化时重新判断默认值。路径不从前端接收。
    losses = [(c['sha256'], c['removedItems'][row['guid']]) for c in affected]
    identity = [row['installGame'], row['source'], row['path'], row['sha256'], str(dest),
                [old['sha256'] for old in earlier], losses]
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    label = '升级此 Mod' if dest else '安装新版 Mod'
    row.update(choiceId=key, choiceLabel=label, selected=choices.get(key, not affected))
    if affected:
        row['notRecommended'] = True


def _mod_decisions(root, game, candidates, visible, cards, older, choices, overwrite, protected, event):
    """仅升级在受管目录中唯一、可复核的旧件，保留其安装路径。"""
    conflicts, previous = {}, {}
    for guid, rows in candidates.items():
        check_cancel(event)
        row = rows[0]
        if len({r['sha256'] for r in rows}) > 1:
            conflicts[guid] = f'配布包中 GUID 为 {guid} 的 Mod 内容不同，跳过所有冲突版本'
            continue
        existing = visible[guid]
        earlier = older.get(guid, [])
        if not existing or set(existing.values()) == {row['sha256']}:
            affected = warn_removed_items(cards, earlier, row)
            if affected and not existing:
                _mod_choice(row, choices, affected, earlier)
            continue

        # 不能从多个物理位置中任选一个覆盖，也不能把手装文件移走。
        conflicts[guid] = f'游戏已有 GUID 为 {guid} 的 Mod，内容不同，保留现有版本'
        if len(existing) != 1:
            continue
        dest, digest = next(iter(existing.items()))
        # 手装或额外目录中已有的较新版也能复用。先只读比对，确需升级时再核验写入权限。
        stamp = fingerprint(_plain(dest))
        matches = distributions._group(dest.parent, [(dest.name, dest)], game, event)
        if not matches:
            continue
        old, = matches
        if stamp != fingerprint(dest) or old['sha256'] != digest:
            raise ValueError('已有 Mod 发生变化，请重新预览')
        if old['kind'] != 'mod' or old['guid'] != guid or not _mod_eligible(old, game):
            continue
        current, incoming = version_key(old['version']), version_key(row['version'])
        if current is not None and incoming is not None and current > incoming:
            # 已安装版更新，任何覆盖模式都不得降级。
            for item in rows:
                item['supersededBy'] = old['version']
            warn_removed_items(cards, [*earlier, row], old)
            del conflicts[guid]
            continue
        if dest.parent != root / _FOLDERS['mod'][0] or not _replaceable(dest, protected):
            continue
        if current is not None and incoming is not None and incoming > current:
            row['upgradeFrom'] = old['version']
            row['versionWarnings'] = [
                f"mod{guid}需要升级为{row['version']}版本，请检查其他卡片的兼容性"
            ]
            affected = warn_removed_items(cards, [*earlier, old], row)
            _mod_choice(row, choices, affected, [*earlier, old], dest)
        elif not (overwrite != 'keep' and len(rows) == 1 and not old['version']
                  and not row['version'] and dest == dest.parent / _filename(row)):
            # 无版本旧包仍允许原有的显式同名覆盖，但绝不推断新旧。
            continue
        del conflicts[guid]
        row['replacementPath'] = str(dest)
        if row.get('selected', True):
            previous[dest] = stamp, digest
    return conflicts, previous


def _target_plan(source, game, root, report, inputs, event, overwrite, older, choices):
    files = report['files']
    candidates = defaultdict(list)
    incoming = defaultdict(set)
    names = Counter()
    sizes = {row['bytes'] for row in files if row['kind'] in ('character', 'coordinate', 'scene')}
    for row in files:
        folder = _FOLDERS['mod'][0] if row['kind'] == 'mod' else row['target']
        names[folder, _filename(row).casefold()] += 1
        incoming[folder].add(row['sha256'])
        if row['kind'] == 'mod' and _mod_eligible(row, game):
            candidates[row['guid']].append(row)
    cards = [r for r in files if r['kind'] in ('character', 'coordinate') and r['targetGame'] == game
             and not r.get('fileError')]
    mod_files = _mod_files(root, source, event) if candidates or any(r['refs'] for r in cards) else None
    visible, installed = _visible_mods(mod_files or {}, candidates, game, event)
    protected = _protected(root, game) if visible or overwrite != 'keep' else []
    active_cards = [r for r in cards if r.get('selected', True)]
    conflicts, previous = _mod_decisions(
        root, game, candidates, visible, active_cards, older, choices, overwrite, protected, event)
    excluded = set()
    for guid, rows in candidates.items():
        if rows[0].get('selected') is False or rows[0].get('supersededBy'):
            excluded.add(guid)
    for row in files:
        row.pop('_items', None)
    folders, reserved, occupied = {}, {}, {}
    # 同批有相同内容或文件名时先为原生卡保留位置，清单仍按来源顺序展示。
    for row in sorted(files, key=lambda item: bool(item.get('convertedFrom'))):
        check_cancel(event)
        subdir, name = _route(row, game, conflicts)
        row.update(action='skip', destination='', installReason=name, target=subdir)
        if row.get('selected') is False:
            row.update(action='optional', installReason='未勾选，保留当前安装状态')
            continue
        if row['kind'] == 'mod' and row['guid'] in excluded and not row.get('supersededBy') and not row['error']:
            row['installReason'] = '同一 Mod 未勾选安装'
            continue
        if row['kind'] == 'txt' and any(r['guid'] in excluded for r in row.get('referencedBy', [])):
            row['installReason'] = '未采用配套的 Mod 版本，保留已有鞋跟配置'
            continue
        if not subdir:
            continue
        folder = _plain(root / subdir)
        if not folder.is_relative_to(root):
            raise ValueError('目标安装目录不在游戏目录内')
        if folder not in folders:
            folders[folder] = _existing_cards(folder, sizes, event) if subdir.startswith('UserData/') else {}
        digest = row['sha256']
        key = name.casefold() if row['kind'] == 'txt' else digest
        dest = folders[folder].get(key)
        preferred = Path(row['replacementPath']) if 'replacementPath' in row else folder / name
        slot = str(preferred).casefold()
        if row['kind'] == 'mod':
            dest = next((p for p, d in visible[row['guid']].items() if d == digest), dest)
        elif row['kind'] == 'txt':
            _plain(preferred)
            if slot in reserved:
                if reserved[slot] != digest:
                    row['installConflict'] = True
                    row['installReason'] = '同名鞋跟配置冲突'
                    continue
            elif preferred.is_file() and digest_file(preferred, event) == digest:
                dest = preferred
        if dest is not None:
            if str(dest).casefold() not in reserved:
                occupied[str(dest)] = fingerprint(dest)
                reason = '游戏中已存在相同内容'
            else:
                reason = '与本次清单中的其他文件重复'
            row.update(action='duplicate', destination=str(dest), installReason=reason)
            continue
        if (overwrite != 'keep' and row['kind'] != 'mod' and slot not in reserved
                and names[subdir, name.casefold()] == 1 and os.path.lexists(preferred)):
            old = _replacement(preferred, row, game, protected, event)
            # 其他卡可能因复用这个旧文件而被标为重复，包括尚未处理的条目。
            if old and (row['kind'] == 'txt' or old[1] not in incoming[subdir]):
                previous[preferred] = old
        if (preferred in previous and slot not in reserved
                and (row['kind'] != 'mod' or 'replacementPath' in row)):
            action, dest = 'overwrite', preferred
        elif row['kind'] == 'txt' and os.path.lexists(preferred):
            row['installConflict'] = True
            row['installReason'] = '保留已有鞋跟配置，不覆盖或编号'
            continue
        else:
            action, dest = 'copy', _destination(folder, name, reserved)
        write_guard.ensure_writable(dest)
        folders[folder][key] = dest
        reserved[str(dest).casefold()] = digest
        row.update(action=action, destination=str(dest), installReason=row['reason'])
    if previous:
        _backup_parent(root, protected)
    copies = [row for row in files if row['action'] in _WRITES]
    _card_dependencies(cards, copies, installed, conflicts, game, mod_files or {}, event)
    report.update(targetRoot=str(root), game=game, installCount=len(copies),
                  overwriteMode=overwrite, overwriteCount=len(previous),
                  installBytes=sum(row['bytes'] for row in copies))
    return _TargetPlan(root, _id(root), report, inputs, occupied, mod_files, previous)


def _combined_rows(targets):
    """同一来源的各目标紧邻显示。原卡已有对应游戏时省略另一份跳过提示。"""
    for pair in zip(*(target.report['files'] for target in targets.values()), strict=True):
        if len(pair) == 1 or any(r.get('installConflict') for r in pair):
            yield from pair
            continue
        if pair[0]['kind'] in ('character', 'coordinate', 'mod') and any(r['action'] != 'skip' for r in pair):
            yield from sorted((r for r in pair if r['action'] != 'skip'), key=lambda r: bool(r.get('convertedFrom')))
        elif all(r['action'] == 'skip' for r in pair) and pair[0]['installReason'] == pair[1]['installReason']:
            yield pair[0]
        else:
            yield from pair


def _plan(path, game, progress, event, overwrite, conversions=None, choices=None):
    check_cancel(event)
    if overwrite not in ('keep', 'ask', 'silent'):
        raise ValueError('请选择有效的覆盖方式')
    if not str(path).strip():
        raise ValueError('请选择配布包')
    if choices is None:
        choices = {}
    if not isinstance(choices, dict) or not all(
            isinstance(k, str) and len(k) == 64 and type(v) is bool for k, v in choices.items()):
        raise ValueError('安装选项无效，请重新预览')
    if conversions is None:
        conversions = []
    if (not isinstance(conversions, list) or not all(isinstance(key, str) and len(key) == 64 for key in conversions)
            or len(set(conversions)) != len(conversions)):
        raise ValueError('转换选项无效，请重新预览')
    selected = set(conversions)
    source = distributions._source_path(path)
    dual = game == 'BOTH'
    games = ('KK', 'KKS') if dual else (game,)
    roots = {g: _target(source, g) for g in games}
    if dual and (overlaps(roots['KK'], roots['KKS']) or roots['KK'].samefile(roots['KKS'])):
        raise ValueError('请为 KK 和 KKS 设置两个互不重叠的游戏根目录')

    def prepare(row, member):
        _prepare_conversion(row, member, roots, selected)

    originals, issues, groups = distributions._scan_distributions(source, '', progress, event, prepare)
    if selected.difference(r.get('conversionId') for r in originals):
        raise ValueError('待转换的角色卡已变化，请重新预览')
    issues.extend(f"{r['path']}：{r['conversionError']}" for r in originals if r.get('conversionError'))
    inputs = _sources(source, originals, event)
    targets = {}
    plugins = {}
    for g, root in roots.items():
        check_cancel(event)
        plugins[g] = inspect_stiletto(root)
        files = list(_target_rows(originals, g, dual, root, choices))
        older = select_latest(r for r in files if r['kind'] == 'mod' and _mod_eligible(r, g))
        notes = []
        distributions._link_resources(files, g, plugins[g]['version'], notes, for_install=True)
        issues.extend(f'{g} · {msg}' if dual else msg for msg in notes)
        report = dict(files=files, stiletto=plugins[g])
        targets[g] = _target_plan(source, g, root, report, inputs, event, overwrite, older, choices)

    combined = distributions._summarize(list(_combined_rows(targets)), issues, groups)
    # 保留两边的预览明细供核对。双目标有未解决的冲突时，整批不能提交。
    combined['installBlocked'] = dual and any(r.get('installConflict') for r in combined['files'])
    combined.update(game=game, targetRoot='' if dual else str(roots[game]),
                    targetRoots={g: str(root) for g, root in roots.items()}, stilettos=plugins,
                    conversions=sorted(selected), overwriteMode=overwrite,
                    choices={r['choiceId']: r['selected'] for r in combined['files']
                             if r.get('choiceId') in choices})
    if not dual:
        combined['stiletto'] = plugins[game]
    for count in ('installCount', 'overwriteCount', 'installBytes'):
        combined[count] = sum(t.report[count] for t in targets.values())
    evidence = [combined, str(source), inputs,
                {g: [t.root_id, t.occupied, {str(p): s for p, s in t.previous.items()}] for g, t in targets.items()}]
    combined['planHash'] = hashlib.sha256(json.dumps(evidence, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return combined, targets


def preview(path, game, progress=None, cancel_event=None, *, overwrite='keep', conversions=None, choices=None):
    """只读预览原卡及选中的跨版本副本，不创建游戏目录。"""
    return _plan(path, game, progress, cancel_event, overwrite, conversions, choices)[0]


def _stage(source, copies, work, progress, event):
    groups = defaultdict(list)
    for row in copies:
        groups[Path(row['source'])].append(row)
    staged = []
    for origin, rows in groups.items():
        contents = (distributions._unpack(origin, source, event) if origin.is_file()
                    else nullcontext([(row['path'], origin / row['path']) for row in rows]))
        with contents as members:
            lookup = dict(members)
            for row in rows:
                check_cancel(event)
                if row['path'] not in lookup:
                    raise ValueError('配布包已变化，请重新预览')
                member = _plain(lookup[row['path']])
                temp = work / f'{len(staged)}.part'
                with member.open('rb') as src, temp.open('xb') as dst:
                    if row.get('convertedFrom'):
                        count = _stage_conversion(src, dst, row, event)
                    else:
                        count = distributions._copy_limited(src, dst, row['bytes'], event)
                    dst.flush()
                    os.fsync(dst.fileno())
                if count != row['bytes'] or digest_file(temp, event) != row['sha256']:
                    raise ValueError('配布包内容已变化，请重新预览')
                staged.append((temp, Path(row['destination']), row['sha256'], fingerprint(temp)))
                if progress:
                    progress(len(staged), len(copies), f"校验 {row['path']}")
    return staged


def _stage_conversion(src, dst, row, event):
    # 预览与安装分开转换。读取的上限与卡片预览一致，先核实原件，再核实生成的副本。
    size = os.fstat(src.fileno()).st_size
    if size > 512 * 1024**2:
        raise ValueError('卡片超出预览上限')
    raw = src.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != row['originalSha256']:
        raise ValueError('配布包内容已变化，请重新预览')
    check_cancel(event)
    data = _converted_bytes(raw, row['game'])
    check_cancel(event)
    if len(data) != row['bytes']:
        raise ValueError('配布包内容已变化，请重新预览')
    return dst.write(data)


def _publish(temp, dest):
    if os.name == 'nt':
        os.rename(temp, dest)  # Windows 在目标已存在时失败。
    else:
        os.link(temp, dest, follow_symlinks=False)  # 同卷移动，目标存在时失败。
        if not os.path.samestat(temp.lstat(), dest.lstat()):
            raise ValueError('安装目标已变化，请重新预览')
        temp.unlink()


def _matches(path, expected, event=None):
    stamp, digest = expected
    write_guard.ensure_writable(path)
    return (path.is_file() and fingerprint(path) == stamp and digest_file(path, event) == digest
            and fingerprint(path) == stamp)


def _mkdirs(root, dest, folders):
    folder = root
    for part in dest.parent.relative_to(root).parts:
        folder /= part
        _plain(folder)
        if not folder.exists():
            folder.mkdir()
            folders.append((folder, _id(folder)))


def _rollback(created, moved, folders, work, batch):
    # 只撤回本次发布且仍未变化的文件。备份批次中的旧件始终保留。
    failures = {}
    for index, (path, expected) in enumerate(reversed(created)):
        try:
            if not _matches(path, expected):
                if os.path.lexists(path):
                    failures[path] = '文件已变化，保留现场'
                continue
            if batch is None:
                path.unlink()
                continue
            # 先移出扫描路径再核查身份，避免删除最后一刻被替换的文件。
            withdrawn = batch / f'.withdrawn-{index}.bak'
            write_guard.ensure_writable(withdrawn)
            _publish(path, withdrawn)
            if _matches(withdrawn, expected):
                withdrawn.unlink()
            else:
                _publish(withdrawn, path)
                failures[path] = '文件已变化，保留现场'
        except (ValueError, OSError) as exc:
            failures[path] = f'无法撤回新文件，{exc}'
    for index, (path, backup) in enumerate(reversed(moved)):
        try:
            write_guard.ensure_writable(backup, path)
            if os.path.lexists(path):
                failures.setdefault(path, '目标已被占用，未恢复原文件')
                continue
            restored = work / f'restore-{index}.part'
            stamp = fingerprint(backup)
            with backup.open('rb') as src, restored.open('xb') as dst:
                shutil.copyfileobj(src, dst)
                dst.flush()
                os.fsync(dst.fileno())
            if fingerprint(backup) != stamp or digest_file(restored) != digest_file(backup):
                raise ValueError('备份已变化或恢复副本校验失败')
            shutil.copystat(backup, restored)
            write_guard.ensure_writable(restored, path)
            _publish(restored, path)
        except (ValueError, OSError) as exc:
            failures[path] = f'无法恢复原文件，{exc}'
    # 非空目录可能含有其他程序写入的文件，只尝试清理本批创建的空目录。
    for folder, identity in reversed(folders):
        try:
            if _id(_plain(folder)) == identity:
                folder.rmdir()
        except (ValueError, OSError):
            pass
    return failures


def _validate_target(source, game, target, staged, event):
    """在任何游戏开始写入前，逐一复核全部目标和暂存副本。"""
    root = target.root
    if (_target(source, game) != root or _id(root) != target.root_id
            or any(fingerprint(_plain(Path(p))) != stamp for p, stamp in target.occupied.items())
            or (target.mod_files is not None and _mod_files(root, source, event) != target.mod_files)
            or inspect_stiletto(root) != target.report['stiletto']):
        raise ValueError('配布包或安装目标已变化，请重新预览')
    if target.previous:
        protected = _protected(root, game)
        _backup_parent(root, protected)
        for dest, expected in target.previous.items():
            if any(dest.is_relative_to(p) for p in protected) or not _matches(dest, expected, event):
                raise ValueError('安装目标已变化，请重新预览')
    for temp, dest, digest, stamp in staged:
        check_cancel(event)
        write_guard.ensure_writable(dest)
        if not _plain(dest).is_relative_to(root) or (dest not in target.previous and os.path.lexists(dest)):
            raise ValueError('安装目标已变化，请重新预览')
        if not _matches(temp, (stamp, digest), event):
            raise ValueError('暂存文件已变化，请重新预览')


@contextmanager
def _commit(root, staged, previous, game, event):
    """保留本目标的撤回记录，直到同批所有游戏均已成功写入。"""
    created, moved, folders = [], [], []
    batch = None
    write_guard.ensure_stopped()
    try:
        for temp, dest, digest, stamp in staged:
            check_cancel(event)
            _plain(dest)
            write_guard.ensure_writable(temp, dest)
            if fingerprint(temp) != stamp:
                raise ValueError('暂存文件已变化，请重新预览')
            _mkdirs(root, dest, folders)
            if dest in previous:
                protected = _protected(root, game)
                if any(dest.is_relative_to(p) for p in protected):
                    raise ValueError('安装目标已变化，请重新预览')
                parent = _backup_parent(root, protected)
                if batch is None:
                    parent.mkdir(exist_ok=True)
                    write_guard.ensure_writable(parent)
                    batch = Path(tempfile.mkdtemp(dir=parent))
                backup = batch / dest.relative_to(root).with_name(dest.name + '.bak')
                _mkdirs(batch, backup, [])
                write_guard.ensure_writable(backup)
                expected = previous[dest]
                if not _matches(dest, expected, event):
                    raise ValueError('安装目标已变化，请重新预览')
                _publish(dest, backup)
                moved.append((dest, backup))
                if not _matches(backup, expected, event):
                    raise ValueError('备份校验失败，已停止安装')
                if not _matches(temp, (stamp, digest), event):
                    raise ValueError('暂存文件已变化，请重新预览')
            write_guard.ensure_writable(temp, dest)
            _publish(temp, dest)
            created.append((dest, (stamp, digest)))
            if not _matches(dest, (stamp, digest), event):
                raise ValueError('安装后文件校验失败')
        yield batch
    except Exception as exc:
        failures = _rollback(created, moved, folders, staged[0][0].parent, batch)
        if not moved and not failures:
            raise
        message = str(exc)
        if failures:
            message += f'。{game} 回滚未完成，请检查以下文件'
            message += ''.join(f'\n{path}（{reason}）' for path, reason in failures.items())
        if moved:
            message += f'\n{game} 原文件备份保存在 {batch}'
        raise ValueError(message) from exc


def _check_space(targets, copies):
    """同卷按整批累计暂存和回滚空间，不预支撤回新文件可能释放的空间。"""
    required = defaultdict(int)
    roots = {}
    for game, rows in copies.items():
        root = targets[game].root
        write_guard.ensure_writable(root)
        volume = root.stat().st_dev
        roots[volume] = root
        required[volume] += sum(row['bytes'] for row in rows)
        # 原文件同卷移入备份区，回滚时须保留备份并另行复制每个旧文件。
        required[volume] += sum(stamp[1] for stamp, _ in targets[game].previous.values())
    for volume, size in required.items():
        free = shutil.disk_usage(roots[volume]).free
        if free < size:
            raise ValueError(f'安装目标空间不足，暂存和回滚共需 {size:,} 字节，当前可用 {free:,} 字节（{roots[volume]}）')


def _install_batch(source, plan, targets, copies, progress, event):
    _check_space(targets, copies)
    total = sum(map(len, copies.values()))
    offset = 0

    def report(current, _count, message):
        progress(offset + current, total, message)

    staged, backups = {}, {}
    with ExitStack() as stack:
        # 回滚依赖各自的同卷暂存区，因此所有暂存区都必须比提交上下文更晚关闭。
        for game, rows in copies.items():
            check_cancel(event)
            work = stack.enter_context(tempfile.TemporaryDirectory(prefix='.kktools-import-', dir=targets[game].root))
            staged[game] = _stage(source, rows, Path(work), report if progress else None, event)
            offset += len(rows)
        check_cancel(event)
        inputs = _sources(source, plan['files'], event)
        for game, target in targets.items():
            if inputs != target.inputs:
                raise ValueError('配布包或安装目标已变化，请重新预览')
            _validate_target(source, game, target, staged.get(game, ()), event)
        for index, (game, files) in enumerate(staged.items()):
            target = targets[game]
            if index:
                # 第一个游戏写入期间，后续游戏的文件、设置或插件可能已变化。
                _validate_target(source, game, target, files, event)
            batch = stack.enter_context(_commit(target.root, files, target.previous, game, event))
            if batch:
                backups[game] = str(batch)
            check_cancel(event)
    return backups


def apply(path, game, plan_hash, progress=None, cancel_event=None, *, overwrite='keep', overwrite_confirmed=False,
          conversions=None, choices=None):
    """仅执行重新生成且与用户已确认哈希一致的计划。"""
    if not plan_hash:
        raise ValueError('请先预览安装清单')
    with _INSTALL:
        write_guard.ensure_stopped()
        plan, targets = _plan(path, game, progress, cancel_event, overwrite, conversions, choices)
        if plan_hash != plan['planHash']:
            raise ValueError('配布包或安装目标已变化，请重新预览')
        if plan['installBlocked']:
            raise ValueError('双目标安装存在冲突，请先处理冲突并重新预览')
        overwritten = sum(len(target.previous) for target in targets.values())
        if overwritten and overwrite == 'ask' and overwrite_confirmed is not True:
            raise ValueError('请先确认覆盖已有文件')
        copies = {key: [r for r in target.report['files'] if r['action'] in _WRITES]
                  for key, target in targets.items()}
        copies = {key: rows for key, rows in copies.items() if rows}
        backups = _install_batch(_plain(Path(path)), plan, targets, copies, progress, cancel_event) if copies else {}
        result = dict(copied=sum(map(len, copies.values())),
                      duplicates=sum(r['action'] == 'duplicate' for r in plan['files']),
                      skipped=sum(r['action'] == 'skip' for r in plan['files']),
                      targetRoot='' if game == 'BOTH' else str(targets[game].root))
        if unselected := sum(r['action'] == 'optional' for r in plan['files']):
            result['unselected'] = unselected
        if game == 'BOTH':
            result['targetRoots'] = {key: str(target.root) for key, target in targets.items()}
        if backups:
            result['overwritten'] = overwritten
            if game == 'BOTH':
                result['backupRoots'] = backups
            else:
                result['backupRoot'] = backups[game]
        return result
