"""配布包安装完成后的共享 Mod 索引。所有游戏和仓库均为测试副本。"""
import os
import threading
from pathlib import Path

import pytest

from core import mod_index, settings, write_guard
from test_distributions import _png
from test_resource_index import card, package, record
from test_workflow_extensions import finish
from web_bridge import KKToolsBridge


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, '_CONFIG_PATH', tmp_path / 'config.json')
    monkeypatch.setattr(settings, 'app_dir', lambda: tmp_path)
    monkeypatch.setattr(write_guard, '_process_names', lambda: [])
    (tmp_path / 'KK/mods').mkdir(parents=True)
    settings.save({'kk_game_dir': str(tmp_path / 'KK')})
    return KKToolsBridge()


def _install(bridge, source, mode='keep', game='KK'):
    args = str(source), game
    preview = finish(bridge, bridge.start_distribution_preview(*args, mode))
    assert preview['status'] == 'done' and preview['result']['installCount'], preview
    result = finish(bridge, bridge.start_distribution_install(*args, preview['result']['planHash'], mode))
    assert result['status'] == 'done', result
    return result['result']


@pytest.mark.parametrize('cached', [False, True])
def test_install_refreshes_editor_share_and_persisted_index(bridge, tmp_path, cached, monkeypatch):
    previous = tmp_path / ('manual' if cached else 'KK/mods')
    previous.mkdir(exist_ok=True)
    package(previous / 'old.zipmod', guid='existing')
    if cached:
        assert bridge.scan_mods([str(previous)])['ok']
        monkeypatch.setattr(mod_index, 'iter_mod_files', lambda dirs: pytest.fail('不应重新扫描其他目录'))
    source = tmp_path / 'new.zipmod'
    package(source)
    path = tmp_path / 'a.png'
    card(path, [record(), record('existing')], thumbnail=_png())
    assert 'X' in bridge.check_card_mods(str(path))['data']['missing']

    result = _install(bridge, source)
    assert result['copied'] == 1 and 'indexWarning' not in result
    for obj in (bridge, KKToolsBridge()):
        assert obj.check_card_mods(str(path))['data']['missing'] == []
        assert {item['guid'] for item in obj.get_cached_mods()['data']['items']} == {'X', 'existing'}
    out = tmp_path / 'share'
    exported = finish(bridge, bridge.start_share_export({'cardPaths': [str(path)], 'outDir': str(out)}))
    assert exported['result']['report']['copied_mods'] == ['X', 'existing']
    assert next(out.rglob('new.zipmod')).read_bytes() == source.read_bytes()


def test_explicit_rescan_does_not_reuse_same_guid_outside_scope(bridge, tmp_path):
    selected = tmp_path / 'manual'
    selected.mkdir()
    package(selected / 'old.zipmod', version='1')
    assert bridge.scan_mods([str(selected)])['ok']
    source = tmp_path / 'new.zipmod'
    package(source, version='2')
    _install(bridge, source)
    assert bridge.get_cached_mods()['data']['items'][0]['version'] == '2'
    rescanned = finish(bridge, bridge.start_scan_mods([str(selected)]))
    item, = rescanned['result']['items']
    assert item['path'] == str(selected / 'old.zipmod') and item['version'] == '1'


def test_dual_updates_both_mod_paths(bridge, tmp_path):
    kks = tmp_path / 'KKS'
    kks.mkdir()
    settings.set_value('kks_game_dir', str(kks))
    source = tmp_path / 'source'
    source.mkdir()
    package(source / 'one.zipmod', guid='one')
    package(source / 'two.zipmod', guid='two', game='KKS')
    result = _install(bridge, source, game='BOTH')
    assert result['copied'] == 2 and 'indexWarning' not in result
    cached = KKToolsBridge()._ensure_mod_index()
    assert cached.get('one').path == str(tmp_path / 'KK/mods/KKTools/one.zipmod')
    assert cached.get('two').path == str(kks / 'mods/KKTools/two.zipmod')


def test_overwrite_rereads_same_size_and_timestamp(bridge, tmp_path, monkeypatch):
    target = tmp_path / 'KK/mods/KKTools/item.zipmod'
    target.parent.mkdir()
    package(target, version='1')
    source = tmp_path / target.name
    package(source, version='2')
    assert source.stat().st_size == target.stat().st_size
    assert bridge.scan_mods()['ok']
    previous = bridge._ensure_mod_index()
    old = previous.files[str(target)]
    refresh = bridge._index_installed_mods

    def same_time(paths):
        os.utime(target, (old[0], old[0]))
        refresh(paths)

    monkeypatch.setattr(bridge, '_index_installed_mods', same_time)
    assert _install(bridge, source, 'silent')['overwritten'] == 1
    assert previous.get('X').version == '1'
    assert KKToolsBridge().get_cached_mods()['data']['items'][0]['version'] == '2'
    assert bridge.scan_mods()['data']['items'][0]['version'] == '2'


def test_failed_cache_replace_keeps_successful_install_and_old_json(bridge, tmp_path, monkeypatch):
    package(tmp_path / 'KK/mods/first.zipmod', guid='first')
    assert bridge.scan_mods()['ok']
    source = tmp_path / 'new.zipmod'
    package(source)
    cache = tmp_path / 'mod_index.json'
    old = cache.read_bytes()
    replace = Path.replace

    def fail(path, target):
        if target == cache:
            raise OSError('cache busy')
        return replace(path, target)

    monkeypatch.setattr(Path, 'replace', fail)
    result = _install(bridge, source)
    assert 'cache busy' in result['indexWarning'] and cache.read_bytes() == old
    assert bridge.get_cached_mods()['data']['total'] == 2
    assert (tmp_path / 'KK/mods/KKTools/new.zipmod').read_bytes() == source.read_bytes()


def test_earlier_scan_cannot_overwrite_installed_index(bridge, tmp_path, monkeypatch):
    package(tmp_path / 'KK/mods/first.zipmod', guid='first')
    source = tmp_path / 'new.zipmod'
    package(source)
    scanned, resume, installed = threading.Event(), threading.Event(), threading.Event()
    build = mod_index.ModIndex.build
    refresh = bridge._index_installed_mods

    def hold_scan(index, *args, **kwargs):
        build(index, *args, **kwargs)
        scanned.set()
        assert resume.wait(10)
        return index

    def after_install(paths):
        installed.set()
        refresh(paths)

    monkeypatch.setattr(mod_index.ModIndex, 'build', hold_scan)
    monkeypatch.setattr(bridge, '_index_installed_mods', after_install)
    scan = bridge.start_scan_mods()
    try:
        assert scanned.wait(10)
        preview = finish(bridge, bridge.start_distribution_preview(str(source), 'KK'))
        install = bridge.start_distribution_install(str(source), 'KK', preview['result']['planHash'])
        assert installed.wait(10)
    finally:
        resume.set()
    assert finish(bridge, scan)['status'] == 'done'
    assert finish(bridge, install)['status'] == 'done'
    for obj in (bridge, KKToolsBridge()):
        assert obj.get_cached_mods()['data']['total'] == 2


def test_blocked_plan_is_never_authorized(bridge, tmp_path, monkeypatch):
    from core import distribution_install

    source = str(tmp_path)
    plan = dict(planHash='blocked', installCount=1, overwriteCount=0, conversions=[], installBlocked=True)
    monkeypatch.setattr(distribution_install, 'preview', lambda *a, **kw: plan)
    assert finish(bridge, bridge.start_distribution_preview(source, 'KK'))['status'] == 'done'
    assert not bridge.start_distribution_install(source, 'KK', 'blocked')['ok']
