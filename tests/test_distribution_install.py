"""配布包智能安装仅使用合成的游戏、卡片及压缩包。"""
import json
import os
import stat
import threading
import zipfile
from pathlib import Path

import pytest

from core import distribution_install as install
from core import inventory
from core.card_scan import ScanCancelled
from core.kk_card import write_cs_string
from test_distributions import _coordinate, _mod, _png, _zip
from test_kk_card import _build_synthetic_card


@pytest.fixture
def game(tmp_path, monkeypatch):
    root = tmp_path / 'game'
    incoming = tmp_path / 'incoming'
    root.mkdir()
    incoming.mkdir()
    cfg = {'kk_game_dir': str(root), 'kks_game_dir': str(tmp_path / 'second'), 'mod_dirs': []}
    monkeypatch.setattr(install.settings, 'load', lambda: cfg)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return incoming, root, cfg


def _package(guid='example', game='KK', **extra):
    xml = f'<manifest><guid>{guid}</guid><game>{game}</game></manifest>'
    return _zip({'manifest.xml': xml, 'abdata/a.unity3d': b'synthetic', **extra})


def test_card_mod_counts_include_both_game_paths_and_keep_repository_separate(game):
    from test_resource_index import card, record

    incoming, root, cfg = game
    mods, extra, warehouse = root / 'mods', root.parent / 'sideloader', root.parent / 'warehouse'
    for folder in (mods, extra, warehouse):
        folder.mkdir()
    cfg['mod_dirs'] = [str(warehouse)]
    ini = root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg'
    ini.parent.mkdir(parents=True)
    ini.write_text('Additional Mods Directory = ../sideloader', encoding='utf-8')
    for folder, guid in [(mods, 'local'), (extra, 'extra'), (extra, 'local'), (warehouse, 'offline')]:
        (folder / (guid + '.zipmod')).write_bytes(_package(guid))
    (mods / 'other.zipmod').write_bytes(_package('wrong-game', 'KKS'))
    guids = ['local', 'extra', 'local', 'offline', 'missing', 'wrong-game', 'another', 'missing']
    card(incoming / 'card.png', [record(g, outfit=i) for i, g in enumerate(guids)], thumbnail=_png())
    plan = install.preview(incoming, 'KK')
    row, = plan['files']
    assert row['modSummary'] == dict(total=6, installing=0, installed=2, repository=['offline'], blocked=0)
    assert row['missing'] == ['missing', 'wrong-game', 'another']
    assert '本批配布包' not in row['reason']
    (extra / 'missing.zipmod').write_bytes(_package('missing'))
    with pytest.raises(ValueError, match='重新预览'):
        install.apply(incoming, 'KK', plan['planHash'])
    assert not (root / 'UserData').exists()


def test_card_mod_counts_are_target_specific_and_follow_real_writes(game):
    incoming, root, cfg = game
    second = Path(cfg['kks_game_dir'])
    second.mkdir()
    (root / 'mods').mkdir()
    mod = _mod()
    (root / 'mods/shoes.zipmod').write_bytes(mod)
    package = incoming / 'card.zip'
    package.write_bytes(_zip({'card.png': _coordinate(), 'same.zipmod': mod, 'copy.zipmod': mod}))
    plan = install.preview(package, 'BOTH')
    cards = {r['installGame']: r for r in plan['files'] if r['kind'] == 'coordinate'}
    assert set(cards) == {'KK', 'KKS'}
    for key, row in cards.items():
        stats = row['modSummary']
        assert stats['total'] == 1 and not row['missing']
        assert (stats['installing'], stats['installed']) == ((0, 1) if key == 'KK' else (1, 0))
    assert install.apply(package, 'BOTH', plan['planHash'])['copied'] == 3
    again = install.preview(package, 'BOTH')
    assert all(row['modSummary']['installed'] == 1 for row in again['files'] if row['kind'] == 'coordinate')


def test_unresolved_mod_conflict_is_not_a_missing_guid(game):
    incoming, _, _ = game
    (incoming / 'card.png').write_bytes(_coordinate())
    (incoming / 'v1.zipmod').write_bytes(_mod())
    (incoming / 'v2.zipmod').write_bytes(_package('shoes'))
    plan = install.preview(incoming, 'KK')
    row = next(r for r in plan['files'] if r['kind'] == 'coordinate')
    assert row['conflicts'] == ['shoes'] and row['modSummary']['blocked'] == 1
    assert row['modSummary']['installing'] == 0 and not row['missing']


@pytest.mark.parametrize('prop', ['ChaFileClothes.ClothesShoesOuter', 'ChaFileClothes.ClothesTop'])
def test_install_matches_guid_before_and_after_reuse_without_item_judgments(game, prop):
    incoming, root, _ = game
    (incoming / 'card.png').write_bytes(_coordinate(prop=prop))
    mod = _package('shoes')
    (incoming / 'different-slots.zipmod').write_bytes(mod)
    for reused in (False, True):
        if reused:
            (root / 'mods').mkdir()
            (root / 'mods/existing.zipmod').write_bytes(mod)
        plan = install.preview(incoming, 'KK')
        row, package = plan['files']
        assert not row['missing'] and not row['conflicts']
        assert row['modSummary'] == dict(total=1, installing=int(not reused), installed=int(reused),
                                         repository=[], blocked=0)
        assert 'propertyState' not in row['refs'][0]
        assert package['referencedBy'][0]['card'] == 'card.png'


def test_dual_only_routes_mod_to_referencing_game_even_when_slots_differ(game):
    from test_resource_index import card, record

    incoming, _, cfg = game
    Path(cfg['kks_game_dir']).mkdir()
    card(incoming / 'card.png', [record('top')], thumbnail=_png())
    (incoming / 'top.zipmod').write_bytes(_package('top', game=''))
    plan = install.preview(incoming, 'BOTH')
    assert [(row['installGame'], row['action']) for row in plan['files'] if row['kind'] == 'mod'] == [('KK', 'copy')]


