"""损坏的 UAR 引用仅允许逐卡确认后复制。全部来源和目标均为合成数据。"""
import pytest

from core import distribution_install as install, kk_card
from test_distributions import _coordinate, _mod, _png
from test_resource_index import UAR, card, pack, package, record


WARNING = 'UAR数据存在问题，可能会导致游戏崩溃，请谨慎安装。'


@pytest.fixture
def games(tmp_path, monkeypatch):
    source, kk, kks = (tmp_path / name for name in ('incoming', 'KK', 'KKS'))
    for path in (source, kk, kks):
        path.mkdir()
    cfg = {'kk_game_dir': str(kk), 'kks_game_dir': str(kks), 'mod_dirs': []}
    monkeypatch.setattr(install.settings, 'load', lambda: cfg)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return source, kk, kks


def _optional(row):
    assert row['notRecommended'] is True and row['installWarning'] == WARNING
    assert row['action'] == 'optional' and row['selected'] is False
    assert row['choiceId'] and row['choiceLabel']
    return row['choiceId']


@pytest.mark.parametrize('extensions', [
    pytest.param({}, id='no-kkex'),
    pytest.param({'other': [1, {}]}, id='no-uar'),
    pytest.param({UAR: [1, {}]}, id='no-list'),
    pytest.param({UAR: [1, {'info': []}]}, id='empty-list'),
    pytest.param({UAR: [1, {'info': [pack({'ModID': 'X', 'Property': 'CustomPart',
                                          'CategoryNo': 0, 'Slot': 0})]}]}, id='no-local-slot'),
])
def test_absent_or_empty_uar_does_not_require_confirmation(games, extensions):
    source, kk, _ = games
    path = source / 'card.png'
    card(path, thumbnail=_png(), **extensions)
    plan = install.preview(source, 'KK')
    row, = plan['files']
    assert row['action'] == 'copy'
    assert not any(row.get(k) for k in ('installWarning', 'notRecommended', 'choiceId'))
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1
    assert (kk / 'UserData/chara/female/card.png').read_bytes() == path.read_bytes()


@pytest.mark.parametrize('field', ['ModID', 'Property', 'CategoryNo', 'Slot'])
def test_one_missing_required_field_vetoes_the_whole_card(games, field):
    source, _, _ = games
    ref = {'ModID': 'X', 'Property': 'CustomPart', 'CategoryNo': 105, 'Slot': 1}
    del ref[field]
    card(source / 'card.png', [record(), pack(ref)], thumbnail=_png())
    row, = install.preview(source, 'KK')['files']
    _optional(row)
    assert len(row['refs']) == 1 and row['errors']


@pytest.mark.parametrize('extensions', [
    {UAR: 'invalid'}, {UAR: [1, 'invalid']},
    {'EC.Core.Sideloader.UniversalAutoResolver': [1, {'info': [record()]}],
     UAR: [1, {'info': [b'invalid']}]},
])
def test_malformed_uar_is_not_hidden_by_a_legacy_entry(games, extensions):
    source, _, _ = games
    card(source / 'card.png', thumbnail=_png(), **extensions)
    _optional(install.preview(source, 'KK')['files'][0])


def test_kkex_payload_with_bad_format_is_distinct_from_a_missing_extension(games):
    source, _, _ = games
    path = source / 'card.png'
    card(path, [record()], thumbnail=_png())
    original = kk_card.KoikatuCard.load(path)
    original.blocks['KKEx'] = b'\xc1'  # MessagePack 保留字节
    original._dirty = True
    path.write_bytes(original.to_bytes())
    row, = install.preview(source, 'KK')['files']
    _optional(row)
    assert '无法读取 UAR' in row['errors'][0] and '（）' not in row['errors'][0]


def _invalid_record(**changes):
    fields = dict(ModID='X', Property='ChaFileClothes.ClothesTop', CategoryNo=105, Slot=1)
    fields.update(changes)
    return [pack(fields)]


@pytest.mark.parametrize('info', [
    pytest.param([b'invalid'], id='broken-record'),
    pytest.param('invalid', id='broken-list'),
    pytest.param(_invalid_record(ModID=''), id='ModID'),
    pytest.param(_invalid_record(Property=' '), id='Property'),
    pytest.param(_invalid_record(CategoryNo=-1), id='CategoryNo'),
    pytest.param(_invalid_record(Slot='1'), id='Slot'),
])
def test_damaged_uar_requires_an_explicit_choice_bound_to_the_preview(games, info):
    source, kk, _ = games
    path = source / 'card.png'
    card(path, info, thumbnail=_png())
    original = path.read_bytes()
    initial = install.preview(source, 'KK')
    row, = initial['files']
    choices = {_optional(row): True}
    assert initial['installCount'] == initial['installBytes'] == initial['overwriteCount'] == 0
    assert not install.apply(source, 'KK', initial['planHash'])['copied']
    selected = install.preview(source, 'KK', choices=choices)
    chosen, = selected['files']
    assert chosen['selected'] is True and chosen['action'] == 'copy'
    assert selected['installBytes'] == len(original) and selected['planHash'] != initial['planHash']
    with pytest.raises(ValueError):
        install.apply(source, 'KK', initial['planHash'], choices=choices)
    with pytest.raises(ValueError):
        install.apply(source, 'KK', selected['planHash'])
    assert not list(kk.iterdir())
    assert install.apply(source, 'KK', selected['planHash'], choices=choices)['copied'] == 1
    assert (kk / 'UserData/chara/female/card.png').read_bytes() == path.read_bytes() == original


