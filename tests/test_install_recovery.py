"""合成两套游戏中的同名 Mod，验证暂存和失败恢复。"""
import errno
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import distribution_install as install
from test_distributions import _zip


@pytest.fixture
def upgrades(tmp_path, monkeypatch):
    source = tmp_path / 'incoming'
    source.mkdir()
    roots = {game: tmp_path / game for game in ('KK', 'KKS')}
    originals = {}
    for guid in ('a', 'b'):
        manifest = f'<manifest><guid>{guid}</guid></manifest>'
        name = f'{guid}.zipmod'
        (source / name).write_bytes(_zip({'manifest.xml': manifest, 'abdata/file.unity3d': b'new'}))
        for game, root in roots.items():
            dest = root / 'mods/KKTools' / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            payload = (game + guid).encode() * 2048
            originals[dest] = _zip({'manifest.xml': manifest, 'abdata/file.unity3d': payload})
            dest.write_bytes(originals[dest])
    config = {game.lower() + '_game_dir': str(root) for game, root in roots.items()}
    monkeypatch.setattr(install.settings, 'load', lambda: config)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return source, roots, originals


@pytest.mark.parametrize('game', ['KK', 'BOTH'])
@pytest.mark.parametrize('shortage', [1, 0])
def test_same_volume_reserves_all_restore_copies_before_staging(upgrades, monkeypatch, game, shortage):
    source, roots, originals = upgrades
    selected = {p: data for p, data in originals.items() if game == 'BOTH' or p.is_relative_to(roots[game])}
    plan = install.preview(source, game, overwrite='silent')
    assert plan['overwriteCount'] == len(selected)
    required = plan['installBytes'] + sum(map(len, selected.values()))
    monkeypatch.setattr(install.shutil, 'disk_usage', lambda _: SimpleNamespace(free=required - shortage))
    if shortage:
        monkeypatch.setattr(install, '_stage', lambda *args: pytest.fail('空间不足，不能开始暂存'))
        with pytest.raises(ValueError, match='空间不足.*回滚'):
            install.apply(source, game, plan['planHash'], overwrite='silent')
        assert all(p.read_bytes() == data for p, data in originals.items())
        assert all(not list(root.glob('.kktools-*')) for root in roots.values())
    else:
        result = install.apply(source, game, plan['planHash'], overwrite='silent')
        assert result['overwritten'] == len(selected)
        assert all(p.read_bytes() == (source / p.name).read_bytes() for p in selected)


@pytest.mark.parametrize(('failure', 'reason'), [
    ('space', 'disk full'), ('corrupt', '校验失败'), ('concurrent', '目标已被占用'),
])
def test_partial_restore_reports_path_and_keeps_both_backups(upgrades, monkeypatch, failure, reason):
    source, roots, originals = upgrades
    plan = install.preview(source, 'BOTH', overwrite='silent')
    failed = roots['KKS'] / 'mods/KKTools/b.zipmod'
    publish = install._publish
    copy = install.shutil.copyfileobj

    def fail_publication(temp, dest):
        if dest == failed and temp.name == '1.part':
            if failure == 'concurrent':
                dest.write_bytes(b'user file')
            raise OSError('publish failed')
        publish(temp, dest)

    def fail_restore(src, dst):
        backup = Path(src.name)
        if backup.is_relative_to(roots['KKS']) and backup.name == 'b.zipmod.bak':
            if failure == 'space':
                raise OSError(errno.ENOSPC, 'disk full')
            if failure == 'corrupt':
                dst.write(b'corrupted')
                return
        copy(src, dst)

    monkeypatch.setattr(install, '_publish', fail_publication)
    monkeypatch.setattr(install.shutil, 'copyfileobj', fail_restore)
    with pytest.raises(ValueError, match='publish failed') as exc:
        install.apply(source, 'BOTH', plan['planHash'], overwrite='silent')
    message = str(exc.value)
    assert 'KKS 回滚未完成' in message and str(failed) in message and reason in message
    for root in roots.values():
        batch, = (root / '.kktools-backups').iterdir()
        assert str(batch) in message and not list(root.glob('.kktools-import-*'))
        for path, data in originals.items():
            if path.is_relative_to(root):
                backup = batch / path.relative_to(root).with_name(path.name + '.bak')
                assert backup.read_bytes() == data
                if path != failed:
                    assert path.read_bytes() == data and not path.samefile(backup)
    if failure == 'concurrent':
        assert failed.read_bytes() == b'user file'
    else:
        assert not failed.exists()


def test_rollback_reports_edited_new_file_without_claiming_a_backup(upgrades, tmp_path, monkeypatch):
    source, _, _ = upgrades
    root = tmp_path / 'empty'
    root.mkdir()
    monkeypatch.setattr(install.settings, 'load', lambda: {'kk_game_dir': str(root)})
    plan = install.preview(source, 'KK')
    first = root / 'mods/KKTools/a.zipmod'
    publish = install._publish

    def edit_before_failure(temp, dest):
        if dest.name == 'b.zipmod':
            first.write_bytes(b'user edit')
            raise OSError('publish failed')
        publish(temp, dest)

    monkeypatch.setattr(install, '_publish', edit_before_failure)
    with pytest.raises(ValueError, match='publish failed.*回滚未完成') as exc:
        install.apply(source, 'KK', plan['planHash'])
    assert str(first) in str(exc.value) and '备份' not in str(exc.value)
    assert first.read_bytes() == b'user edit'