@pytest.mark.parametrize('bad_slot', [False, True])
def test_guid_match_alone_does_not_authorize_shoe_configuration(game, monkeypatch, bad_slot):
    incoming, _, _ = game
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.4.0', 'status': 'ok'})
    data = _coordinate() if bad_slot else _coordinate(prop='ChaFileClothes.ClothesTop')
    (incoming / 'card.png').write_bytes(data)
    (incoming / 'shoes.zipmod').write_bytes(_package('shoes') if bad_slot else _mod())
    (incoming / 'A (B).txt').write_text('angleAnkle=2\nangleLeg=1\nheight=0.1')
    rows = {r['kind']: r for r in install.preview(incoming, 'KK')['files']}
    assert rows['mod']['action'] == 'copy' and rows['mod']['referencedBy']
    assert rows['txt']['action'] == 'skip' and not rows['txt'].get('stiletto')


def test_directory_installs_intact_cards_and_preserves_occupied_names(game):
    incoming, root, _ = game
    female = root / 'UserData/chara/female'
    female.mkdir(parents=True)
    existing = female / '[sample].png'
    existing.write_bytes(b'manual')
    character, _ = _build_synthetic_card()
    (incoming / '[sample].png').write_bytes(character)
    (incoming / 'other.png').write_bytes(character)
    (incoming / 'outfit.png').write_bytes(_coordinate())
    (incoming / 'scene.png').write_bytes(_png() + b'KStudio')
    (incoming / 'preview.png').write_bytes(_png())
    (incoming / 'unknown.png').write_bytes(_png() + b'unknown')
    (incoming / 'corrupt.png').write_bytes(character[:-3])
    (incoming / 'program.exe').write_bytes(character)
    plan = install.preview(incoming, 'KK')
    json.dumps(plan)
    assert plan['installCount'] == 3 and plan['game'] == 'KK'
    assert list(female.iterdir()) == [existing]
    rows = {r['path']: r for r in plan['files']}
    assert rows['[sample].png']['action'] == 'copy'
    assert rows['[sample].png']['state'] == 'unknown'
    assert rows['other.png']['action'] == 'duplicate'
    assert '本次清单' in rows['other.png']['installReason']
    assert rows['[sample].png']['destination'] == rows['other.png']['destination']
    assert plan['installBytes'] == sum(r['bytes'] for r in rows.values() if r['action'] == 'copy')
    result = install.apply(incoming, 'KK', plan['planHash'])
    assert 'program.exe' not in rows
    assert result == dict(copied=3, duplicates=1, skipped=3, targetRoot=str(root))
    assert (female / '[sample] (2).png').read_bytes() == character
    assert (root / 'UserData/coordinate/outfit.png').read_bytes() == _coordinate()
    assert (root / 'UserData/studio/scene/scene.png').read_bytes() == _png() + b'KStudio'
    assert existing.read_bytes() == b'manual'
    again = install.preview(incoming, 'KK')
    assert again['installCount'] == 0
    assert install.apply(incoming, 'KK', again['planHash'])['duplicates'] == 4
    assert not list(root.glob('.kktools-*'))


def test_zip_install_routes_one_game_only_and_never_replaces_shoes(game, monkeypatch):
    incoming, root, cfg = game
    second = Path(cfg['kks_game_dir'])
    shoes = second / 'BepInEx/config/Stiletto/Heels/A (B).txt'
    shoes.parent.mkdir(parents=True)
    shoes.write_text('manual')
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.4.0', 'status': 'ok'})
    package = incoming / 'bundle.zip'
    mod = _mod()
    data = _zip({'x/a.png': _coordinate(), 'x/b.png': _build_synthetic_card()[0],
                 'x/shoes.zipmod': mod, 'x/A (B).txt': 'angleAnkle=2\nangleLeg=1\nheight=0.1',
                 'x/other.zipmod': _package(), 'x/info.txt': 'readme'})
    package.write_bytes(data)
    plan = install.preview(package, 'KKS')
    assert plan['installCount'] == 2 and not plan['issues']
    config = next(row for row in plan['files'] if row.get('stiletto'))
    assert config['installReason'] == '保留已有鞋跟配置，不覆盖或编号'
    assert install.apply(package, 'KKS', plan['planHash'])['copied'] == 2
    assert package.read_bytes() == data and not list(root.iterdir())
    assert (second / 'UserData/coordinate/a.png').read_bytes() == _coordinate()
    assert (second / 'mods/KKTools/shoes.zipmod').read_bytes() == mod
    assert shoes.read_text() == 'manual' and list(shoes.parent.iterdir()) == [shoes]
    assert not list(second.glob('.kktools-*'))


def test_shader_package_requires_a_matching_game_and_asset(game):
    incoming, _, _ = game
    body = '<Shader Name="Example" AssetBundle="a.unity3d" />'
    xml = f'<manifest><guid>light</guid><KKS_MaterialEditor>{body}</KKS_MaterialEditor></manifest>'
    (incoming / 'light.zipmod').write_bytes(_zip({'manifest.xml': xml, 'abdata/a.unity3d': b'light'}))
    skip = install.preview(incoming, 'KK')['files'][0]
    assert skip['action'] == 'skip' and not skip['shaders']
    assert '着色器' in skip['installReason']
    Path(game[2]['kks_game_dir']).mkdir()
    copy = install.preview(incoming, 'KKS')['files'][0]
    assert copy['action'] == 'copy' and copy['shaders'] == ['Example']


