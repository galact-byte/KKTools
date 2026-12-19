"""Mod 版本比较和升级缺件核验均不依赖游戏目录。"""
import pytest

from core.mod_versions import removed_items, version_key


def test_numeric_versions_compare_components_and_trim_trailing_zeros():
    assert version_key("0.0") == (0,)
    assert version_key("1") == version_key("1.0") == version_key(" V01.00.00 ") == (1,)
    assert version_key("1.9") < version_key("v1.10") < version_key("1.10.0.1") < version_key("2")
    assert version_key("0.10.0") == (0, 10)
    assert version_key("1.0.123456") == (1, 0, 123456)


@pytest.mark.parametrize("text", [
    None, True, 1, 1.2, b"1", "", " ", "unknown", "latest", "v", "v 1.0", "Version 1.2",
    ".1", "1.", "1..0", "-1", "1.-1", "+2", "1e3", "１.０", "2.0rc1", "2.0-beta", "1+build",
    "2026", "202612", "20261216", "2026-12-16", "2026/12/16", "V2026.12.16", "16.12.2026",
    "12.16.2026", "2026年12月16日", "1.0.0.1.2", "1.9999999", "9" * 5000,
])
def test_unordered_versions(text):
    assert version_key(text) is None


def test_removed_items_keeps_original_references_in_order_across_outfits():
    first = {"category": 112, "slot": 7, "localSlot": 8, "property": "unknown", "outfit": 3}
    repeated = dict(first, outfit=5, property="other", localSlot=9)
    other = {"CategoryNo": 111, "Slot": 7, "LocalSlot": 8}
    old = {(112, 7): "A", (111, 7): "A", (112, 8): "B", (111, 9): "Unreferenced"}
    new = {(112, 8): "Renamed", (111, 8): "A"}
    refs = [first, other, repeated, {"category": 112, "slot": 8}, {"category": 112, "slot": 999}]
    result = removed_items(iter(refs), old, new)
    assert result == [first, other]
    assert result[0] is first and result[1] is other


def test_missing_or_ambiguous_evidence_does_not_prove_removal():
    refs = [{"category": 112, "slot": 7}]
    old = {(112, 7): ""}
    ambiguous = {(112, 7): None}
    assert removed_items(refs, None, {}) == []
    assert removed_items(refs, old, None) == []
    assert removed_items(refs, ambiguous, {}) == []
    assert removed_items(refs, old, ambiguous) == []
    assert removed_items(refs, old, {}) == refs


def test_missing_slot_is_not_replaced_with_local_slot_or_coerced():
    old = {(1, 0): "A", (1, -1): "B"}
    refs = [{"category": 1, "localSlot": 0}, {"CategoryNo": 1, "LocalSlot": 0},
            {"category": True, "slot": 0}, {"category": 1, "slot": False},
            {"category": 1, "slot": -1}, {"category": 1, "slot": "0"}]
    assert not removed_items(refs, old, {})
    assert removed_items([{"category": 1, "slot": 0}], old, {}) == [{"category": 1, "slot": 0}]
