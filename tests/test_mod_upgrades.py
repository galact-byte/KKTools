"""同 GUID 版本选择、原路径升级及操作失败的保护。只使用合成游戏和配布包。"""
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from core import distribution_install as install
from test_distributions import _png
from test_resource_index import card, package, record


@pytest.fixture
def games(tmp_path, monkeypatch):
    source, kk, kks = (tmp_path / name for name in ('source', 'KK', 'KKS'))
    source.mkdir()
    for root in (kk, kks):
        (root / 'mods/KKTools').mkdir(parents=True)
    cfg = {'kk_game_dir': str(kk), 'kks_game_dir': str(kks), 'mod_dirs': []}
    monkeypatch.setattr(install.settings, 'load', lambda: cfg)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return source, kk, kks


def _backup(root, dest):
    batch, = (root / '.kktools-backups').iterdir()
    return batch / dest.relative_to(root).with_name(dest.name + '.bak')


@pytest.mark.parametrize('slots', [(101,), (102,), (103,), (101, 103, 101)])
def test_upgrade_warning_is_specific_to_lost_references(games, slots):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, slots=(101, 102), version='1.0')
    package(source / 'latest.zipmod', slots=(102, 103), version='2.0')
    card(source / 'card.png', [record(slot=s, outfit=i) for i, s in enumerate(slots)], thumbnail=_png())
    plan = install.preview(source, 'KK')
    by_kind = {r['kind']: r for r in plan['files']}
    mod, character = by_kind['mod'], by_kind['character']
    assert not plan['installBlocked'] and not character['conflicts']
    assert mod['versionWarnings'][0] == 'modX需要升级为2.0版本，请检查其他卡片的兼容性'
    assert character['action'] == 'copy'
    if 101 in slots:
        warning = 'Mod冲突，卡片引用了Mod：X的旧版本物品，但该物品在新版本2.0中缺失，请手动修复'
        assert character['versionWarnings'] == mod['versionWarnings'][1:] == [warning]
        assert character['removedItems'] == {'X': [[105, 101]]}
        assert mod['action'] == 'optional' and not mod['selected']
    else:
        assert not character.get('removedItems') and not character.get('versionWarnings')
        assert mod['action'] == 'overwrite' and mod['selected']


@pytest.mark.parametrize('name', ['old.zipmod', 'renamed.zipmod'])
def test_upgrade_keeps_original_path_and_backup_and_is_idempotent(games, name):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, version='1.9')
    package(source / name, version='v1.10')
    before, after = old.read_bytes(), (source / name).read_bytes()
    plan = install.preview(source, 'KK')
    row, = plan['files']
    assert row['action'] == 'overwrite' and row['destination'] == str(old)
    assert row['upgradeFrom'] == '1.9' and row['selected'] and row['choiceId'] and row['choiceLabel']
    assert plan['installCount'] == plan['overwriteCount'] == 1 and plan['installBytes'] == len(after)
    assert old.read_bytes() == before and not (root / '.kktools-backups').exists()

    result = install.apply(source, 'KK', plan['planHash'])
    assert result['copied'] == result['overwritten'] == 1
    assert _backup(root, old).read_bytes() == before
    assert _backup(root, old).is_relative_to(Path(result['backupRoot']))
    assert old.read_bytes() == (source / name).read_bytes() == after
    assert list(old.parent.iterdir()) == [old]
    again = install.preview(source, 'KK')
    assert again['files'][0]['action'] == 'duplicate' and not again['installCount']
    assert not install.apply(source, 'KK', again['planHash'])['copied']
    assert _backup(root, old).read_bytes() == before


def test_latest_numeric_source_wins_even_when_an_older_table_has_more_slots(games):
    source, root, _ = games
    card(source / 'card.png', [record(slot=1), record(slot=99, outfit=1)], thumbnail=_png())
    package(source / 'a.zipmod', slots=(1, 2), version='v1.9')
    package(source / 'b.zipmod', slots=(1,), version='1.10')
    package(source / 'c.zipmod', slots=(1, 2), version='1.2')
    plan = install.preview(source, 'KK')
    assert [r['path'] for r in plan['files'] if r['kind'] == 'mod' and r['action'] == 'copy'] == ['b.zipmod']
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert [p.name for p in (root / 'mods/KKTools').iterdir()] == ['b.zipmod']
    assert not install.preview(source, 'KK')['installCount']


