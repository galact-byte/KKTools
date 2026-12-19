"""配布包回归只使用合成文件，不依赖本机游戏目录。"""
import io
import json
import os
import stat
import struct
import threading
import zipfile

import msgpack
import pytest
from PIL import Image

from core import distributions as dist
from core import sevenzip
from core.card_scan import ScanCancelled
from core.inventory import inspect_stiletto
from core.kk_card import write_cs_string


def _png(color=(1, 2, 3, 255), compression=6):
    out = io.BytesIO()
    Image.new("RGBA", (3, 4), color).save(out, format="PNG", compress_level=compression)
    return out.getvalue()


def _coordinate(extra=None, prop="ChaFileClothes.ClothesShoesOuter"):
    info = msgpack.packb({"ModID": "shoes", "CategoryNo": 112, "Property": prop,
                          "LocalSlot": 99, "Slot": 7})
    fields = {"com.bepis.sideloader.universalautoresolver": [1, {"info": [info]}]}
    fields.update(extra or {})
    data = msgpack.packb(fields)
    return (_png() + struct.pack("<i", 100) + write_cs_string("【KoiKatuClothes】")
            + write_cs_string("0.0.0") + write_cs_string("test") + struct.pack("<i", 0)
            + write_cs_string("KKEx") + struct.pack("<ii", 2, len(data)) + data)