@pytest.mark.parametrize('target', ['KK', 'KKS', 'BOTH'])
def test_incomplete_kks_shader_cannot_replace_existing_kk_package(game, target):
    incoming, root, cfg = game
    other = Path(cfg['kks_game_dir'])
    other.mkdir()
    dest = root / 'mods/KKTools/light.zipmod'
    dest.parent.mkdir(parents=True)
    xml = ('<manifest><guid>light</guid><KK_MaterialEditor>'
           '<Shader Name="Light" AssetBundle="a.unity3d" /></KK_MaterialEditor></manifest>')
    original = _zip({'manifest.xml': xml, 'abdata/a.unity3d': b'good'})
    dest.write_bytes(original)
    (incoming / dest.name).write_bytes(_zip({'manifest.xml': xml.replace('KK_', 'KKS_')}))
    plan = install.preview(incoming, target, overwrite='silent')
    assert plan['installCount'] == plan['overwriteCount'] == 0
    assert all(r['action'] == 'skip' and '着色器' in r['installReason'] for r in plan['files'])
    assert install.apply(incoming, target, plan['planHash'], overwrite='silent')['copied'] == 0
    assert dest.read_bytes() == original and not (root / '.kktools-backups').exists()
    assert not list(other.iterdir())


def test_partial_shader_manifest_rejects_only_the_incomplete_game(game):
    incoming, _, cfg = game
    Path(cfg['kks_game_dir']).mkdir()
    xml = ('<manifest><guid>light</guid>'
           '<MaterialEditor><Shader Name="Common" AssetBundle="a.unity3d" /></MaterialEditor>'
           '<KKS_MaterialEditor><Shader Name="Sun" AssetBundle="missing.unity3d" /></KKS_MaterialEditor>'
           '</manifest>')
    (incoming / 'light.zipmod').write_bytes(_zip({'manifest.xml': xml, 'abdata/a.unity3d': b'good'}))
    assert install.preview(incoming, 'KK')['installCount'] == 1
    row, = install.preview(incoming, 'KKS')['files']
    assert row['action'] == 'skip' and '缺少' in row['installReason']


@pytest.mark.parametrize('source_conflict', [False, True])
def test_dual_conflict_keeps_evidence_and_prevents_all_writes(game, monkeypatch, source_conflict):
    incoming, root, cfg = game
    other = Path(cfg['kks_game_dir'])
    other.mkdir()
    old = incoming / 'old.zipmod' if source_conflict else root / 'mods/manual/old.zipmod'
    old.parent.mkdir(parents=True, exist_ok=True)
    original = _package('common', game='', version=b'old')
    old.write_bytes(original)
    (incoming / 'new.zipmod').write_bytes(_package('common', game='', version=b'new'))
    (incoming / 'unrelated.png').write_bytes(_coordinate())
    plan = install.preview(incoming, 'BOTH')
    assert plan['installBlocked'] and plan['installCount'] > 0
    conflicts = [r for r in plan['files'] if r.get('installConflict')]
    assert {r['installGame'] for r in conflicts} == ({'KK', 'KKS'} if source_conflict else {'KK'})
    assert all(r['action'] == 'skip' and 'common' in r['installReason'] for r in conflicts)
    assert not install.preview(incoming, 'KK')['installBlocked']
    monkeypatch.setattr(install, '_stage', lambda *args: pytest.fail('不能暂存任何目标'))
    with pytest.raises(ValueError, match='冲突'):
        install.apply(incoming, 'BOTH', plan['planHash'])
    assert not list(other.iterdir()) and old.read_bytes() == original
    assert not (root / 'UserData').exists()


def test_dual_conflicting_heel_config_blocks_both_targets(game, monkeypatch):
    incoming, root, cfg = game
    Path(cfg['kks_game_dir']).mkdir()
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.4.0', 'status': 'ok'})
    config = root / 'BepInEx/config/Stiletto/Heels/A (B).txt'
    config.parent.mkdir(parents=True)
    config.write_text('manual')
    (incoming / 'clothes.png').write_bytes(_coordinate())
    (incoming / 'shoes.zipmod').write_bytes(_mod())
    (incoming / config.name).write_text('angleAnkle=2\nangleLeg=1\nheight=0.1')
    plan = install.preview(incoming, 'BOTH')
    assert plan['installBlocked']
    assert [(r['installGame'], r['path']) for r in plan['files'] if r.get('installConflict')] == [('KK', config.name)]
    with pytest.raises(ValueError, match='冲突'):
        install.apply(incoming, 'BOTH', plan['planHash'])
    assert config.read_text() == 'manual' and not list(Path(cfg['kks_game_dir']).iterdir())


def test_standalone_mod_conflicts_duplicates_and_unsafe_content(game):
    incoming, root, _ = game
    manual = root / 'mods/manual'
    manual.mkdir(parents=True)
    duplicate = _package('duplicate')
    (manual / 'manual.zipmod').write_bytes(duplicate)
    (manual / 'old.zipmod').write_bytes(_package('old', version=b'1'))
    (incoming / 'renamed.zip').write_bytes(duplicate)
    (incoming / 'new.zipmod').write_bytes(_package('old', version=b'2'))
    (incoming / 'one.zipmod').write_bytes(_package('mixed', version=b'1'))
    (incoming / 'two.zipmod').write_bytes(_package('mixed', version=b'2'))
    (incoming / 'unsafe.zipmod').write_bytes(_package('unsafe', **{'../escape': b'bad'}))
    (incoming / 'plugin.zipmod').write_bytes(_package('plugin', **{'plugin.dll': b'bad'}))
    (incoming / 'broken.zipmod').write_bytes(b'bad')
    (incoming / 'wrong.zipmod').write_bytes(_package('wrong', 'KKS'))
    (incoming / 'unknown.zipmod').write_bytes(_package('unknown', 'Other'))
    (incoming / 'ok.zip').write_bytes(_package())
    plan = install.preview(incoming, 'KK')
    rows = {r['path']: r for r in plan['files']}
    assert rows['renamed.zip']['destination'] == str(manual / 'manual.zipmod')
    assert '已存在' in rows['renamed.zip']['installReason']
    assert '游戏已有' in rows['new.zipmod']['installReason']
    assert '冲突版本' in rows['one.zipmod']['installReason']
    assert '独立 Mod' in rows['ok.zip']['reason']
    assert rows['wrong.zipmod']['installReason'] == '指定的目标游戏为 KKS，未匹配所选 KK'
    assert rows['wrong.zipmod']['reason'] == '本批未匹配到引用该 zipmod 的 KK 角色卡或服装卡'
    assert plan['installCount'] == 1
    result = install.apply(incoming, 'KK', plan['planHash'])
    assert result == dict(copied=1, duplicates=1, skipped=8, targetRoot=str(root))
    assert (root / 'mods/KKTools/ok.zip').read_bytes() == (incoming / 'ok.zip').read_bytes()
    assert install.preview(incoming / 'ok.zip', 'KK')['installCount'] == 0