def test_partial_uar_does_not_install_by_default_or_block_a_good_card(games):
    source, kk, _ = games
    card(source / 'bad.png', [record('first'), b'invalid', record('last')], thumbnail=_png())
    card(source / 'good.png', [record('first')], thumbnail=_png())
    plan = install.preview(source, 'KK', overwrite='silent')
    rows = {r['path']: r for r in plan['files']}
    _optional(rows['bad.png'])
    assert [ref['guid'] for ref in rows['bad.png']['refs']] == ['first', 'last']
    assert rows['good.png']['action'] == 'copy' and not rows['good.png'].get('notRecommended')
    assert install.apply(source, 'KK', plan['planHash'], overwrite='silent')['copied'] == 1
    folder = kk / 'UserData/chara/female'
    assert not (folder / 'bad.png').exists()
    assert (folder / 'good.png').read_bytes() == (source / 'good.png').read_bytes()


def test_prior_consent_cannot_authorize_a_changed_card(games):
    source, kk, _ = games
    path = source / 'card.png'
    card(path, [b'invalid'], thumbnail=_png())
    choices = {_optional(install.preview(source, 'KK')['files'][0]): True}
    selected = install.preview(source, 'KK', choices=choices)
    card(path, [b'damaged'], thumbnail=_png())
    with pytest.raises(ValueError):
        install.apply(source, 'KK', selected['planHash'], choices=choices)
    assert not list(kk.iterdir())


def test_only_dependencies_of_selected_cards_can_trigger_installation(games, monkeypatch):
    source, kk, _ = games
    monkeypatch.setattr(install, 'inspect_stiletto', lambda _: {'version': '2.4.0', 'status': 'ok'})
    shoe = pack({'ModID': 'shoes', 'Property': 'ChaFileClothes.ClothesShoesOuter',
                 'CategoryNo': 112, 'Slot': 7})
    card(source / 'bad.png', [shoe, record('shared'), b'invalid'], thumbnail=_png())
    card(source / 'good.png', [record('shared')], thumbnail=_png())
    package(source / 'shared.zipmod', guid='shared')
    (source / 'shoes.zipmod').write_bytes(_mod())
    (source / 'A (B).txt').write_text('angleAnkle=2\nangleLeg=1\nheight=0.1')
    plan = install.preview(source, 'KK')
    rows = {r['path']: r for r in plan['files']}
    assert rows['shoes.zipmod']['action'] == rows['A (B).txt']['action'] == 'skip'
    assert rows['shared.zipmod']['action'] == rows['good.png']['action'] == 'copy'
    choices = {_optional(rows['bad.png']): True}
    approved = install.preview(source, 'KK', choices=choices)
    assert approved['installCount'] == 5 and all(r['action'] == 'copy' for r in approved['files'])
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert not (kk / 'mods/KKTools/shoes.zipmod').exists()
    assert not (kk / 'BepInEx').exists()


def test_dual_coordinate_opt_in_is_per_game(games):
    source, kk, kks = games
    raw = _coordinate({UAR: [1, {'info': [b'invalid']}]})
    (source / 'outfit.png').write_bytes(raw)
    initial = install.preview(source, 'BOTH')
    ids = {r['installGame']: _optional(r) for r in initial['files']}
    assert ids['KK'] != ids['KKS'] and not initial['installCount']
    choices = {ids['KKS']: True}
    plan = install.preview(source, 'BOTH', choices=choices)
    assert {r['installGame']: r['action'] for r in plan['files']} == {'KK': 'optional', 'KKS': 'copy'}
    assert not list(kk.iterdir()) and not list(kks.iterdir())
    assert install.apply(source, 'BOTH', plan['planHash'], choices=choices)['copied'] == 1
    assert not list(kk.iterdir())
    assert (kks / 'UserData/coordinate/outfit.png').read_bytes() == raw


@pytest.mark.parametrize('info', [[b'invalid'], 'invalid'])
def test_additional_broken_accessory_rules_are_not_optional(games, info):
    source, kk, _ = games
    card(source / 'bad.png', info, thumbnail=_png(),
         **{'madevil.kk.wtf': [1, {'WhateverTheFuckRules': [{}]}]})
    plan = install.preview(source, 'KK')
    row, = plan['files']
    assert row['action'] == 'skip' and not row.get('choiceId')
    assert len(row['errors']) == 2 and '饰品替换来源不完整' in row['errors']
    assert not install.apply(source, 'KK', plan['planHash'])['copied']
    assert not list(kk.iterdir())