def _zip(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buffer.getvalue()


def _mod():
    return _zip({"manifest.xml": "<manifest><guid>shoes</guid><author>shoe maker</author></manifest>",
                 "abdata/list/characustom/shoes.csv": "112,0\nx\ny\nID,Name\n7,A (B)\n99,wrong\n"})


def test_coordinate_and_stiletto_are_routed_only_with_evidence(tmp_path):
    package = tmp_path / "archive.zip"
    package.write_bytes(_zip({"card.png": _coordinate(), "mod.zip": _mod(),
                              "A (B).txt": "angleAnkle=2\nangleLeg=1\nheight=0.1",
                              "wrong.txt": "readme", "note.png": _png() + b"unknown"}))
    initial = package.read_bytes()
    data = dist.inventory_distributions(package, "")
    assert data["groups"] == 1 and not data["issues"]
    assert data["counts"] == {"coordinate": 1, "mod": 1, "txt": 2, "unknown": 1}
    assert all(not f["target"] for f in data["files"])
    for version, expected in [("", ""), ("2.3.9", "BepInEx/Stiletto"), ("2.4.0", "BepInEx/config/Stiletto/Heels")]:
        data = dist.inventory_distributions(package, "KK", stiletto_version=version)
        rows = {f["path"]: f for f in data["files"]}
        assert rows["card.png"]["game"] == "?"
        assert rows["card.png"]["target"] == "UserData/coordinate"
        assert rows["mod.zip"]["target"] == "mods/KKTools"
        assert rows["mod.zip"]["author"] == "shoe maker"
        assert rows["mod.zip"]["reason"] == "已匹配 1 张卡的物品引用"
        assert rows["A (B).txt"]["referencedBy"][0]["slot"] == 7
        assert rows["A (B).txt"]["target"] == expected
        assert rows["wrong.txt"]["target"] == ""
        assert rows["note.png"]["kind"] == "unknown"
        json.dumps(data)
    assert package.read_bytes() == initial
    assert list(tmp_path.iterdir()) == [package]


def test_image_matches_use_active_references_and_rgba(tmp_path):
    pixel = _png()
    unused = _png((1, 2, 3, 0))
    material = "com.deathweasel.bepinex.materialeditor"
    clothes = _png((4, 5, 6, 8))
    payload = {"KSOX": [2, {"Lookup": msgpack.packb({0: {8: 10}, 1: {8: 10}}), "_TextureID_10": pixel}],
               "KCOX": [1, {"Overlays": msgpack.packb({0: {"ct": [clothes, False]}})}],
               material: [0, {"TextureDictionary": msgpack.packb({1: pixel, 2: unused}),
                              "MaterialTexturePropertyList": msgpack.packb([{"TexID": 1, "Property": "MainTex"}])}]}
    (tmp_path / "card.png").write_bytes(_coordinate(payload))
    (tmp_path / "a.png").write_bytes(pixel)
    (tmp_path / "b.png").write_bytes(_png(compression=0))
    (tmp_path / "c.png").write_bytes(unused)
    (tmp_path / "d.png").write_bytes(clothes)
    (tmp_path / "tips.png").write_bytes(pixel)
    result = dist.inventory_distributions(tmp_path, "KKS")
    rows = {r["path"]: r for r in result["files"]}
    assert rows["a.png"]["textureMatch"] == "bytes"
    assert rows["a.png"]["reason"] == "卡内已有完全一致的贴图"
    assert len(rows["a.png"]["matches"][0]["uses"]) == 2
    assert rows["b.png"]["textureMatch"] == "pixels"
    assert rows["b.png"]["reason"] == "卡内已有外观一致的贴图"
    assert rows["c.png"]["textureMatch"] == "unmatched"
    assert rows["d.png"]["matches"][0]["plugin"] == "KCOX"
    assert rows["tips.png"]["textureMatch"] == "preview"
    assert rows["card.png"]["unusedMaterialTextures"] == ["2"]
    assert rows["card.png"]["textureCounts"] == {"KSOX": 1, "KCOX": 1, "MaterialEditor": 1}
    assert rows["card.png"]["ksoxSlots"] == [{"outfit": i, "type": 8, "id": "10"} for i in (0, 1)]
    assert all(not r["target"] for r in result["files"] if r["kind"] == "png")


def test_direct_mod_and_versions_preserve_sources_and_names(tmp_path):
    mod = _mod()
    (tmp_path / "direct.zip").write_bytes(mod)
    (tmp_path / "mixed.zip").write_bytes(_zip({"a.zipmod": mod, "same.png": _coordinate(),
                                              "experimental/same.png": _coordinate({"more": [0, {}]})}))
    report = dist.inventory_distributions(tmp_path, "KK")
    assert report["counts"] == {"coordinate": 2, "mod": 2}
    assert report["totalBytes"] - report["uniqueBytes"] == len(mod)
    assert len({r["source"] for r in report["files"] if r["kind"] == "mod"}) == 2
    assert {r["path"] for r in report["files"] if r["kind"] == "coordinate"} == {"same.png", "experimental/same.png"}
    assert dist.inventory_distributions(tmp_path / "direct.zip", "KK")["counts"] == {"mod": 1}


def test_matching_uses_property_and_separates_cross_package_evidence(tmp_path):
    (tmp_path / "direct.zip").write_bytes(_mod())
    (tmp_path / "outfit.zip").write_bytes(_zip({
        "ok.png": _coordinate(),
        "mismatch.png": _coordinate(prop="ChaFileClothes.ClothesTop"),
    }))
    report = dist.inventory_distributions(tmp_path, "KK")
    rows = {f["path"]: f for f in report["files"]}
    assert rows["ok.png"]["otherSources"] == ["shoes"]
    assert rows["mismatch.png"]["missing"] == ["shoes"]
    assert rows["mismatch.png"]["refs"][0]["propertyState"] == "conflict"
    assert rows["mismatch.png"]["reason"].endswith("，本批配布包未能核实1个 ModID，1条物品属性与类别不匹配")
    assert [r["card"] for r in rows["direct.zip"]["referencedBy"]] == ["ok.png"]


def test_unmapped_property_is_not_a_category_mismatch(tmp_path):
    (tmp_path / "unknown.png").write_bytes(_coordinate(prop="CustomPlugin.CustomShoe"))
    (tmp_path / "shoes.zipmod").write_bytes(_mod())
    rows = dist.inventory_distributions(tmp_path, "KK")["files"]
    card = next(r for r in rows if r["kind"] == "coordinate")
    assert card["refs"][0]["propertyState"] == "unknown" and not card["missing"]
    assert card["reason"] == "按指定游戏归位"


def test_duplicate_guid_identifies_the_affected_mod(tmp_path):
    second = _zip({"manifest.xml": "<manifest><guid>shoes</guid></manifest>",
                   "abdata/list/characustom/shoes.csv": "112,0\nx\ny\nID,Name\n7,A (B)\n8,Other\n"})
    (tmp_path / "shoes.zipmod").write_bytes(_mod())
    (tmp_path / "other.zipmod").write_bytes(second)
    (tmp_path / "card.png").write_bytes(_coordinate())
    report = dist.inventory_distributions(tmp_path, "KK")
    assert report["issues"] == ["检测到GUID重复：shoes，请手动核对并处理冲突"]
    card = next(r for r in report["files"] if r["kind"] == "coordinate")
    assert card["reason"].endswith("，1个Mod出现版本冲突")
    assert all(r["reason"] == "检测到模组GUID重复且数据存在差异，请检查"
               for r in report["files"] if r["kind"] == "mod")


def test_stiletto_conflict_is_attributed_to_the_mod(tmp_path):
    # 两张卡分别匹配同一 GUID 的不同版本，单张卡均可找到唯一鞋名。
    other = _zip({"manifest.xml": "<manifest><guid>shoes</guid></manifest>",
                  "abdata/list/characustom/shoes.csv": "112,0\nx\ny\nID,Name\n8,Other\n"})
    ref = msgpack.packb({"ModID": "shoes", "CategoryNo": 112, "Slot": 8,
                         "Property": "ChaFileClothes.ClothesShoesOuter"})
    extra = {"com.bepis.sideloader.universalautoresolver": [1, {"info": [ref]}]}
    path = tmp_path / "set.zip"
    path.write_bytes(_zip({"a.zipmod": _mod(), "b.zipmod": other, "a.png": _coordinate(),
                           "b.png": _coordinate(extra), "A (B).txt": "angleAnkle=2\nangleLeg=1\nheight=0.1"}))
    report = dist.inventory_distributions(path, "KK", stiletto_version="2.4.0")
    config = next(r for r in report["files"] if r.get("stiletto"))
    assert not config["target"]
    assert config["reason"] == "鞋子所属的 Mod 存在版本冲突，无法确定适用的高跟鞋配置"


@pytest.mark.parametrize("unsafe", ["../x", r"a\..\b", "x:stream", "NUL.txt", "/root.txt", "name."])
def test_zip_rejects_ambiguous_paths_before_staging(tmp_path, unsafe):
    path = tmp_path / "bad.zip"
    path.write_bytes(_zip({"normal.png": _png(), unsafe: b"!"}))
    report = dist.inventory_distributions(path, "")
    assert report["issues"] == [f"{path}：已跳过整个压缩包，解压错误：压缩包含非法路径"] and not report["files"]
    assert list(tmp_path.iterdir()) == [path]


def test_zip_ignores_links_but_rejects_oversize_cancel_and_missing_part(tmp_path, monkeypatch):
    link = zipfile.ZipInfo("link")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    (tmp_path / "link.zip").write_bytes(_zip({link: "other"}))
    (tmp_path / "large.zip").write_bytes(_zip({"a.txt": "hello world"}))
    (tmp_path / "missing.7z.002").write_bytes(b"incomplete")
    monkeypatch.setattr(dist, "_MAX_EXPANDED", 10)
    result = dist.inventory_distributions(tmp_path, "")
    assert len(result["issues"]) == 2 and not result["files"]
    assert not any("link.zip" in issue for issue in result["issues"])
    event = threading.Event()
    event.set()
    with pytest.raises(ScanCancelled):
        dist.inventory_distributions(tmp_path, "KK", cancel_event=event)


def test_frozen_engine_only_uses_bundled_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(sevenzip.sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sevenzip.sys, '_MEIPASS', str(tmp_path), raising=False)
    folder = tmp_path / '7zip'
    folder.mkdir()
    (folder / '7z.exe').touch()
    with pytest.raises(ValueError, match='7z.dll'):
        dist._engine()
    (folder / '7z.dll').touch()
    assert dist._engine() == folder / '7z.exe'


def test_unavailable_engine_is_local_to_compressed_source(tmp_path, monkeypatch):
    (tmp_path / "valid.zip").write_bytes(_zip({"a.png": _png()}))
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    (tmp_path / "unreadable.7z").write_bytes(b"test")
    monkeypatch.setattr(sevenzip.sys, "frozen", True, raising=False)
    monkeypatch.setattr(sevenzip.sys, "_MEIPASS", str(tmp_path), raising=False)
    report = dist.inventory_distributions(tmp_path, "")
    assert report["groups"] == 1 and report["counts"] == {"png": 1}
    assert len(report["issues"]) == 2
    assert any("7z.dll" in item for item in report["issues"])


def test_seven_reads_members_only_on_stdout_and_ignores_links(tmp_path, monkeypatch):
    archive = tmp_path / "sample.part01.rar"
    archive.write_bytes(b"first")
    second = tmp_path / "sample.part02.rar"
    second.write_bytes(b"last")
    invocations = []
    link = False

    def seven(path, member, dest, limit, event):
        invocations.append((path, member))
        if member is None:
            extra = "link" if link else ""
            return dest.write(f"Path = folder\\x.txt\r\nSize = 2\r\nSymbolic Link = {extra}\r\n\r\n".encode())
        return dest.write(b"hi")

    monkeypatch.setattr(dist, "_seven", seven)
    report = dist.inventory_distributions(second, "KK")
    assert report["counts"] == {"txt": 1}
    assert report["files"][0]["path"] == "folder/x.txt"
    assert invocations == [(archive, None), (archive, "folder\\x.txt")]
    link = True
    invocations.clear()
    report = dist.inventory_distributions(tmp_path, "")
    assert not report["files"] and not report["issues"]
    assert invocations == [(archive, None)]


def test_seven_only_extracts_supported_regular_members(tmp_path, monkeypatch):
    archive = tmp_path / "sample.7z"
    archive.touch()
    flags = ["Symbolic Link = other", "Hard Link = other", "Copy Link = other", "Reparse Point = +",
             "Alternate Stream = +", "Attributes = L", "Attributes = A lrwxrwxrwx", "Mode = prw-r--r--"]
    listing = "".join(f"Path = a{i}.txt\nSize = 2\n{flag}\n\n" for i, flag in enumerate(flags))
    listing += "Path = a0.txt\nSize = 2\n\nPath = file.lnk\nSize = 2\n\nPath = normal.txt\nSize = 2\n\n"
    calls = []

    def seven(path, member, dest, limit, event, *, test=False):
        if test:
            assert dest is None and member is None
            calls.append("test archive")
            return 0
        calls.append(member)
        return dest.write(listing.encode() if member is None else b"ok")

    monkeypatch.setattr(dist, "_seven", seven)
    report = dist.inventory_distributions(archive, "KK")
    assert calls == [None, "test archive", "normal.txt"]
    assert [r["path"] for r in report["files"]] == ["normal.txt"]
    assert not report["issues"]


@pytest.mark.parametrize("number", [1, 2])
def test_redirected_volume_is_not_given_to_sevenzip(tmp_path, monkeypatch, number):
    parts = [tmp_path / f"source.7z.{i:03}" for i in (1, 2)]
    for path in parts:
        path.touch()
    special = parts[number - 1].lstat().st_ino
    monkeypatch.setattr(dist, "linked", lambda st: st.st_ino == special)
    monkeypatch.setattr(dist, "_seven", lambda *args: pytest.fail("不得读取带链接的分卷"))
    report = dist.inventory_distributions(parts[2 - number], "KK")
    assert not report["issues"] and not report["files"]


def test_cancel_mid_copy_cleans_temporary_directory(tmp_path, monkeypatch):
    path = tmp_path / "source.zip"
    path.write_bytes(_zip({"x.txt": "first", "y.txt": "second"}))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(dist.tempfile, "gettempdir", lambda: str(scratch))
    event = threading.Event()
    copy = dist._copy_limited

    def stop_after_first(src, dest, limit, event):
        count = copy(src, dest, limit, event)
        event.set()
        return count

    monkeypatch.setattr(dist, "_copy_limited", stop_after_first)
    with pytest.raises(ScanCancelled):
        dist.inventory_distributions(path, "KK", cancel_event=event)
    assert not list(scratch.iterdir())


def test_bad_crc_discards_entire_group_and_unsafe_temporary_root_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "broken.zip"
    data = _zip({"good.txt": "good", "last.txt": b"test-crc"})
    path.write_bytes(data.replace(b"test-crc", b"fail-crc", 1))
    report = dist.inventory_distributions(path, "")
    assert not report["files"] and "CRC" in report["issues"][0]
    monkeypatch.setattr(dist.tempfile, "gettempdir", lambda: str(tmp_path))
    report = dist.inventory_distributions(tmp_path, "KK")
    assert not report["files"] and "临时目录" in report["issues"][0]
    assert list(tmp_path.iterdir()) == [path]


def test_different_configs_for_the_same_shoe_do_not_get_numbered(tmp_path):
    path = tmp_path / "both.zip"
    path.write_bytes(_zip({"card.png": _coordinate(), "mod.zipmod": _mod(),
                           "a/A (B).txt": "angleAnkle=2\nangleLeg=1\nheight=0.1",
                           "b/A (B).txt": "angleAnkle=3\nangleLeg=1\nheight=0.1"}))
    data = dist.inventory_distributions(path, "KK", stiletto_version="2.4.0")
    rows = [f for f in data["files"] if f["kind"] == "txt"]
    assert len(rows) == 2
    assert all(f["stiletto"] and "禁止" in f["reason"] and not f["target"] for f in rows)


def test_stiletto_requires_active_dll_and_complete_current_log(tmp_path):
    base = tmp_path / "BepInEx"
    plugins = base / "plugins" / "addons"
    plugins.mkdir(parents=True)
    (base / "Stiletto").mkdir()
    assert inspect_stiletto(tmp_path)["status"] == "未安装"
    off = plugins / "Stiletto.dl_"
    off.write_bytes(b"not a loadable library")
    log = base / "LogOutput.log"
    start = "[Message:   BepInEx] Chainloader started\n"
    entry = "[Info   :   BepInEx] Loading [Stiletto 2.4.2]\n"
    end = "[Message:   BepInEx] Chainloader startup complete\n"
    log.write_text(start + entry + end, encoding="utf-8")
    assert inspect_stiletto(tmp_path) == {"version": "", "status": "已停用（.dl_）"}
    active = off.rename(plugins / "Stiletto.dll")
    for text in (start + entry, start + entry + end + start + end, start + entry + entry.replace("2.4.2", "2.2.1") + end,
                 start + entry + "[Error : BepInEx] Failed to load Stiletto\n" + end):
        log.write_text(text, encoding="utf-8")
        assert inspect_stiletto(tmp_path) == {"version": "", "status": "检测到上次启动时，高跟鞋插件加载可能失败"}
    log.write_text(start + entry + end, encoding="utf-8")
    assert inspect_stiletto(tmp_path) == {"version": "2.4.2", "status": "检测到上次启动时，高跟鞋插件可正常加载"}
    os.utime(log, (1, 1))
    assert inspect_stiletto(tmp_path)["version"] == ""
    duplicate = plugins / "KKS_Stiletto.dll"
    duplicate.write_bytes(active.read_bytes())
    log.write_text(start + entry + end, encoding="utf-8")
    assert "多个" in inspect_stiletto(tmp_path)["status"]
    duplicate.rename(plugins / "KKS_Stiletto.dl_")
    (base / "config").mkdir()
    (base / "config" / "plugin.stiletto.cfg").write_text("[General]\nEnabled = false", encoding="utf-8")
    assert inspect_stiletto(tmp_path) == {"version": "", "status": "高跟鞋插件已停用"}
