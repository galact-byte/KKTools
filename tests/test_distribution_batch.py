"""双目标批次的预检、转换、同卷空间和跨游戏回滚。所有来源和游戏目录均为合成数据。"""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import distribution_install as install
from core.kk_card import write_cs_string
from test_distributions import _zip
from test_kk_card import _build_synthetic_card


def _card(game, name):
    data = _build_synthetic_card()[0].replace(b'Ishtar', name)
    if game == 'KKS':
        data = data.replace(write_cs_string('【KoiKatuChara】'), write_cs_string('【KoiKatuCharaSun】'))
    return data


@pytest.fixture
def batch(tmp_path, monkeypatch):
    source = tmp_path / 'source'
    source.mkdir()
    roots, files, new, old = {}, {}, {}, {}
    for game in ('KK', 'KKS'):
        root = roots[game] = tmp_path / game
        root.mkdir()
        files[game] = root / 'UserData/chara/female' / f'{game}.png'
        new[game] = _card(game, b'Latest')
        old[game] = _card(game, b'Before')
        (source / files[game].name).write_bytes(new[game])
    cfg = {'kk_game_dir': str(roots['KK']), 'kks_game_dir': str(roots['KKS']), 'mod_dirs': []}
    monkeypatch.setattr(install.settings, 'load', lambda: cfg)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return SimpleNamespace(source=source, roots=roots, files=files, new=new, old=old)


def _existing(batch, game):
    path = batch.files[game]
    path.parent.mkdir(parents=True)
    path.write_bytes(batch.old[game])


def _backup(root, dest):
    batch, = (root / '.kktools-backups').iterdir()
    return batch / dest.relative_to(root).with_name(dest.name + '.bak')


@pytest.mark.parametrize('replace', [(), ('KK',), ('KK', 'KKS')])
def test_both_returns_per_game_roots_and_persistent_backups(batch, replace):
    for game in replace:
        _existing(batch, game)
    plan = install.preview(batch.source, 'BOTH', overwrite='ask')
    assert plan['installCount'] == 2 and plan['overwriteCount'] == len(replace)
    assert plan['installBytes'] == sum(map(len, batch.new.values()))
    calls = []

    def progress(current, total, message):
        if message.startswith('校验'):
            calls.append((current, total))

    if replace:
        with pytest.raises(ValueError, match='确认'):
            install.apply(batch.source, 'BOTH', plan['planHash'], overwrite='ask')
    result = install.apply(batch.source, 'BOTH', plan['planHash'], progress, overwrite='ask',
                           overwrite_confirmed=bool(replace))
    assert calls == [(1, 2), (2, 2)]
    assert result['targetRoot'] == '' and result['targetRoots'] == {g: str(r) for g, r in batch.roots.items()}
    assert result['copied'] == 2 and result.get('overwritten', 0) == len(replace)
    assert set(result.get('backupRoots', {})) == set(replace)
    for game, dest in batch.files.items():
        assert dest.read_bytes() == batch.new[game] == (batch.source / dest.name).read_bytes()
        assert not list(batch.roots[game].glob('.kktools-import-*'))
        if game in replace:
            backup = _backup(batch.roots[game], dest)
            assert backup.is_relative_to(Path(result['backupRoots'][game]))
            assert backup.read_bytes() == batch.old[game]
    assert install.preview(batch.source, 'BOTH', overwrite='ask')['installCount'] == 0


def test_same_volume_requires_space_for_both_targets_before_staging(batch, monkeypatch):
    plan = install.preview(batch.source, 'BOTH')
    free = sum(map(len, batch.new.values())) - 1
    assert free > max(map(len, batch.new.values()))
    monkeypatch.setattr(install.shutil, 'disk_usage', lambda _: SimpleNamespace(free=free))
    monkeypatch.setattr(install, '_stage', lambda *args: pytest.fail('空间不足时不应开始暂存'))
    with pytest.raises(ValueError, match='空间不足'):
        install.apply(batch.source, 'BOTH', plan['planHash'])
    assert all(not list(root.iterdir()) for root in batch.roots.values())


