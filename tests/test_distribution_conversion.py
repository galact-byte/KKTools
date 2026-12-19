"""在独立游戏文件夹中覆盖安装清单的逐卡选择和两代转换。"""
from pathlib import Path

import msgpack
import pytest

from core import card_convert, distribution_install as install, kk_card
from test_card_convert import _make_full_kk_card
from test_distributions import _coordinate, _mod, _png, _zip
from test_kk_card import _build_synthetic_card


@pytest.fixture
def roots(tmp_path, monkeypatch):
    dirs = {game: tmp_path / game for game in ('KK', 'KKS')}
    for folder in dirs.values():
        folder.mkdir()
    cfg = {game.lower() + '_game_dir': str(folder) for game, folder in dirs.items()}
    monkeypatch.setattr(install.settings, 'load', lambda: cfg)
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return dirs


@pytest.mark.parametrize('target', ['KK', 'KKS'])
def test_other_game_card_is_opt_in_and_copy_is_stable(tmp_path, roots, target):
    original = _make_full_kk_card()
    if target == 'KK':
        original = card_convert.convert_card_bytes(original, 'KKS')[0]
    package = tmp_path / 'cards.zip'
    contents = _zip({'one/card.png': original, 'two/card.png': original, 'preview.png': _png()})
    package.write_bytes(contents)
    before = install.preview(package, target)
    assert not before['installCount']
    options = [r for r in before['files'] if r.get('conversionTarget') == target]
    assert len(options) == 2 and options[0]['conversionId'] != options[1]['conversionId']
    selected = [options[1]['conversionId']]
    plan = install.preview(package, target, conversions=selected)
    assert plan['installCount'] == 1 and plan['conversions'] == selected
    copy, = [r for r in plan['files'] if r['action'] == 'copy']
    assert copy['path'] == 'two/card.png' and copy['conversionId'] == selected[0]
    dest = roots[target] / 'UserData/chara/female/card-KKTools自动转换.png'
    assert copy['destination'] == str(dest)
    assert not list(roots[target].iterdir())
    with pytest.raises(ValueError, match='重新预览'):
        install.apply(package, target, plan['planHash'])
    assert not dest.exists()
    install.apply(package, target, plan['planHash'], conversions=selected)
    assert dest.stat().st_size == plan['installBytes']
    assert package.read_bytes() == contents
    old = kk_card.KoikatuCard.from_bytes(original)
    new = kk_card.KoikatuCard.load(dest)
    assert new.game == target and old.game == copy['convertedFrom']
    for block in ('Coordinate', 'KKEx'):
        assert old.blocks[block] == new.blocks[block]
    again = install.preview(package, target, conversions=selected)
    assert not again['installCount'] and any(r['action'] == 'duplicate' for r in again['files'])


def test_dual_originals_and_optional_copy_do_not_mix_destinations(tmp_path, roots):
    package = tmp_path / 'cards.zip'
    kk = _make_full_kk_card(with_kkex=False)
    kks = card_convert.convert_card_bytes(_make_full_kk_card(), 'KKS')[0]
    package.write_bytes(_zip({'first.png': kk, 'second.png': kks, 'clothes.png': _coordinate(),
                              'scene.png': _png() + b'KStudio', 'shoes.zipmod': _mod()}))
    base = install.preview(package, 'BOTH')
    originals = [r for r in base['files'] if r.get('conversionId')]
    assert [(r['installGame'], r['conversionTarget']) for r in originals] == [('KK', 'KKS'), ('KKS', 'KK')]
    assert not base['conversions'] and not any(r.get('convertedFrom') for r in base['files'])
    assert not any(r.get('conversionId') for r in install.preview(tmp_path / 'cards.zip', 'KK')['files']
                   if r['game'] == 'KK')
    selected = [originals[1]['conversionId']]
    plan = install.preview(package, 'BOTH', conversions=selected)
    assert plan['installCount'] == base['installCount'] + 1
    assert [r['installGame'] for r in plan['files'] if r['path'] == 'second.png'] == ['KKS', 'KK']
    result = install.apply(package, 'BOTH', plan['planHash'], conversions=selected)
    assert result['copied'] == plan['installCount']
    female = Path('UserData/chara/female')
    assert (roots['KK'] / female / 'first.png').read_bytes() == kk
    assert (roots['KKS'] / female / 'second.png').read_bytes() == kks
    assert kk_card.KoikatuCard.load(roots['KK'] / female / 'second-KKTools自动转换.png').game == 'KK'
    assert not (roots['KKS'] / female / 'first-KKTools自动转换.png').exists()
    for folder in roots.values():
        assert (folder / 'UserData/coordinate/clothes.png').is_file()
        assert (folder / 'UserData/studio/scene/scene.png').is_file()


