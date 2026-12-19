"""安装端只接受由本桥接预览并规范化后的逐项选择。"""
import pytest

from core import distribution_install, settings, write_guard
from test_distributions import _png
from test_resource_index import card, package, record
from test_workflow_extensions import finish
from web_bridge import KKToolsBridge


@pytest.mark.parametrize('select_upgrade', [True, False])
def test_install_obeys_revised_choice_and_rejects_first_preview(tmp_path, monkeypatch, select_upgrade):
    monkeypatch.setattr(settings, 'app_dir', lambda: tmp_path)
    monkeypatch.setattr(settings, '_CONFIG_PATH', tmp_path / 'config.json')
    monkeypatch.setattr(write_guard, 'ensure_stopped', lambda: None)
    root, source = tmp_path / 'KK', tmp_path / 'source'
    old = root / 'mods/KKTools/original.zipmod'
    old.parent.mkdir(parents=True)
    source.mkdir()
    settings.save({'kk_game_dir': str(root)})
    package(old, version='1', slots=(1, 2))
    package(source / 'new.zipmod', version='2')
    # 引用新版缺少的物品时默认不升级，另外一种情况默认升级。
    card(source / 'test.png', [record(slot=2 if select_upgrade else 1)], thumbnail=_png())
    previous = old.read_bytes()
    bridge = KKToolsBridge()
    assert bridge.scan_mods()['ok']
    args = (str(source), 'KK')
    initial = finish(bridge, bridge.start_distribution_preview(*args))['result']
    row, = [r for r in initial['files'] if r['kind'] == 'mod']
    assert row['selected'] is not select_upgrade
    choices = {row['choiceId']: select_upgrade}
    current = finish(bridge, bridge.start_distribution_preview(*args, 'keep', [], choices))['result']
    assert current['choices'] == choices and current['planHash'] != initial['planHash']
    assert not bridge.start_distribution_install(*args, initial['planHash'])['ok']
    done = finish(bridge, bridge.start_distribution_install(*args, current['planHash']))
    assert done['status'] == 'done', done
    assert done['result'].get('unselected', 0) == int(not select_upgrade)
    assert (root / 'UserData/chara/female/test.png').is_file()
    assert old.read_bytes() == ((source / 'new.zipmod').read_bytes() if select_upgrade else previous)
    cached, = KKToolsBridge().get_cached_mods()['data']['items']
    assert cached['path'] == str(old)
    assert cached['version'] == ('2' if select_upgrade else '1')


def test_choices_are_normalized_and_bound_to_a_single_review(monkeypatch):
    bridge = KKToolsBridge()
    calls = []

    def preview(path, game, report, cancel, *, conversions, choices, overwrite):
        calls.append((conversions, choices))
        # 重算后已不再适用的选项不会进入确认过的计划。
        return dict(planHash=str(len(calls)), installCount=1, overwriteCount=1, conversions=conversions,
                    choices={'card': choices['card']}, files=[])

    def apply(path, game, plan_hash, report, *, conversions, choices, overwrite, overwrite_confirmed):
        assert overwrite == 'ask' and overwrite_confirmed
        calls.append((conversions, choices))
        return {'copied': 1, 'overwritten': 1}

    monkeypatch.setattr(distribution_install, 'preview', preview)
    monkeypatch.setattr(distribution_install, 'apply', apply)
    args = ('package', 'KK')
    first = finish(bridge, bridge.start_distribution_preview(*args, 'ask', [], {'card': False}))['result']
    selected = {'card': True, 'old-mod': False}
    second = finish(bridge, bridge.start_distribution_preview(*args, 'ask', ['convert'], selected))['result']
    assert calls == [([], {'card': False}), (['convert'], selected)]
    assert not bridge.start_distribution_install(*args, first['planHash'], 'ask', True)['ok']
    assert not bridge.start_distribution_install(*args, second['planHash'], 'ask', False)['ok']
    selected['card'] = False
    second['choices']['card'] = False
    result = finish(bridge, bridge.start_distribution_install(*args, second['planHash'], 'ask', True))
    assert result['status'] == 'done'
    assert calls[-1] == (['convert'], {'card': True})
    assert not bridge.start_distribution_install(*args, second['planHash'], 'ask', True)['ok']


@pytest.mark.parametrize('choices', [[], 'bad', {'card': 1}, {'mod': 'false'}, {'': False}, {1: True}])
def test_invalid_choice_invalidates_previous_preview(monkeypatch, choices):
    bridge = KKToolsBridge()
    plan = dict(planHash='old', installCount=1, overwriteCount=0, conversions=[], files=[])
    monkeypatch.setattr(distribution_install, 'preview', lambda *args, **kw: plan)
    assert finish(bridge, bridge.start_distribution_preview('package', 'KK'))['status'] == 'done'
    assert not bridge.start_distribution_preview('package', 'KK', choices=choices)['ok']
    assert not bridge.start_distribution_install('package', 'KK', 'old')['ok']