def test_additional_mod_directory_is_checked_but_never_written(game):
    incoming, root, _ = game
    external = root.parent / 'external'
    external.mkdir()
    cfg = root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg'
    cfg.parent.mkdir(parents=True)
    cfg.write_text(f'Additional Mods Directory = {external}', encoding='utf-8')
    (external / 'same.zipmod').write_bytes(_mod())
    (incoming / 'shoes.zipmod').write_bytes((external / 'same.zipmod').read_bytes())
    (incoming / 'new.zipmod').write_bytes(_package())
    token = install.preview(incoming, 'KK')['planHash']
    result = install.apply(incoming, 'KK', token)
    assert result['copied'] == result['duplicates'] == 1
    assert (root / 'mods/KKTools/new.zipmod').is_file()
    assert list(external.iterdir()) == [external / 'same.zipmod']
    cfg.write_text(f'Additional Mods Directory = {incoming}', encoding='utf-8')
    with pytest.raises(ValueError, match='重叠'):
        install.preview(incoming, 'KK')


def test_shared_coordinate_with_bad_uar_is_warned_and_explicit_game_respected(game):
    incoming, root, _ = game
    key = 'com.bepis.sideloader.universalautoresolver'
    damaged = _coordinate({key: [1, {'info': [b'invalid']}]})
    (incoming / 'warn.png').write_bytes(damaged)
    kks = _coordinate().replace(write_cs_string('【KoiKatuClothes】'), write_cs_string('【KoiKatuClothesSun】'))
    (incoming / 'kks.png').write_bytes(kks)
    (incoming / 'truncated.png').write_bytes(_coordinate()[:-3])
    plan = install.preview(incoming, 'KK')
    rows = {r['path']: r for r in plan['files']}
    assert rows['warn.png']['errors'] and rows['warn.png']['action'] == 'optional'
    assert rows['kks.png']['game'] == 'KKS' and rows['kks.png']['action'] == 'skip'
    assert rows['truncated.png']['action'] == 'skip'
    assert rows['truncated.png']['installReason'] == '错误：卡片数据异常，' + rows['truncated.png']['errors'][-1]
    assert not plan['installCount']
    choices = {rows['warn.png']['choiceId']: True}
    approved = install.preview(incoming, 'KK', choices=choices)
    assert install.apply(incoming, 'KK', approved['planHash'], choices=choices)['copied'] == 1
    assert (root / 'UserData/coordinate/warn.png').read_bytes() == damaged


def test_malformed_uar_list_is_a_warning_but_other_broken_extensions_still_block(game):
    incoming, root, _ = game
    uar = 'com.bepis.sideloader.universalautoresolver'
    warning = _coordinate({uar: [1, {'info': 'invalid'}]})
    (incoming / 'warning.png').write_bytes(warning)
    (incoming / 'broken.png').write_bytes(_coordinate({
        uar: [1, {'info': [b'invalid']}],
        'madevil.kk.wtf': [1, {'WhateverTheFuckRules': [{}]}],
    }))
    plan = install.preview(incoming, 'KK')
    rows = {row['path']: row for row in plan['files']}
    assert rows['warning.png']['errors'] == ['依赖解析失败：UAR引用列表格式异常']
    assert rows['warning.png']['action'] == 'optional'
    assert rows['broken.png']['action'] == 'skip'
    assert len(rows['broken.png']['errors']) == 2
    assert not plan['installCount']
    choices = {rows['warning.png']['choiceId']: True}
    approved = install.preview(incoming, 'KK', choices=choices)
    assert install.apply(incoming, 'KK', approved['planHash'], choices=choices)['copied'] == 1
    assert (root / 'UserData/coordinate/warning.png').read_bytes() == warning


def test_zip_installs_card_with_empty_accessory_guid_intact(game):
    from test_resource_index import card, pack

    incoming, root, _ = game
    rule = {'Coordinate': 5, 'Slot': 32, 'SrcGUID': '', 'SrcCategoryNo': 111, 'SrcItemID': 15}
    copies = {}
    for name, value in [('valid.png', rule), ('invalid.png', dict(rule, SrcItemID=-1))]:
        path = incoming / name
        card(path, [], thumbnail=_png(), **{'madevil.kk.wtf': [3, {'WhateverTheFuckRules': pack([value])}]})
        copies[name] = path.read_bytes()
    package = incoming / 'bundle.zip'
    package.write_bytes(_zip(copies))
    plan = install.preview(package, 'KK')
    rows = {row['path']: row for row in plan['files']}
    assert rows['valid.png']['action'] == 'copy'
    assert '依赖解析出现问题，请核验' in rows['valid.png']['installReason']
    assert rows['invalid.png']['action'] == 'skip'
    assert install.apply(package, 'KK', plan['planHash'])['copied'] == 1
    dest = root / 'UserData/chara/female/valid.png'
    assert dest.read_bytes() == copies['valid.png']
    assert install.preview(package, 'KK')['installCount'] == 0