def test_conversion_does_not_authorize_installing_a_card_with_bad_uar(tmp_path, roots):
    card = kk_card.KoikatuCard.from_bytes(_make_full_kk_card())
    card.set_block_dict('KKEx', {'com.bepis.sideloader.universalautoresolver': [1, {'info': {}}]})
    path = tmp_path / 'warn.png'
    path.write_bytes(card.to_bytes())
    row, = install.preview(path, 'KKS')['files']
    assert row['errors'] == ['依赖解析失败：UAR引用列表格式异常']
    selected = [row['conversionId']]
    converted, = install.preview(path, 'KKS', conversions=selected)['files']
    assert converted['action'] == 'optional' and converted['convertedFrom'] == 'KK'
    assert converted['notRecommended'] and not converted['selected']
    choices = {converted['choiceId']: True}
    approved = install.preview(path, 'KKS', conversions=selected, choices=choices)
    assert approved['files'][0]['action'] == 'copy'
    assert install.apply(path, 'KKS', approved['planHash'], conversions=selected, choices=choices)['copied'] == 1
    dest = roots['KKS'] / 'UserData/chara/female/warn-KKTools自动转换.png'
    assert kk_card.KoikatuCard.load(dest).blocks['KKEx'] == card.blocks['KKEx']


def test_converted_reference_rechecks_mod_eligibility_for_destination(tmp_path, roots):
    card = kk_card.KoikatuCard.from_bytes(_make_full_kk_card())
    record = msgpack.packb({'ModID': 'shoes', 'CategoryNo': 112, 'Property': 'ChaFileClothes.ClothesShoesOuter', 'Slot': 7})
    card.set_block_dict('KKEx', {'com.bepis.sideloader.universalautoresolver': [1, {'info': [record]}]})
    package = tmp_path / 'set.zip'
    package.write_bytes(_zip({'a.png': card.to_bytes(), 'a.zipmod': _mod()}))
    plan = install.preview(package, 'BOTH')
    key, = [r['conversionId'] for r in plan['files'] if r.get('conversionId')]
    assert [r['installGame'] for r in plan['files'] if r['kind'] == 'mod' and r['action'] == 'copy'] == ['KK']
    plan = install.preview(package, 'BOTH', conversions=[key])
    assert {r['installGame'] for r in plan['files'] if r['kind'] == 'mod' and r['action'] == 'copy'} == {'KK', 'KKS'}


def test_original_has_priority_when_conversion_would_duplicate_it(tmp_path, roots):
    kks = card_convert.convert_card_bytes(_make_full_kk_card(), 'KKS')[0]
    kk = card_convert.convert_card_bytes(kks, 'KK')[0]
    package = tmp_path / 'identical.zip'
    package.write_bytes(_zip({'sun.png': kks, 'native.png': kk}))
    choice = install.preview(package, 'KK')['files'][0]['conversionId']
    plan = install.preview(package, 'KK', conversions=[choice])
    generated, original = plan['files']
    assert (generated['action'], original['action']) == ('duplicate', 'copy')
    assert generated['destination'] == original['destination']
    assert Path(original['destination']).name == 'native.png'


def test_conversion_error_does_not_drop_original_or_convert_other_files(tmp_path, roots):
    original = _build_synthetic_card()[0]  # 可按原样复制，缺少转换所需的 Status 和 Coordinate。
    path = tmp_path / 'card.png'
    path.write_bytes(original)
    key = install.preview(path, 'BOTH')['files'][0]['conversionId']
    failed = install.preview(path, 'BOTH', conversions=[key])
    assert failed['installCount'] == 1 and failed['issues']
    assert failed['files'][0]['conversionError'] and failed['files'][0]['action'] == 'copy'
    assert not install.preview(path, 'KKS', conversions=[key])['installCount']
    path.write_bytes(_make_full_kk_card())
    with pytest.raises(ValueError, match='重新预览'):
        install.apply(path, 'BOTH', failed['planHash'], conversions=[key])
    assert all(not list(folder.iterdir()) for folder in roots.values())


@pytest.mark.parametrize('second', ['', 'missing', 'same', 'nested'])
def test_both_requires_distinct_existing_roots(tmp_path, roots, second):
    source = tmp_path / 'a.png'
    source.write_bytes(_make_full_kk_card())
    cfg = install.settings.load()
    if second == 'nested':
        nested = roots['KK'] / 'game2'
        nested.mkdir()
    cfg['kks_game_dir'] = {'': '', 'missing': str(tmp_path / 'missing'), 'same': str(roots['KK']),
                           'nested': str(roots['KK'] / 'game2')}[second]
    with pytest.raises(ValueError, match='目录'):
        install.preview(source, 'BOTH')
    assert install.preview(source, 'KK')['installCount'] == 1
