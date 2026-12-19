"""用合成文件区分单个成员损坏与外层压缩包损坏，核对预览及实际复制结果。"""
import json

import msgpack
import pytest

from core import distribution_install as install
from core import distributions, kk_card
from test_distributions import _coordinate, _mod, _png, _zip
from test_resource_index import card, pack, package, record


@pytest.fixture
def game(tmp_path, monkeypatch):
    source, root = tmp_path / 'incoming', tmp_path / 'KK'
    source.mkdir()
    root.mkdir()
    monkeypatch.setattr(install.settings, 'load', lambda: {'kk_game_dir': str(root), 'mod_dirs': []})
    monkeypatch.setattr(install.write_guard, 'ensure_stopped', lambda: None)
    return source, root


def _contents(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def _write_members(source, members, archived):
    if archived:
        (source / 'bundle.zip').write_bytes(_zip(members))
    else:
        for name, data in members.items():
            (source / name).write_bytes(data)


def _preview(source, root):
    report = distributions.inventory_distributions(source, 'KK')
    plan = install.preview(source, 'KK')
    for result in (report, plan):
        json.dumps(result, allow_nan=False)
    assert not list(root.iterdir())
    return report, plan, {r['path']: r for r in plan['files']}


@pytest.mark.parametrize('archived', [False, True], ids=['folder', 'zip'])
@pytest.mark.parametrize('manifest,reason', [
    ('<manifest><guid>broken</guid>', ('manifest', 'xml', '清单', 'no element found')),
    ('<manifest><guid> </guid></manifest>', ('guid',)),
])
def test_bad_mod_manifest_only_skips_that_mod(game, archived, manifest, reason):
    source, root = game
    broken = _zip({'manifest.xml': manifest,
                   'abdata/list/characustom/shoes.csv': '112,0\nx\ny\nID,Name\n7,Shoe\n'})
    members = {'bad.zipmod': broken, 'card.png': _coordinate(), 'shoes.zipmod': _mod()}
    _write_members(source, members, archived)
    before = _contents(source)
    report, plan, rows = _preview(source, root)
    assert {r['path'] for r in report['files']} == set(members)
    assert rows['bad.zipmod']['action'] == 'skip'
    assert any(word in rows['bad.zipmod']['installReason'].lower() for word in reason)
    assert rows['card.png']['action'] == rows['shoes.zipmod']['action'] == 'copy'
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert _contents(root) == {'UserData/coordinate/card.png': members['card.png'],
                               'mods/KKTools/shoes.zipmod': members['shoes.zipmod']}
    assert _contents(source) == before


@pytest.mark.parametrize('archived', [False, True], ids=['folder', 'zip'])
def test_corrupt_ksox_lookup_skips_its_card_but_unknown_version_only_warns(game, archived):
    source, root = game
    broken = pack(msgpack.ExtType(99, pack(1) + b'\x00\x00'))
    members = {'bad.png': _coordinate({'KSOX': [2, {'Lookup': broken}]}),
               'future.png': _coordinate({'KSOX': [99, {'Lookup': pack({})}]}),
               'good.png': _coordinate()}
    _write_members(source, members, archived)
    before = _contents(source)
    report, plan, rows = _preview(source, root)
    assert {r['path'] for r in report['files']} == set(members)
    assert rows['bad.png']['action'] == 'skip' and not rows['bad.png'].get('choiceId')
    assert any(word in rows['bad.png']['installReason'] for word in ('KSOX', 'LZ4'))
    assert rows['future.png']['action'] == rows['good.png']['action'] == 'copy'
    assert any('KSOX' in error for error in rows['future.png']['textureErrors'])
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert _contents(root) == {f'UserData/coordinate/{name}': members[name] for name in ('future.png', 'good.png')}
    assert _contents(source) == before


def test_crc_failure_inside_a_mod_does_not_discard_the_outer_zip(game):
    source, root = game
    mod = _zip({'manifest.xml': '<manifest><guid>shoes</guid></manifest>',
                'abdata/data.unity3d': b'test-crc'})
    # 外层 ZIP 完整，坏 Mod 不应与同 GUID 的正常 Mod 发生冲突。
    good = _mod()
    archive = _zip({'bad.zipmod': mod.replace(b'test-crc', b'fail-crc', 1),
                    'shoes.zipmod': good, 'outfit.png': _coordinate()})
    (source / 'bundle.zip').write_bytes(archive)
    _, plan, rows = _preview(source, root)
    assert rows['bad.zipmod']['action'] == 'skip' and 'CRC' in rows['bad.zipmod']['installReason'].upper()
    assert not rows['outfit.png']['conflicts']
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert _contents(root) == {'UserData/coordinate/outfit.png': _coordinate(), 'mods/KKTools/shoes.zipmod': good}
    assert (source / 'bundle.zip').read_bytes() == archive


@pytest.mark.parametrize('last', ['last.txt', 'unused.bin'])
def test_crc_failure_discards_entire_outer_zip_but_keeps_other_sources(game, last):
    source, root = game
    # 前一个成员可正常读取，后一个成员的 CRC 失败时也不能保留前者。
    archive = _zip({'partial.png': _coordinate({'extra': [1, {}]}), last: b'test-crc'})
    (source / 'broken.zip').write_bytes(archive.replace(b'test-crc', b'fail-crc', 1))
    mod, outfit = _mod(), _coordinate()
    (source / 'valid.zip').write_bytes(_zip({'nested/shoes.zipmod': mod}))
    (source / 'loose.png').write_bytes(outfit)
    before = _contents(source)
    report, plan, rows = _preview(source, root)
    for result in (report, plan):
        assert any('broken.zip' in issue and 'CRC' in issue.upper() for issue in result['issues'])
        assert {r['path'] for r in result['files']} == {'loose.png', 'nested/shoes.zipmod'}
    assert rows['loose.png']['modSummary']['installing'] == 1
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 2
    assert _contents(root) == {'UserData/coordinate/loose.png': outfit, 'mods/KKTools/shoes.zipmod': mod}
    assert _contents(source) == before


@pytest.mark.parametrize('suffix', ['.7z', '.rar', '.7z.001'])
def test_seven_zip_failure_after_listing_only_affects_one_archive(game, monkeypatch, suffix):
    source, root = game
    bad = source / ('broken' + suffix)
    bad.touch()
    (source / 'good.zip').write_bytes(_zip({'good.png': _coordinate()}))

    def seven(path, member, dest, limit, event):
        assert path == bad
        if member is None:
            return dest.write(b'Path = partial.png\nSize = 2\n\nPath = last.txt\nSize = 1\n\n')
        if member == 'partial.png':
            return dest.write(b'xx')
        raise ValueError('归档读取失败')

    monkeypatch.setattr(distributions, '_seven', seven)
    report, plan, rows = _preview(source, root)
    assert set(rows) == {'good.png'}
    for result in (report, plan):
        assert any(bad.name in issue and '归档读取失败' in issue for issue in result['issues'])
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1


def test_unsupported_zip_header_does_not_interrupt_source_grouping(game):
    source, root = game
    raw = bytearray(_zip({'bad.txt': b'data'}))
    raw[raw.index(b'PK\x01\x02') + 6] = 255  # ZIP 中央目录要求未知的解压版本
    (source / 'unsupported.zip').write_bytes(raw)
    (source / 'ok.png').write_bytes(_coordinate())
    _, plan, rows = _preview(source, root)
    assert set(rows) == {'ok.png'} and 'unsupported.zip' in plan['issues'][0]
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1


def test_bad_nested_zip_is_a_file_error_inside_an_intact_bundle(game):
    source, root = game
    (source / 'good.zip').write_bytes(_zip({'broken.zip': b'PK', 'ok.png': _coordinate()}))
    _, plan, rows = _preview(source, root)
    assert not plan['issues'] and rows['broken.zip']['action'] == 'skip'
    assert 'ZIP' in rows['broken.zip']['installReason']
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1


def test_bad_texture_plus_uar_is_not_a_manual_install_or_conversion_choice(game, monkeypatch):
    source, root = game
    kks = root.with_name('KKS')
    kks.mkdir()
    monkeypatch.setattr(install.settings, 'load', lambda: {'kk_game_dir': str(root), 'kks_game_dir': str(kks)})
    card(source / 'broken.png', [b'invalid'], thumbnail=_png(), KSOX=[2, {'Lookup': b'\xc1'}])
    card(source / 'warn.png', [b'invalid'], thumbnail=_png())
    (source / 'good.png').write_bytes(_coordinate())
    plan = install.preview(source, 'BOTH')
    bad, = [row for row in plan['files'] if row['path'] == 'broken.png']
    assert bad['action'] == 'skip' and 'KSOX' in bad['installReason']
    assert not bad.get('choiceId') and not bad.get('conversionId')
    warn, = [row for row in plan['files'] if row['path'] == 'warn.png']
    assert warn['action'] == 'optional' and warn['notRecommended'] and warn['conversionId']
    assert not plan['installBlocked'] and install.apply(source, 'BOTH', plan['planHash'])['copied'] == 2
    for target in (root, kks):
        assert _contents(target) == {'UserData/coordinate/good.png': _coordinate()}


def test_invalid_block_offset_never_reaches_texture_or_conversion_pass(game):
    source, root = game
    path = source / 'broken.png'
    card(path, thumbnail=_png())
    data = kk_card.KoikatuCard.load(path)
    info = msgpack.unpackb(data._lstinfo_raw)
    info['lstInfo'][0]['pos'] = float('inf')
    data._lstinfo_raw = pack(info)
    path.write_bytes(data.to_bytes())
    (source / 'ok.png').write_bytes(_coordinate())
    _, plan, rows = _preview(source, root)
    assert rows['broken.png']['action'] == 'skip'
    assert '卡片数据异常' in rows['broken.png']['installReason'] and not rows['broken.png']['target']
    assert rows['ok.png']['action'] == 'copy' and not plan['issues']
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1


def test_damaged_old_card_cannot_be_overwritten(game):
    source, root = game
    old = root / 'UserData/chara/female/card.png'
    old.parent.mkdir(parents=True)
    broken = pack(msgpack.ExtType(99, pack(1) + b'\x00\x00'))
    card(old, thumbnail=_png(), KSOX=[2, {'Lookup': broken}])
    backup = old.read_bytes()
    card(source / 'card.png', thumbnail=_png())
    plan = install.preview(source, 'KK', overwrite='silent')
    assert plan['installCount'] == 1 and plan['overwriteCount'] == 0
    install.apply(source, 'KK', plan['planHash'], overwrite='silent')
    assert old.read_bytes() == backup
    assert old.with_name('card (2).png').read_bytes() == (source / 'card.png').read_bytes()


def test_invalid_csv_reason_survives_unselected_same_guid_upgrade(game):
    source, root = game
    package(source / 'old.zipmod', version='1', slots=(1,))
    package(source / 'new.zipmod', version='2', slots=(2,))
    card(source / 'outfit.png', [record(slot=1)], thumbnail=_png())
    (source / 'broken.zipmod').write_bytes(_zip({
        'manifest.xml': '<manifest><guid>X</guid></manifest>',
        'abdata/list/characustom/bad.csv': b'105\n',
    }))
    _, _, rows = _preview(source, root)
    assert rows['new.zipmod']['action'] == 'optional'
    assert rows['broken.zipmod']['action'] == 'skip' and 'bad.csv' in rows['broken.zipmod']['installReason']


def test_read_error_does_not_leak_random_extraction_path_into_plan(game, monkeypatch):
    source, root = game
    (source / 'both.zip').write_bytes(_zip({'broken.png': b'bad', 'good.png': _coordinate()}))
    digest = distributions.digest_file

    def read(path, event):
        if path.read_bytes() == b'bad':
            raise OSError(5, '读取失败', str(path))
        return digest(path, event)

    monkeypatch.setattr(distributions, 'digest_file', read)
    _, plan, rows = _preview(source, root)
    assert rows['broken.png']['action'] == 'skip' and '读取失败' in rows['broken.png']['installReason']
    assert 'kktools-inventory-' not in json.dumps(plan)
    assert install.apply(source, 'KK', plan['planHash'])['copied'] == 1
