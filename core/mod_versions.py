"""配布包中同一 GUID 的版本比较和物品变更核对。"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping


# 支持常见的主、次、修订、构建号。限制位数，避免把长编号或时间戳当作版本。
_VERSION = re.compile(r"[vV]?([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})")
_Items = Mapping[tuple[int, int], str | None]


def version_key(value: object) -> tuple[int, ...] | None:
    """仅比较明确的数字版本。None 表示无法排序，不应当作 0 或最新版本。"""
    if not isinstance(value, str) or not (match := _VERSION.fullmatch(value.strip())):
        return None
    parts = [int(part) for part in match[1].split(".")]
    # 年、年月、年开头的日期，以及日/月在前的点分日期都可能与版本号混淆。
    first = parts[0]
    if 1900 <= first <= 2199 or (1900 <= first // 100 <= 2199 and 1 <= first % 100 <= 12):
        return None
    if (len(parts) == 3 and 1900 <= parts[2] <= 2199
            and 1 <= min(parts[:2]) <= 12 and max(parts[:2]) <= 31):
        return None
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def removed_items(refs: Iterable[dict], old_items: _Items | None, new_items: _Items | None) -> list[dict]:
    """传入同一 GUID 的引用和完整物品表，按类别、原始 Slot 保留首条确认消失的引用。"""
    if old_items is None or new_items is None:
        return []

    removed = {}
    for ref in refs:
        category = ref.get("CategoryNo", ref.get("category"))
        slot = ref.get("Slot", ref.get("slot"))
        if type(category) is not int or type(slot) is not int or min(category, slot) < 0:
            continue
        key = category, slot
        # 旧表的 None 表示重复行，无法核实。新表即便有重复行，也不能认定物品已消失。
        if old_items.get(key) is not None and key not in new_items:
            removed.setdefault(key, ref)
    return list(removed.values())


def select_latest(packages: Iterable[dict]) -> dict[str, list[dict]]:
    """按游戏过滤后再选版。最高版本含多种内容或有不可比较的版本时交回冲突处理。"""
    grouped = defaultdict(list)
    for package in packages:
        grouped[package["guid"]].append(package)
    older = {}
    for guid, rows in grouped.items():
        if len({r["sha256"] for r in rows}) < 2:
            continue
        versions = [version_key(r["version"]) for r in rows]
        if None in versions:
            continue
        latest = max(versions)
        winners = [r for r, v in zip(rows, versions) if v == latest]
        if len({r["sha256"] for r in winners}) != 1:
            continue
        older[guid] = [r for r, v in zip(rows, versions) if v < latest]
        for row in older[guid]:
            row["supersededBy"] = winners[0]["version"]
    return older


def warn_removed_items(cards, older, latest):
    """只提示本批卡片引用、旧版有据可查且在新版已消失的物品。"""
    if not older:
        return []
    guid, version = latest["guid"], latest["version"]
    warning = f"Mod冲突，卡片引用了Mod：{guid}的旧版本物品，但该物品在新版本{version}中缺失，请手动修复"
    affected = []
    for card in cards:
        refs = [r for r in card["refs"] if r["guid"] == guid]
        missing = {
            (ref["category"], ref["slot"])
            for old in older
            for ref in removed_items(refs, old.get("_items"), latest.get("_items"))
        }
        if missing:
            card.setdefault("versionWarnings", []).append(warning)
            card.setdefault("removedItems", {})[guid] = [list(key) for key in sorted(missing)]
            affected.append(card)
    if affected:
        latest.setdefault("versionWarnings", []).append(warning)
    return affected