def test_split_archive_stages_safe_members_and_shoe_config(game, monkeypatch):
    incoming, root, _ = game
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.3.9', 'status': 'ok'})
    first = incoming / 'archive.7z.001'
    second = incoming / 'archive.7z.002'
    first.write_bytes(b'part1')
    second.write_bytes(b'part2')
    data = {'nested/card.png': _coordinate(), 'nested/shoes.zipmod': _mod(),
            'nested/A (B).txt': b'angleAnkle=2\nangleLeg=1\nheight=0.1'}

    def seven(path, member, dest, limit, event):
        assert path == first
        if member is None:
            return dest.write(''.join(f'Path = {p}\r\nSize = {len(b)}\r\n\r\n' for p, b in data.items()).encode())
        return dest.write(data[member])

    monkeypatch.setattr(install.distributions, '_seven', seven)
    token = install.preview(second, 'KK')['planHash']
    second.write_bytes(b'changed')
    with pytest.raises(ValueError, match='预览'):
        install.apply(second, 'KK', token)
    assert not list(root.iterdir())
    token = install.preview(second, 'KK')['planHash']
    assert install.apply(second, 'KK', token)['copied'] == 3
    assert (root / 'BepInEx/Stiletto/A (B).txt').read_bytes() == data['nested/A (B).txt']
    assert first.read_bytes() == b'part1' and second.read_bytes() == b'changed'


@pytest.mark.parametrize('member', ['../x', 'C:/x', '/x', r'x\..\y', 'NUL.png', 'a:b', 'x.'])
def test_archive_rejects_dangerous_members_as_a_group(game, member):
    incoming, root, _ = game
    package = incoming / 'bad.zip'
    package.write_bytes(_zip({'valid.png': _coordinate(), member: b'bad'}))
    plan = install.preview(package, 'KK')
    assert plan['issues'] and not plan['files']
    assert install.apply(package, 'KK', plan['planHash'])['copied'] == 0
    assert not list(root.iterdir())


def test_rejects_invalid_roots_and_ancestor_redirects(game, monkeypatch):
    incoming, root, cfg = game
    (incoming / 'card.png').write_bytes(_coordinate())
    with pytest.raises(ValueError):
        install.preview(incoming, '')
    with pytest.raises(ValueError):
        install.preview(incoming, 'KKS')
    for path in (root, root.parent):
        with pytest.raises(ValueError, match='重叠'):
            install.preview(path, 'KK')
    with pytest.raises(ValueError):
        install.apply(incoming, 'KK', '')
    (root / 'UserData').mkdir()
    # Windows 上无需管理员权限创建符号链接，模拟检测到重解析点。
    inode = (root / 'UserData').lstat().st_ino
    monkeypatch.setattr(install, 'linked', lambda st: st.st_ino == inode)
    with pytest.raises(ValueError, match='链接'):
        install.preview(incoming, 'KK')


def test_special_sources_are_silent_during_preview_and_revalidation(game, monkeypatch):
    incoming, root, _ = game
    subdir = incoming / 'junction'
    subdir.mkdir()
    linked_file, hidden = incoming / 'link.png', subdir / 'hidden.png'
    for path in (linked_file, hidden, incoming / 'good.png'):
        path.write_bytes(_coordinate())
    inodes = {item.lstat().st_ino for item in (subdir, linked_file)}

    def is_link(st):
        return st.st_ino in inodes

    monkeypatch.setattr(inventory, 'linked', is_link)
    monkeypatch.setattr(install.distributions, 'linked', is_link)
    for path in (linked_file, subdir, hidden):
        plan = install.preview(path, 'KK')
        assert not plan['files'] and not plan['issues'] and not plan['installCount']
    plan = install.preview(incoming, 'KK')
    assert not plan['issues'] and [r['path'] for r in plan['files']] == ['good.png']
    linked_file.write_bytes(b'changed')
    result = install.apply(incoming, 'KK', plan['planHash'])
    assert result['copied'] == 1 and result['skipped'] == 0
    assert (root / 'UserData/coordinate/good.png').read_bytes() == _coordinate()


def test_linked_siblings_in_game_do_not_count_as_installed(game, monkeypatch):
    incoming, root, _ = game
    inodes = set()
    for folder, name, content in [('UserData/coordinate', 'outfit.png', _coordinate()),
                                  ('mods', 'example.zipmod', _package())]:
        (incoming / name).write_bytes(content)
        sibling = root / folder / ('linked-' + name)
        sibling.parent.mkdir(parents=True)
        sibling.write_bytes(content)
        inodes.add(sibling.lstat().st_ino)

    def is_link(st):
        return st.st_ino in inodes

    monkeypatch.setattr(inventory, 'linked', is_link)
    monkeypatch.setattr(install, 'linked', is_link)
    plan = install.preview(incoming, 'KK')
    assert not plan['issues'] and plan['installCount'] == 2
    result = install.apply(incoming, 'KK', plan['planHash'])
    assert result['copied'] == 2 and not result['skipped']


