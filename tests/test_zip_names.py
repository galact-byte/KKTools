"""ZIP 文件名恢复使用合成目录及空白目标，既验证预览也验证暂存时的二次解包。"""
import io
import struct
import zipfile
import zlib

import pytest

from core import distribution_install as install, distributions, zip_names
from test_distributions import _coordinate, _zip


def _archive(*entries):
    """zipfile 写入时会强制 UTF-8，用等长 ASCII 占位符还原旧代码页的本地头和目录项。"""
    output = io.BytesIO()
    replacements = []
    with zipfile.ZipFile(output, "w") as archive:
        for i, (name, data, *extra) in enumerate(entries):
            if isinstance(name, bytes):
                placeholder = f"@{i:02}".ljust(len(name), "_")
                replacements.append((placeholder.encode(), name))
                name = placeholder
            info = zipfile.ZipInfo(name)
            if extra:
                info.extra, = extra
            archive.writestr(info, data)
    raw = output.getvalue()
    for before, after in replacements:
        assert raw.count(before) == 2
        raw = raw.replace(before, after)
    return raw


def _unicode_path(raw, name):
    data = struct.pack("<BI", 1, zlib.crc32(raw)) + name.encode()
    return struct.pack("<HH", 0x7075, len(data)) + data


@pytest.mark.parametrize("codec,name", [
    ("gbk", "人物 卡"), ("gbk", "鞋子"), ("big5", "繁體中文"), ("gb18030", "新角色"),
    ("cp932", "キャラカード"), ("cp932", "衣装"), ("cp932", "ソフィア"),
    ("cp949", "캐릭터 카드"), ("cp949", "한글"), ("cp1251", "Персонаж"),
    ("cp866", "карта"), ("cp1252", "Français"), ("cp850", "Müller"),
    ("gbk", "皮鞋"), ("gbk", "图片"), ("cp1251", "МОДЕЛЬ"), ("cp850", "Élodie"),
    ("cp949", "김민수"), ("cp949", "유리"), ("cp949", "하늘"),
    ("cp437", "café"), ("utf-8", "かおり 한글 中文"),
])
def test_root_names_without_utf8_flag(tmp_path, monkeypatch, codec, name):
    monkeypatch.setattr(zip_names, "detect", None)
    path = tmp_path / "cards.zip"
    path.write_bytes(_archive(((name + ".png").encode(codec), _coordinate())))
    row, = distributions.inventory_distributions(path, "KK")["files"]
    assert row["path"] == name + ".png" and not row.get("encodingWarning")


def test_mixed_tree_uses_matching_parent_and_sibling_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(zip_names, "detect", None)
    path = tmp_path / "cards.zip"
    path.write_bytes(_archive(
        ("祀/服装.txt".encode("gbk"), b"1"),
        ("祀/readme.txt", b"2"),
        (b"cards/" + "祀.txt".encode("gbk"), b"3"),
        (b"cards/" + "角色卡.txt".encode("gbk"), b"4"),
        ("衣装/靴.txt".encode("cp932"), b"5"),
        ("角色卡/".encode("gbk") + "한글.txt".encode("cp949"), b"6"),
    ))
    rows = distributions.inventory_distributions(path, "KK")["files"]
    assert [r["path"] for r in rows] == [
        "祀/服装.txt", "祀/readme.txt", "cards/祀.txt", "cards/角色卡.txt", "衣装/靴.txt", "角色卡/한글.txt",
    ]
    assert not any(r.get("encodingWarning") for r in rows)


def test_unicode_extra_requires_matching_crc_and_unknown_bytes_warn_only_affected_row(tmp_path):
    path = tmp_path / "cards.zip"
    raw = b"\x81.txt"
    path.write_bytes(_archive(
        (raw, b"1", _unicode_path(b"wrong.txt", "不可信.txt")),
        (b"alias.txt", b"2", _unicode_path(b"alias.txt", "真实名称.txt")),
        ("说明.txt", b"3"),
    ))
    rows = distributions.inventory_distributions(path, "KK")["files"]
    assert [r["path"] for r in rows] == [raw.decode("cp437"), "真实名称.txt", "说明.txt"]
    assert [bool(r.get("encodingWarning")) for r in rows] == [True, False, False]