def test_source_only_versions_warn_when_latest_lacks_a_previously_available_item(games):
    source, root, _ = games
    card(source / 'card.png', [record(slot=2, outfit=1)], thumbnail=_png())
    package(source / 'prior.zipmod', slots=(1, 2), version='1')
    package(source / 'latest.zipmod', slots=(1,), version='2')
    plan = install.preview(source, 'KK')
    rows = {r['path']: r for r in plan['files']}
    assert rows['card.png']['versionWarnings'] and rows['card.png']['missing'] == ['X']
    latest = rows['latest.zipmod']
    assert latest['action'] == 'optional' and latest['selected'] is False
    choices = {latest['choiceId']: True}
    enabled = install.preview(source, 'KK', choices=choices)
    assert install.apply(source, 'KK', enabled['planHash'], choices=choices)['copied'] == 2
    assert [p.name for p in (root / 'mods/KKTools').iterdir()] == ['latest.zipmod']
    assert not (root / '.kktools-backups').exists()


@pytest.mark.parametrize('other', ['v2', '2-beta'])
def test_no_implicit_winner_for_ambiguous_or_unordered_source_versions(games, other):
    source, _, _ = games
    package(source / 'first.zipmod', version='2')
    package(source / 'second.zipmod', version=other, slots=(2,))
    plan = install.preview(source, 'KK')
    assert not plan['installCount'] and all(row['action'] == 'skip' for row in plan['files'])


def test_renamed_upgrade_cannot_grant_overwrite_to_another_guid(games):
    source, root, _ = games
    old = root / 'mods/KKTools/a.zipmod'
    package(old, guid='X', version='1')
    before = old.read_bytes()
    package(source / 'a.zipmod', guid='Y', version='2')
    package(source / 'b.zipmod', guid='X', version='2')
    plan = install.preview(source, 'KK')
    rows = {r['guid']: r for r in plan['files']}
    assert rows['X']['action'] == 'overwrite' and rows['X']['destination'] == str(old)
    numbered = old.with_name('a (2).zipmod')
    assert rows['Y']['action'] == 'copy' and rows['Y']['destination'] == str(numbered)
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert old.read_bytes() == (source / 'b.zipmod').read_bytes()
    assert numbered.read_bytes() == (source / 'a.zipmod').read_bytes()
    assert _backup(root, old).read_bytes() == before


def test_renamed_item_and_slot_absent_in_both_versions_do_not_warn(games):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, version='1')
    package(source / 'new.zipmod', version='2', slots=())
    with ZipFile(source / 'new.zipmod', 'a') as z:
        z.writestr('abdata/list/characustom/body.csv', '105\n0\nitems\nID,Name\n1,Renamed\n')
    card(source / 'card.png', [record(), record(slot=99, outfit=1)], thumbnail=_png())
    plan = install.preview(source, 'KK')
    rows = {r['kind']: r for r in plan['files']}
    assert not rows['character'].get('versionWarnings')
    assert rows['mod']['action'] == 'overwrite' and rows['mod']['selected']
    assert rows['character']['action'] == 'copy' and rows['character']['modSummary']['installing'] == 1
    assert not rows['character']['missing'] and not rows['character']['conflicts']


@pytest.mark.parametrize('version', ['1', '2'])
def test_blank_lines_do_not_hide_trailing_items(games, version):
    source, root, _ = games
    old, new = root / 'mods/KKTools/old.zipmod', source / 'new.zipmod'
    package(old, slots=() if version == '1' else (101, 102), version='1')
    package(new, slots=() if version == '2' else (102, 103), version='2')
    with ZipFile(old if version == '1' else new, 'a') as archive:
        archive.writestr('abdata/list/characustom/body.csv',
                         '105\n0\nitems\nID,Name\n102,Top\n\n,\n101,Other\n')
    card(source / 'card.png', [record(slot=101)], thumbnail=_png())
    rows = {r['kind']: r for r in install.preview(source, 'KK')['files']}
    assert bool(rows['character'].get('removedItems')) == (version == '1')
    assert rows['mod']['selected'] == (version == '2')


@pytest.mark.parametrize('bad_version', ['1', '2'])
def test_multiple_manifest_version_nodes_cannot_authorize_an_upgrade(games, bad_version):
    source, root, _ = games
    for version, dest in [('1', root / 'mods/KKTools/old.zipmod'), ('2', source / 'new.zipmod')]:
        extra = '<version>9</version>' if version == bad_version else ''
        package(dest, version=version, extra=extra)
    assert install.preview(source, 'KK', overwrite='silent')['installCount'] == 0