def test_zip_ignores_special_members_and_whole_mod_containing_links(game):
    incoming, root, _ = game
    link = zipfile.ZipInfo('link.png')
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    point = zipfile.ZipInfo('point.png')
    point.external_attr = stat.FILE_ATTRIBUTE_REPARSE_POINT
    fifo = zipfile.ZipInfo('pipe.txt')
    fifo.external_attr = stat.S_IFIFO << 16
    mod = _zip({'manifest.xml': '<manifest><guid>test</guid></manifest>', link: 'outside'})
    manifest = zipfile.ZipInfo('manifest.xml')
    manifest.external_attr = link.external_attr
    bundle = incoming / 'bundle.zip'
    bundle.write_bytes(_zip({link: 'outside', point: 'other', fifo: b'', 'shortcut.lnk': b'link',
                             'manifest-link.zipmod': _zip({manifest: 'outside'}),
                             'mod.zipmod': mod, 'valid.png': _coordinate()}))
    plan = install.preview(bundle, 'KK')
    assert not plan['issues'] and [r['path'] for r in plan['files']] == ['valid.png']
    result = install.apply(bundle, 'KK', plan['planHash'])
    assert result['copied'] == 1 and not result['skipped']
    assert not (root / 'mods').exists()


@pytest.mark.parametrize('change', ['source', 'destination', 'game', 'hash'])
def test_requires_fresh_confirmation_after_any_change(game, change):
    incoming, root, cfg = game
    card = incoming / 'a.png'
    card.write_bytes(_coordinate())
    token = install.preview(incoming, 'KK')['planHash']
    target = root / 'UserData/coordinate/a.png'
    if change == 'source':
        card.write_bytes(_coordinate({'extra': [0, {}]}))
    elif change == 'destination':
        target.parent.mkdir(parents=True)
        target.write_bytes(b'manual')
    elif change == 'game':
        second = Path(cfg['kks_game_dir'])
        second.mkdir()
        cfg['kk_game_dir'] = str(second)
    else:
        token = 'invalid'
    with pytest.raises(ValueError, match='预览'):
        install.apply(incoming, 'KK', token)
    assert not target.exists() or target.read_bytes() == b'manual'
    assert not list(root.glob('.kktools-*'))


@pytest.mark.parametrize('failure', ['cancel', 'running', 'collision', 'source', 'added', 'mod', 'stage'])
def test_late_failures_leave_no_partial_files(game, failure, monkeypatch):
    incoming, root, _ = game
    (incoming / 'a.png').write_bytes(_coordinate())
    (incoming / 'b.zipmod').write_bytes(_package())
    event = threading.Event()
    token = install.preview(incoming, 'KK')['planHash']
    calls = []
    conflict = root / 'mods/KKTools/b.zipmod'

    def stopped():
        calls.append(True)
        if len(calls) == 2 and failure == 'running':
            raise ValueError('running')

    def progress(current, total, message):
        if message.startswith('校验') and current == total:
            if failure == 'cancel':
                event.set()
            elif failure == 'source':
                (incoming / 'a.png').write_bytes(b'changed')
            elif failure == 'added':
                (incoming / 'c.png').write_bytes(_coordinate())
            elif failure == 'stage':
                next(root.glob('.kktools-import-*/1.part')).write_bytes(b'changed')
            elif failure == 'mod':
                conflict.parent.mkdir(parents=True)
                (conflict.parent / 'other.zipmod').write_bytes(_package(version=b'2'))

    publish = install._publish

    def race(temp, dest):
        if dest == conflict and failure == 'collision':
            dest.write_bytes(b'manual')
        publish(temp, dest)

    monkeypatch.setattr(install.write_guard, 'ensure_stopped', stopped)
    monkeypatch.setattr(install, '_publish', race)
    with pytest.raises((ValueError, FileExistsError, ScanCancelled)):
        install.apply(incoming, 'KK', token, progress, event)
    assert calls and not (root / 'UserData').exists()
    assert not list(root.glob('.kktools-*'))
    if failure == 'collision':
        assert conflict.read_bytes() == b'manual'
    else:
        assert not conflict.exists()


def _character(name):
    assert len(name) == 6
    return _build_synthetic_card()[0].replace(b'Ishtar', name)


def _pair(game):
    incoming, root, _ = game
    path = root / 'UserData/chara/female/card.png'
    path.parent.mkdir(parents=True)
    path.write_bytes(_character(b'Before'))
    (incoming / path.name).write_bytes(_character(b'Ishtar'))
    return incoming, root, path


@pytest.mark.parametrize('mode', ['ask', 'silent'])
def test_overwrites_require_matching_mode_and_keep_original_bytes(game, mode):
    incoming, root, path = _pair(game)
    original = path.read_bytes()
    (incoming / 'scene.png').write_bytes(_png() + b'KStudio')
    keep = install.preview(incoming, 'KK')
    assert keep['overwriteMode'] == 'keep' and keep['overwriteCount'] == 0
    assert keep['files'][0]['destination'].endswith('card (2).png')
    with pytest.raises(ValueError, match='覆盖方式'):
        install.preview(incoming, 'KK', overwrite='all')
    plan = install.preview(incoming, 'KK', overwrite=mode)
    assert plan['overwriteMode'] == mode and plan['overwriteCount'] == 1
    assert plan['installCount'] == 2 and plan['installBytes'] == sum(r['bytes'] for r in plan['files'])
    assert [r['action'] for r in plan['files']] == ['overwrite', 'copy']
    assert not (root / '.kktools-backups').exists() and path.read_bytes() == original
    token = plan['planHash']
    for wrong in ('keep', 'ask' if mode == 'silent' else 'silent'):
        with pytest.raises(ValueError, match='预览'):
            install.apply(incoming, 'KK', token, overwrite=wrong, overwrite_confirmed=True)
    if mode == 'ask':
        for flag in (False, 1, 'true'):
            with pytest.raises(ValueError, match='确认'):
                install.apply(incoming, 'KK', token, overwrite=mode, overwrite_confirmed=flag)
    assert not (root / '.kktools-backups').exists() and path.read_bytes() == original
    result = install.apply(incoming, 'KK', token, overwrite=mode, overwrite_confirmed=mode == 'ask')
    assert result['copied'] == 2 and result['overwritten'] == 1
    batch = Path(result['backupRoot'])
    assert batch.parent == root / '.kktools-backups'
    assert (batch / 'UserData/chara/female/card.png.bak').read_bytes() == original
    assert path.read_bytes() == (incoming / path.name).read_bytes()
    again = install.preview(incoming, 'KK', overwrite='ask')
    assert again['overwriteCount'] == again['installCount'] == 0
    assert install.apply(incoming, 'KK', again['planHash'], overwrite='ask')['duplicates'] == 2
    assert list(batch.parent.iterdir()) == [batch]


