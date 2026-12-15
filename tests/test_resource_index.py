"""可复现实例全部由合成 PNG 和 ZIP 构造。"""
import json
import struct
from pathlib import Path
from zipfile import ZipFile

import msgpack
import pytest

from core import kk_card, mod_index, resource_index

UAR = "com.bepis.sideloader.universalautoresolver"
PNG = kk_card.PNG_SIGNATURE + b"\0\0\0\0IEND\xaeB\x60\x82"


def pack(value):
    return msgpack.packb(value, use_bin_type=True)


def record(guid="X", slot=1, outfit=0):
    return pack({"ModID": guid, "Slot": slot, "CategoryNo": 105, "LocalSlot": 100009,
                 "Property": f"outfit{outfit}.ChaFileClothes.ClothesTop"})


def card(path: Path, refs=None, *, thumbnail=PNG, **extensions):
    if refs is not None:
        extensions[UAR] = [1, {"info": refs}]
    blocks = {"Parameter": pack({"firstname": path.stem, "sex": 1})}
    if extensions:
        blocks["KKEx"] = pack(extensions)
    entries = [kk_card.BlockInfo(name, "1", i, len(raw)) for i, (name, raw) in enumerate(blocks.items())]
    path.write_bytes(kk_card.KoikatuCard(thumbnail=thumbnail, blocks=blocks, block_order=entries, _dirty=True).to_bytes())
    return resource_index.describe_card(path)


def package(path, guid="X", slots=(1,), extra="", version="1", game="Koikatsu"):
    with ZipFile(path, "w") as z:
        z.writestr("manifest.xml", f"<manifest><guid>{guid}</guid><game>{game}</game>"
                   f"<version>{version}</version><author>Modder</author>{extra}</manifest>")
        if slots:
            z.writestr("abdata/list/characustom/body.csv", "105\n0\nitems\nID,Name\n"
                       + "".join(f"{slot},Top ({slot})\n" for slot in slots))
    return resource_index.describe_package(path)


def test_all_outfits_and_credits_keep_occurrences(tmp_path):
    path = tmp_path / "A.png"
    authors = ["Anonymous", "Creator", "Editor", "Editor"]
    refs = [record(" X ", 1, i) for i in range(7)]
    info = card(path, refs, **{"marco.authordata": [1, {"Authors": pack(authors)}],
                              "MigrationHelper": [1, {"Info": pack({"X": "1"})}]})
    assert info["authors"] == authors
    assert (info["state"], info["game"], info["sex"], info["author"]) == ("complete", "KK", 1, "Creator")
    assert [x["outfit"] for x in info["refs"]] == list(range(7))
    assert all(x["version"] == "1" and x["localSlot"] == 100009 for x in info["refs"])
    assert kk_card.extract_mod_ids(kk_card.KoikatuCard.load(path), strict=True) == {" X ": 7}
    json.dumps(info)


@pytest.mark.parametrize("extensions,state", [
    ({}, "unknown"), ({"other": [1, {}]}, "unknown"), ({UAR: [1, {}]}, "unknown"),
    ({UAR: [1, {"info": []}]}, "complete"), ({UAR: [1, {"info": [record(), b"bad"]}]}, "broken"),
    ({UAR: [1, {"info": [pack({"ModID": "X"})]}]}, "broken"),
])
def test_absent_unknown_corrupt_and_empty_are_distinct(tmp_path, extensions, state):
    info = card(tmp_path / "card.png", **extensions)
    assert info["state"] == state


def test_empty_accessory_source_keeps_other_references_incomplete(tmp_path):
    base = {"Coordinate": 5, "Slot": 32, "SrcGUID": "", "SrcCategoryNo": 111, "SrcItemID": 15}
    rules = [dict(base, SrcGUID="first", Slot=31), base, dict(base, SrcGUID="last", Slot=33)]
    plugin = {"madevil.kk.wtf": [3, {"WhateverTheFuckRules": pack(rules)}]}
    info = card(tmp_path / "card.png", [record()], **plugin)
    assert info["state"] == "unknown"
    assert info["errors"] == ["饰品替换来源不完整"]
    assert [ref["guid"] for ref in info["pluginRefs"]] == ["first", "last"]
    assert [ref["guid"] for ref in info["refs"]] == ["X"]


@pytest.mark.parametrize("change", [
    {}, {"SrcGUID": None}, {"SrcGUID": 0}, {"SrcGUID": "", "SrcCategoryNo": -1},
    {"SrcGUID": "", "SrcItemID": None}, {"SrcGUID": "", "SrcItemID": False},
])
def test_malformed_accessory_source_still_fails(tmp_path, change):
    rule = {"SrcCategoryNo": 111, "SrcItemID": 15, **change}
    plugin = {"madevil.kk.wtf": [3, {"WhateverTheFuckRules": [rule]}]}
    info = card(tmp_path / "card.png", [], **plugin)
    assert info["state"] == "broken" and not info["pluginRefs"]


def test_coordinate_uses_declared_extension_length_and_shared_marker(tmp_path):
    path = tmp_path / "outfit.png"
    extension = pack({"EC.Core.Sideloader.UniversalAutoResolver": [1, {"info": [record()]}]})
    text = kk_card.write_cs_string
    raw = (PNG + struct.pack("<i", 100) + text("【KoiKatuClothes】") + text("0.0.0")
           + text("Clothes") + struct.pack("<i", 4) + b"KKEx" + text("KKEx")
           + struct.pack("<ii", 3, len(extension)) + extension)
    path.write_bytes(raw)
    info = resource_index.describe_card(path)
    assert (info["kind"], info["game"], info["name"]) == ("coordinate", "?", "Clothes")
    assert info["refs"][0]["guid"] == "X"
    path.write_bytes(raw[:-1])
    assert resource_index.describe_card(path)["state"] == "broken"


def test_missing_broken_and_empty_guid_manifest_diagnostics(tmp_path):
    for raw in ("", "<manifest>", "<manifest><guid> </guid></manifest>"):
        path = tmp_path / "bad.zip"
        with ZipFile(path, "w") as z:
            if raw:
                z.writestr("manifest.xml", raw)
        info = resource_index.describe_package(path)
        assert info["error"] and not info["guid"]
        assert mod_index.read_manifest(path) is None