@pytest.mark.parametrize('external', [True, False])
def test_newer_read_only_installation_is_reused_in_dual_mode(games, external):
    source, root, _ = games
    directory = root.parent / 'extra' if external else root / 'mods/manual'
    directory.mkdir()
    if external:
        cfg = root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg'
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f'Additional Mods Directory = {directory}', encoding='utf-8')
    latest = directory / 'current.zipmod'
    package(latest, version='2', slots=(102, 103))
    before = latest.read_bytes()
    package(source / 'old.zipmod', version='1', slots=(101, 102))
    for slot in [101, 103]:
        card(source / f'{slot}.png', [record(slot=slot)], thumbnail=_png())
    plan = install.preview(source, 'BOTH')
    assert not plan['installBlocked'] and plan['installCount'] == 2 and not plan['overwriteCount']
    cards = {r['path']: r for r in plan['files'] if r['kind'] == 'character'}
    assert cards['101.png']['removedItems'] == {'X': [[105, 101]]}
    assert not cards['103.png'].get('versionWarnings') and cards['103.png']['modSummary']['installed'] == 1
    assert install.apply(source, 'BOTH', plan['planHash'])['copied'] == 2
    assert latest.read_bytes() == before and not (root / '.kktools-backups').exists()


def test_prior_opt_in_does_not_apply_to_a_newly_affected_card(games):
    source, root, _ = games
    package(root / 'mods/KKTools/old.zipmod', version='1', slots=(101, 102))
    package(source / 'new.zipmod', version='2', slots=(103,))
    card(source / 'a.png', [record(slot=101)], thumbnail=_png())
    first = install.preview(source, 'KK')
    key, = [r['choiceId'] for r in first['files'] if r['kind'] == 'mod']
    choices = {key: True}
    accepted = install.preview(source, 'KK', choices=choices)
    assert accepted['overwriteCount'] == 1
    card(source / 'b.png', [record(slot=102)], thumbnail=_png())
    current = install.preview(source, 'KK', choices=choices)
    assert not current['choices'] and not current['overwriteCount']
    with pytest.raises(ValueError, match='重新预览'):
        install.apply(source, 'KK', accepted['planHash'], choices=choices)


def test_only_cards_losing_an_old_category_and_slot_warn_and_require_upgrade_opt_in(games):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, slots=(1, 2), version='1')
    package(source / 'new.zipmod', slots=(1,), version='2')
    # 新包仍含编号 2，但类别不同，不能代替旧版上装。
    with ZipFile(source / 'new.zipmod', 'a') as z:
        z.writestr('abdata/list/characustom/bottom.csv', '106\n0\nitems\nID,Name\n2,Bottom\n')
    card(source / 'affected.png', [record(), record(slot=2, outfit=3)], thumbnail=_png())
    card(source / 'stable.png', [record(), record(slot=99, outfit=1)], thumbnail=_png())
    plan = install.preview(source, 'KK')
    rows = {r['path']: r for r in plan['files']}
    assert rows['affected.png']['versionWarnings'] and not rows['stable.png'].get('versionWarnings')
    assert rows['affected.png']['action'] == rows['stable.png']['action'] == 'copy'
    mod = rows['new.zipmod']
    assert mod['action'] == 'optional' and not mod['selected'] and not plan['overwriteCount']
    assert rows['affected.png']['modSummary']['installed'] == 1
    choices = {mod['choiceId']: True}
    enabled = install.preview(source, 'KK', choices=choices)
    assert enabled['overwriteCount'] == 1 and enabled['planHash'] != plan['planHash']
    assert install.apply(source, 'KK', enabled['planHash'], choices=choices)['overwritten'] == 1
    assert old.read_bytes() == (source / 'new.zipmod').read_bytes()


@pytest.mark.parametrize('case', ['manual', 'additional', 'two', 'repository', 'other_game', 'hardlink',
                                  'equal', 'unknown_old', 'unknown_new', 'newer_installed'])