@pytest.mark.parametrize('situation', ['unrecognized', 'other_game', 'damaged', 'hardlink', 'same_names', 'reuse'])
def test_card_overwrite_preserves_ambiguous_old_files_and_duplicate_targets(game, situation):
    incoming, root, path = _pair(game)
    if situation == 'unrecognized':
        path.write_bytes(_png())
    elif situation == 'other_game':
        path.write_bytes(_coordinate().replace(write_cs_string('【KoiKatuClothes】'),
                                                write_cs_string('【KoiKatuClothesSun】')))
    elif situation == 'damaged':
        path.write_bytes(_character(b'Before')[:-5])
    elif situation == 'hardlink':
        os.link(path, root / 'another')
    elif situation == 'same_names':
        (incoming / 'more').mkdir()
        (incoming / 'more/card.png').write_bytes(_character(b'Extras'))
    else:
        (incoming / 'reused.png').write_bytes(path.read_bytes())
    original = path.read_bytes()
    plan = install.preview(incoming, 'KK', overwrite='ask')
    assert plan['overwriteCount'] == 0 and plan['installCount'] == (2 if situation == 'same_names' else 1)
    result = install.apply(incoming, 'KK', plan['planHash'], overwrite='ask')
    assert path.read_bytes() == original and not (root / '.kktools-backups').exists()
    assert result['duplicates'] == (1 if situation == 'reuse' else 0)
    assert path.with_name('card (2).png').read_bytes() == _character(b'Ishtar')


@pytest.mark.parametrize('mode', ['known', 'unknown_old', 'unknown_new', 'both', 'scene'])
def test_fallback_game_does_not_authorize_overwrite(game, mode):
    incoming, _, cfg = game
    root = Path(cfg['kks_game_dir'])

    def clothes(raw):
        return raw.replace(write_cs_string('【KoiKatuClothes】'), write_cs_string('【KoiKatuClothesSun】'))

    old = _coordinate({'old': [0, {}]})
    new = _coordinate()
    folder = root / 'UserData/coordinate'
    if mode in ('known', 'unknown_new'):
        old = clothes(old)
    if mode in ('known', 'unknown_old'):
        new = clothes(new)
    if mode == 'scene':
        old, new = _png() + b'KStudio A', _png() + b'KStudio B'
        folder = root / 'UserData/studio/scene'
    folder.mkdir(parents=True)
    path = folder / 'a.png'
    path.write_bytes(old)
    (incoming / path.name).write_bytes(new)
    plan = install.preview(incoming, 'KKS', overwrite='silent')
    assert plan['overwriteCount'] == int(mode == 'known')
    install.apply(incoming, 'KKS', plan['planHash'], overwrite='silent')
    if mode == 'known':
        assert path.read_bytes() == new
    else:
        assert path.read_bytes() == old and (folder / 'a (2).png').read_bytes() == new


def test_archive_replaces_only_verified_shoes_and_mod(game, monkeypatch):
    incoming, root, _ = game
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.4.0', 'status': 'ok'})
    mod = root / 'mods/KKTools/shoes.zipmod'
    heels = root / 'BepInEx/config/Stiletto/Heels/A (B).txt'
    old_mod = _package('shoes', version=b'old')
    old_heels = b'angleAnkle=1\nangleLeg=1\nheight=0.1'
    new_mod = _mod()
    new_heels = b'angleAnkle=2\nangleLeg=1\nheight=0.1'
    mod.parent.mkdir(parents=True)
    heels.parent.mkdir(parents=True)
    mod.write_bytes(old_mod)
    heels.write_bytes(b'manual')
    source = incoming / 'bundle.zip'
    source.write_bytes(_zip({'sub/shoes.zipmod': new_mod, 'A (B).txt': new_heels, 'outfit.png': _coordinate()}))
    assert install.preview(source, 'KK', overwrite='silent')['overwriteCount'] == 1
    heels.write_bytes(old_heels)
    plan = install.preview(source, 'KK', overwrite='silent')
    assert plan['overwriteCount'] == 2 and plan['installCount'] == 3
    outfit = next(r for r in plan['files'] if r['kind'] == 'coordinate')
    assert outfit['modSummary']['installing'] == 1 and not outfit['modSummary']['installed']
    result = install.apply(source, 'KK', plan['planHash'], overwrite='silent')
    batch = Path(result['backupRoot'])
    assert result['copied'] == 3 and result['overwritten'] == 2
    for path, old, new in [(mod, old_mod, new_mod), (heels, old_heels, new_heels)]:
        assert path.read_bytes() == new
        assert (batch / path.relative_to(root).with_name(path.name + '.bak')).read_bytes() == old


@pytest.mark.parametrize('situation', ['manual', 'other_guid', 'two_locations', 'two_sources', 'additional',
                                      'other_game', 'renamed', 'hardlink', 'unsafe'])