@pytest.mark.parametrize('change', ['destination', 'staged'])
def test_second_target_must_pass_preflight_before_first_write(batch, monkeypatch, change):
    plan = install.preview(batch.source, 'BOTH')
    stage = install._stage

    def tamper(source, copies, work, progress, event):
        rows = stage(source, copies, work, progress, event)
        if work.parent == batch.roots['KKS']:
            temp, dest, *_ = rows[0]
            if change == 'destination':
                dest.parent.mkdir(parents=True)
                dest.write_bytes(b'concurrent')
            else:
                st = temp.stat()
                temp.write_bytes(batch.old['KKS'])
                os.utime(temp, ns=(st.st_atime_ns, st.st_mtime_ns))
        return rows

    monkeypatch.setattr(install, '_stage', tamper)
    monkeypatch.setattr(install, '_publish', lambda *_: pytest.fail('全部目标预检通过前不能发布'))
    with pytest.raises(ValueError, match='预览'):
        install.apply(batch.source, 'BOTH', plan['planHash'])
    assert not batch.files['KK'].exists()
    if change == 'destination':
        assert batch.files['KKS'].read_bytes() == b'concurrent'
    assert all(not list(root.glob('.kktools-import-*')) for root in batch.roots.values())


@pytest.mark.parametrize('failure', ['new', 'overwrite', 'concurrent'])
def test_second_target_failure_rolls_back_both_games(batch, monkeypatch, failure):
    if failure != 'new':
        for game in batch.roots:
            _existing(batch, game)
    plan = install.preview(batch.source, 'BOTH', overwrite='silent')
    publish = install._publish
    first, second = batch.files.values()
    attempted = []

    def fail_second(temp, dest):
        if dest == second and temp.name == '0.part':
            assert first.read_bytes() == batch.new['KK']
            attempted.append(dest)
            if failure == 'concurrent':
                first.write_bytes(b'edited after publication')
                second.write_bytes(b'new user file')
            raise OSError('second write failed')
        publish(temp, dest)

    monkeypatch.setattr(install, '_publish', fail_second)
    with pytest.raises((OSError, ValueError), match='second write failed'):
        install.apply(batch.source, 'BOTH', plan['planHash'], overwrite='silent')
    assert attempted == [second]
    for game, root in batch.roots.items():
        assert not list(root.glob('.kktools-import-*'))
        assert (batch.source / batch.files[game].name).read_bytes() == batch.new[game]
        if failure == 'new':
            assert not list(root.iterdir())
        else:
            assert _backup(root, batch.files[game]).read_bytes() == batch.old[game]
            if failure == 'overwrite':
                assert batch.files[game].read_bytes() == batch.old[game]
    if failure == 'concurrent':
        assert first.read_bytes() == b'edited after publication'
        assert second.read_bytes() == b'new user file'


@pytest.mark.parametrize('changed', ['none', 'input', 'output'])
def test_converted_member_requires_source_and_output_hashes(batch, monkeypatch, changed):
    original = batch.new['KK']
    converted = batch.new['KKS']
    archive = batch.source / 'package.zip'
    archive.write_bytes(_zip({'nested/card.png': original}))
    work = batch.roots['KKS'] / 'stage'
    work.mkdir()
    row = dict(source=str(archive), path='nested/card.png', destination=str(batch.files['KKS']),
               convertedFrom='KK', game='KKS', installGame='KKS', bytes=len(converted),
               originalSha256=hashlib.sha256(batch.old['KK'] if changed == 'input' else original).hexdigest(),
               sha256=hashlib.sha256(converted).hexdigest())
    calls = []

    def convert(raw, game):
        calls.append((raw, game))
        return batch.old[game] if changed == 'output' else converted

    monkeypatch.setattr(install, '_converted_bytes', convert)
    if changed == 'none':
        staged, = install._stage(archive, [row], work, None, None)
        assert staged[0].read_bytes() == converted and staged[1] == batch.files['KKS']
    else:
        with pytest.raises(ValueError, match='预览'):
            install._stage(archive, [row], work, None, None)
    assert calls == ([] if changed == 'input' else [(original, 'KKS')])
    assert not batch.files['KKS'].exists()