def test_unsafe_upgrades_keep_existing_files_even_in_silent_mode(games, case):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    if case == 'manual':
        old = root / 'mods/manual/old.zipmod'
    elif case == 'additional':
        old = root.parent / 'external/old.zipmod'
        cfg = root / 'BepInEx/config/com.bepis.bepinex.sideloader.cfg'
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f'Additional Mods Directory = {old.parent}', encoding='utf-8')
    elif case == 'repository':
        install.settings.load()['mod_dirs'] = [str(old.parent)]
    old.parent.mkdir(parents=True, exist_ok=True)
    version = {'equal': '2', 'unknown_old': 'beta', 'newer_installed': '3'}.get(case, '1')
    package(old, version=version, game='KKS' if case == 'other_game' else 'KK')
    before = old.read_bytes()
    if case == 'two':
        (root / 'mods/second.zipmod').write_bytes(before)
    if case == 'hardlink':
        os.link(old, root / 'another')
    name = old.name if case == 'newer_installed' else 'new.zipmod'
    package(source / name, version='2-beta' if case == 'unknown_new' else '2', slots=(1, 2))
    plan = install.preview(source, 'KK', overwrite='silent')
    assert not plan['installCount'] and not plan['overwriteCount']
    assert not install.apply(source, 'KK', plan['planHash'], overwrite='silent')['copied']
    assert old.read_bytes() == before and not (root / '.kktools-backups').exists()


def test_declining_upgrade_binds_hash_and_keeps_card_with_installed_version(games):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, version='1')
    before = old.read_bytes()
    package(source / 'new.zipmod', version='2')
    card(source / 'card.png', [record()], thumbnail=_png())
    initial = install.preview(source, 'KK')
    key, = [r['choiceId'] for r in initial['files'] if r['kind'] == 'mod']
    choices = {key: False}
    plan = install.preview(source, 'KK', choices=choices)
    rows = {r['kind']: r for r in plan['files']}
    assert not rows['mod']['selected'] and rows['mod']['action'] == 'optional'
    assert rows['character']['modSummary']['installed'] == 1 and not plan['overwriteCount']
    assert plan['installCount'] == 1 and plan['planHash'] != initial['planHash']
    with pytest.raises(ValueError):
        install.apply(source, 'KK', initial['planHash'], choices=choices)
    with pytest.raises(ValueError):
        install.apply(source, 'KK', plan['planHash'])
    assert not (root / 'UserData').exists()
    assert install.apply(source, 'KK', plan['planHash'], choices=choices)['copied'] == 1
    assert old.read_bytes() == before and not (root / '.kktools-backups').exists()


def test_same_version_edit_after_preview_invalidates_upgrade(games):
    source, root, _ = games
    old = root / 'mods/KKTools/old.zipmod'
    package(old, version='1')
    package(source / 'new.zipmod', version='2')
    plan = install.preview(source, 'KK')
    stamp = old.stat()
    package(old, version='1', slots=(2,))
    os.utime(old, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    edited = old.read_bytes()
    assert len(edited) == stamp.st_size
    with pytest.raises(ValueError):
        install.apply(source, 'KK', plan['planHash'])
    assert old.read_bytes() == edited and not (root / '.kktools-backups').exists()


@pytest.mark.parametrize('fail_second', [False, True])
def test_dual_upgrades_are_independent_choices_with_shared_rollback(games, monkeypatch, fail_second):
    source, kk, kks = games
    first, second = kk / 'mods/KKTools/one.zipmod', kks / 'mods/KKTools/two.zipmod'
    package(first, version='1')
    package(second, game='KKS', version='1.1')
    package(source / 'new.zipmod', game='', version='2')
    before = {p: p.read_bytes() for p in (first, second)}
    plan = install.preview(source, 'BOTH')
    keys = {r['installGame']: r['choiceId'] for r in plan['files']}
    assert plan['overwriteCount'] == 2 and keys['KK'] != keys['KKS']
    if fail_second:
        publish = install._publish

        def fail_later(temp, dest):
            if dest == second and temp.name == '0.part':
                assert first.read_bytes() == (source / 'new.zipmod').read_bytes()
                raise OSError('second game failure')
            publish(temp, dest)

        monkeypatch.setattr(install, '_publish', fail_later)
        with pytest.raises(ValueError, match='second game failure'):
            install.apply(source, 'BOTH', plan['planHash'])
        assert _backup(kk, first).read_bytes() == before[first]
        assert second.read_bytes() == before[second]
    else:
        choices = {keys['KK']: False, keys['KKS']: True}
        plan = install.preview(source, 'BOTH', choices=choices)
        assert plan['overwriteCount'] == 1 and not plan['installBlocked']
        result = install.apply(source, 'BOTH', plan['planHash'], choices=choices)
        assert set(result['backupRoots']) == {'KKS'} and not (kk / '.kktools-backups').exists()
        assert second.read_bytes() == (source / 'new.zipmod').read_bytes()
    assert _backup(kks, second).read_bytes() == before[second] and first.read_bytes() == before[first]
    assert all(not list(root.glob('.kktools-import-*')) for root in (kk, kks))