@pytest.mark.parametrize("confidence", [0.97, 0.25, None])
def test_statistical_hint_requires_confidence_and_falls_back_on_failure(tmp_path, monkeypatch, confidence):
    names = ["祀-1234567890.png", "禊-1234567890.png"]
    raw = [name.encode("gbk") for name in names]

    def detect(sample):
        assert all(part in sample for part in raw)
        if confidence is None:
            raise ValueError("unknown encoding")
        return {"encoding": "GB18030", "confidence": confidence}

    monkeypatch.setattr(zip_names, "detect", detect)
    path = tmp_path / "batch.zip"
    path.write_bytes(_archive(*[(part, _coordinate()) for part in raw]))
    rows = distributions.inventory_distributions(path, "KK")["files"]
    expected = names if confidence == 0.97 else [part.decode("cp437") for part in raw]
    assert [r["path"] for r in rows] == expected
    assert all(bool(r.get("encodingWarning")) == (confidence != 0.97) for r in rows)


@pytest.mark.parametrize("original,alias", [
    (b"../a.txt", "正常.txt"), ("../测试.txt".encode("gbk"), "正常.txt"), (b"valid.txt", "../非法.txt"),
])
def test_unicode_override_does_not_bypass_path_checks(tmp_path, original, alias):
    path = tmp_path / "bad.zip"
    path.write_bytes(_archive((original, b"bad", _unicode_path(original, alias))))
    report = distributions.inventory_distributions(path, "KK")
    assert not report["files"] and "非法路径" in report["issues"][0]


def test_different_encodings_cannot_claim_one_path(tmp_path):
    path = tmp_path / "duplicate.zip"
    path.write_bytes(_archive(("中文.txt", b"1"), ("中文.txt".encode("gbk"), b"2")))
    report = distributions.inventory_distributions(path, "KK")
    assert not report["files"] and "重复" in report["issues"][0]


def test_install_uses_same_decoded_names_and_original_members(tmp_path, monkeypatch):
    root = tmp_path / "game"
    root.mkdir()
    monkeypatch.setattr(install.settings, "load", lambda: {"kk_game_dir": str(root), "mod_dirs": []})
    monkeypatch.setattr(install.write_guard, "ensure_stopped", lambda: None)
    monkeypatch.setattr(install, "inspect_stiletto", lambda _: {"version": "2.4.0", "status": "ok"})
    mod = _zip({"manifest.xml": "<manifest><guid>shoes</guid></manifest>",
                "abdata/list/characustom/shoes.csv": "112,0\nx\ny\nID,Name\n7,鞋子\n"})
    cfg = b"angleAnkle=2\nangleLeg=1\nheight=0.1"
    source = tmp_path / "archive.zip"
    source.write_bytes(_archive(
        ("人物 卡.png".encode("gbk"), _coordinate()), ("鞋子.txt".encode("gbk"), cfg), ("shoes.zipmod", mod),
    ))
    preview = install.preview(source, "KK")
    assert preview["installCount"] == 3
    install.apply(source, "KK", preview["planHash"])
    assert (root / "UserData/coordinate/人物 卡.png").read_bytes() == _coordinate()
    assert (root / "BepInEx/config/Stiletto/Heels/鞋子.txt").read_bytes() == cfg
    assert (root / "mods/KKTools/shoes.zipmod").read_bytes() == mod
    assert not install.preview(source, "KK")["installCount"]


def test_declared_utf8_always_beats_plausible_gbk(tmp_path):
    path = tmp_path / "utf.zip"
    ambiguous = "皮鞋".encode("gbk").decode("utf-8") + ".txt"
    path.write_bytes(_archive((ambiguous, b"1"), ("中文.txt".encode("gbk"), b"2")))
    row = distributions.inventory_distributions(path, "KK")["files"][0]
    assert row["path"] == ambiguous and not row.get("encodingWarning")


def test_ambiguous_directory_can_use_unanimous_children(tmp_path):
    path = tmp_path / "folder.zip"
    path.write_bytes(_archive(("祀/中文.txt".encode("gbk"), b"1"), ("祀/角色卡.txt".encode("gbk"), b"2")))
    rows = distributions.inventory_distributions(path, "KK")["files"]
    assert [r["path"] for r in rows] == ["祀/中文.txt", "祀/角色卡.txt"]
    assert not any(r.get("encodingWarning") for r in rows)