def test_mod_overwrite_requires_unique_matching_guid_and_location(game, situation):
    incoming, root, cfg = game
    dest = root / ('mods/manual' if situation == 'manual' else 'mods/KKTools') / 'old.zipmod'
    dest.parent.mkdir(parents=True)
    old = _package('other' if situation == 'other_guid' else 'example',
                   'KKS' if situation == 'other_game' else 'KK', version=b'old')
    new = _package(version=b'new')
    if situation == 'unsafe':
        old = _package(**{'extra.dll': b'bad'})
    dest.write_bytes(old)
    (incoming / ('new.zipmod' if situation == 'renamed' else 'old.zipmod')).write_bytes(new)
    if situation == 'two_locations':
        (root / 'mods/another.zipmod').write_bytes(old)
    elif situation == 'two_sources':
        (incoming / 'also.zipmod').write_bytes(new)
    elif situation == 'additional':
        cfg['mod_dirs'] = [str(dest.parent)]
    elif situation == 'hardlink':
        os.link(dest, root / 'second')
    plan = install.preview(incoming, 'KK', overwrite='silent')
    assert plan['overwriteCount'] == 0
    install.apply(incoming, 'KK', plan['planHash'], overwrite='silent')
    assert dest.read_bytes() == old and not (root / '.kktools-backups').exists()


@pytest.mark.parametrize('when', ['after_preview', 'after_stage', 'before_move'])
def test_overwrite_rechecks_same_size_and_timestamp_content(game, when, monkeypatch):
    incoming, root, path = _pair(game)
    token = install.preview(incoming, 'KK', overwrite='silent')['planHash']
    changed = _character(b'Edited')
    assert len(changed) == path.stat().st_size

    def change():
        st = path.stat()
        path.write_bytes(changed)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))

    def progress(_, __, message):
        if when == 'after_stage' and message.startswith('校验'):
            change()

    if when == 'after_preview':
        change()
    if when == 'before_move':
        # 前面的另一项已经发布，最后一刻有人编辑了第二个目标。
        (incoming / 'a.png').write_bytes(_character(b'First!'))
        token = install.preview(incoming, 'KK', overwrite='silent')['planHash']
        publish = install._publish

        def race(temp, dest):
            publish(temp, dest)
            if dest.name == 'a.png':
                change()

        monkeypatch.setattr(install, '_publish', race)
    with pytest.raises(ValueError, match='预览'):
        install.apply(incoming, 'KK', token, progress, overwrite='silent')
    assert path.read_bytes() == changed and not path.with_name('a.png').exists()
    assert not list(root.glob('.kktools-import-*'))


@pytest.mark.parametrize('situation', ['failure', 'new_file', 'modified'])
def test_late_failure_preserves_backups_and_concurrent_writes(game, situation, monkeypatch):
    incoming, root, path = _pair(game)
    other = path.with_name('second.png')
    original = path.read_bytes()
    other.write_bytes(_character(b'Second'))
    second = other.read_bytes()
    (incoming / other.name).write_bytes(_character(b'NewGuy'))
    plan = install.preview(incoming, 'KK', overwrite='silent')
    assert plan['overwriteCount'] == 2
    publish = install._publish

    def interfere(temp, dest):
        if dest == other and temp.name == '1.part':
            if situation == 'new_file':
                dest.write_bytes(b'created by user')
            if situation == 'modified':
                path.write_bytes(b'edited by user')
            raise OSError('write failed')
        publish(temp, dest)

    monkeypatch.setattr(install, '_publish', interfere)
    with pytest.raises(ValueError, match='备份'):
        install.apply(incoming, 'KK', plan['planHash'], overwrite='silent')
    assert path.read_bytes() == (b'edited by user' if situation == 'modified' else original)
    assert other.read_bytes() == (b'created by user' if situation == 'new_file' else second)
    batch, = (root / '.kktools-backups').iterdir()
    assert (batch / 'UserData/chara/female/card.png.bak').read_bytes() == original
    assert (batch / 'UserData/chara/female/second.png.bak').read_bytes() == second
    assert not list(root.glob('.kktools-import-*'))


def test_backup_area_must_stay_outside_sideloader(game):
    incoming, root, path = _pair(game)
    original = path.read_bytes()
    cfg = root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg'
    cfg.parent.mkdir(parents=True)
    cfg.write_text('Additional Mods Directory = .kktools-backups', encoding='utf-8')
    with pytest.raises(ValueError, match='备份目录'):
        install.preview(incoming, 'KK', overwrite='silent')
    assert path.read_bytes() == original and not (root / '.kktools-backups').exists()


@pytest.mark.parametrize('when', ['after_check', 'after_backup'])
def test_overwrite_races_preserve_the_actual_original(game, monkeypatch, when):
    incoming, root, path = _pair(game)
    token = install.preview(incoming, 'KK', overwrite='silent')['planHash']
    publish = install._publish

    def race(temp, dest):
        if temp == path and when == 'after_check':
            path.write_bytes(_character(b'Edited'))
        publish(temp, dest)
        if temp == path and when == 'after_backup':
            staged, = root.glob('.kktools-import-*/0.part')
            stamp = staged.stat()
            staged.write_bytes(_character(b'Edited'))
            os.utime(staged, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

    monkeypatch.setattr(install, '_publish', race)
    with pytest.raises(ValueError, match='备份'):
        install.apply(incoming, 'KK', token, overwrite='silent')
    backup, = (root / '.kktools-backups').glob('*/UserData/chara/female/card.png.bak')
    expected = _character(b'Edited' if when == 'after_check' else b'Before')
    assert path.read_bytes() == backup.read_bytes() == expected
    assert not path.samefile(backup)


def test_duplicate_reuses_new_content_of_planned_overwrite(game):
    incoming, _, path = _pair(game)
    (incoming / 'duplicate.png').write_bytes(_character(b'Ishtar'))
    plan = install.preview(incoming, 'KK', overwrite='ask')
    assert [r['action'] for r in plan['files']] == ['overwrite', 'duplicate']
    assert all(r['destination'] == str(path) for r in plan['files'])
    result = install.apply(incoming, 'KK', plan['planHash'], overwrite='ask', overwrite_confirmed=True)
    assert result['copied'] == result['overwritten'] == result['duplicates'] == 1
    assert path.read_bytes() == _character(b'Ishtar')
