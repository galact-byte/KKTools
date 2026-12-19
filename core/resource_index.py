"""只读卡片与 Mod 证据。盘点只读清单，规划时再核对候选物品和内容哈希。"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Iterator
from zipfile import BadZipFile, ZipFile

import msgpack

from core import kk_card
from core.mod_index import manifest_root

_UAR_KEYS = ("EC.Core.Sideloader.UniversalAutoResolver", "com.bepis.sideloader.universalautoresolver")
_MATERIAL = "com.deathweasel.bepinex.materialeditor"
_SELECTOR = "com.deathweasel.bepinex.uncensorselector"


def read_error(exc: Exception) -> str:
    """文件名由调用方提供，避免将随机解包路径带入预览和安装清单哈希。"""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    if isinstance(exc, BadZipFile):
        if str(exc).startswith("Bad CRC-32 for file "):
            return f"ZIP 成员 CRC 校验失败，{str(exc).removeprefix('Bad CRC-32 for file ')}"
        if str(exc) == "File is not a zip file":
            return "ZIP 格式无效或文件不完整"
    return str(exc) or type(exc).__name__


def unpack_extension(value):
    if isinstance(value, bytes):
        value = msgpack.unpackb(value, raw=False, strict_map_key=False)
    if isinstance(value, msgpack.ExtType) and value.code == 99:
        stream = msgpack.Unpacker()
        stream.feed(value.data)
        size = next(stream, None)
        if type(size) is not int or not 0 < size <= 16 * 1024**2:
            raise ValueError("KKEx插件中的LZ4数据大小异常")
        data = kk_card._decompress_lz4_block(value.data[stream.tell():], max_output=size)
        if len(data) != size:
            raise ValueError("KKEx插件中的LZ4数据长度异常")
        value = msgpack.unpackb(data, raw=False, strict_map_key=False)
    return value


def _card_blocks(data: bytes, kind: str, result: dict) -> bytes | None:
    if kind == "coordinate":
        result["name"], raw = kk_card.coordinate_extension(data)
        return raw
    if kind != "character":
        raise ValueError("仅支持角色卡与服装卡")
    card = kk_card.KoikatuCard.from_bytes(data)
    if len(card.blocks) != len(card.block_order) or any(
        b.pos < 0 or b.size < 0 or b.pos + b.size > len(card._data_blob) for b in card.block_order
    ):
        raise ValueError("角色卡数据块异常")
    param = card.parameter or {}
    result["name"] = "".join(str(param.get(k) or "") for k in ("lastname", "firstname")) or str(param.get("nickname") or "")
    sex = param.get("sex")
    result["sex"] = sex if type(sex) is int and sex in (0, 1) else None
    # About.userID 只作提示，不以机器标识推定作者。
    result["userId"] = kk_card.extract_author_from_blocks(None, card.blocks.get("About"))[3]
    return card.blocks.get("KKEx")


def _extensions(raw: bytes | None) -> dict:
    if raw is None:
        raise ValueError("KKEx插件扩展数据缺失")
    data = unpack_extension(raw)
    if not isinstance(data, dict):
        raise ValueError("KKEx插件扩展数据解析失败")
    return data


def card_extensions(path: Path) -> dict:
    """供配布包检查直接读取内嵌资源，调用方负责处理缺块及解码错误。"""
    data = Path(path).read_bytes()
    return _extensions(_card_blocks(data, kk_card.classify(data)[0], {}))


def _fields(ex: dict, key: str) -> dict:
    entry = ex.get(key)
    if entry is None:
        return {}
    if not isinstance(entry, (tuple, list)) or len(entry) < 2 or not isinstance(entry[1], dict):
        raise ValueError(f"{key} 扩展格式异常")
    return entry[1]


def _reference(raw: dict, index: int, versions: dict) -> dict:
    guid = raw["ModID"].strip()
    prop = raw.get("Property")
    category, slot = raw.get("CategoryNo"), raw.get("Slot")
    if (not guid or not isinstance(prop, str) or not prop.strip()
            or type(category) is not int or type(slot) is not int or min(category, slot) < 0):
        raise ValueError("物品缺少有效的 ModID、Property、CategoryNo 或 Slot")
    outfit = re.match(r"outfit(\d+)\.", prop)
    return {"guid": guid, "guidRaw": raw["ModID"], "ordinal": index, "property": prop,
            "outfit": int(outfit[1]) if outfit else None, "category": category, "slot": slot,
            "localSlot": raw.get("LocalSlot") if type(raw.get("LocalSlot")) is int else None,
            "author": str(raw.get("Author") or ""), "name": str(raw.get("Name") or ""),
            "version": str(versions.get(guid) or "")}


def _read_uar(ex: dict, result: dict, versions: dict) -> str:
    """逐条保留可读引用。UAR 结果独立于其他插件，不能提前决定能否安装。"""
    errors = result["errors"]
    keys = [key for key in _UAR_KEYS if key in ex]
    result["uarKey"] = next((key for key in keys if ex[key] is not None), "")
    if not keys:
        errors.append("依赖解析失败：缺少 UAR")
        return "missing"
    status = "complete"
    for key in keys:
        entry = ex[key]
        if not isinstance(entry, (tuple, list)) or len(entry) < 2 or not isinstance(entry[1], dict):
            errors.append(f"{key} 扩展格式异常")
            status = "broken"
            continue
        info = entry[1].get("info")
        if info is None:
            errors.append("依赖解析失败：缺少 UAR引用列表")
            if status != "broken":
                status = "missingInfo"
            continue
        if not isinstance(info, list):
            errors.append("依赖解析失败：UAR引用列表格式异常")
            status = "broken"
            continue
        if not info and status == "complete":
            status = "empty"
        for index, blob in enumerate(info):
            try:
                ref = _reference(kk_card.decode_uar_record(blob), index, versions)
                # 新旧扩展共存时两份都检查，按原有优先级只计一次引用。
                if key == result["uarKey"]:
                    result["refs"].append(ref)
            except Exception as exc:
                errors.append(f"UAR[{index}] {exc}")
                status = "broken"
    return status


def _read_resources(ex: dict, result: dict) -> None:
    shaders = unpack_extension(_fields(ex, _MATERIAL).get("MaterialShaderList", [])) or []
    if not isinstance(shaders, list) or any(
        not isinstance(s, dict) or (s.get("ShaderName") is not None and not isinstance(s["ShaderName"], str))
        for s in shaders
    ):
        raise ValueError("着色器引用格式异常")
    result["shaders"] = sorted({s["ShaderName"] for s in shaders if s.get("ShaderName")})
    body = _fields(ex, _SELECTOR).get("BodyGUID")
    if body is not None and not isinstance(body, str):
        raise ValueError("体型引用格式异常")
    result["bodyGuid"] = (body or "").strip()
    rules = unpack_extension(_fields(ex, "madevil.kk.wtf").get("WhateverTheFuckRules", [])) or []
    for rule in rules:
        if (not isinstance(rule, dict) or not isinstance(rule.get("SrcGUID"), str)
                or any(type(rule.get(k)) is not int or rule[k] < 0 for k in ("SrcCategoryNo", "SrcItemID"))):
            raise ValueError("饰品替换来源不完整")
        guid = rule["SrcGUID"].strip()
        if not guid:
            # 仅凭类别和物品编号无法确定来源。保留原卡，继续核对其余规则。
            if result["state"] == "complete":
                result["state"] = "unknown"
            if "饰品替换来源不完整" not in result["errors"]:
                result["errors"].append("饰品替换来源不完整")
            continue
        result["pluginRefs"].append({
            "guid": guid,
            "category": rule["SrcCategoryNo"], "slot": rule["SrcItemID"],
            "property": f"插件饰品 {rule.get('Coordinate')}/{rule.get('Slot')}",
        })


def describe_card(path: Path) -> dict:
    """保留全部换装的出现顺序。缺失扩展、列表缺失、坏记录分开诊断。"""
    result = dict(path=str(path), kind="other", game="?", sex=None, name="", author="", authors=[],
                  state="unknown", refs=[], shaders=[], bodyGuid="", pluginRefs=[], errors=[])
    errors = result["errors"]
    try:
        data = Path(path).read_bytes()
        kind, game, marker = kk_card.classify(data)
        result.update(kind=kind, game=game if game in ("KK", "KKS") else "?", marker=marker)
        if kind not in ("character", "coordinate"):
            return result
        raw = _card_blocks(data, kind, result)
        if raw is None:
            result["uarState"] = "missing"
            errors.append("KKEx插件扩展数据缺失")
            return result
        try:
            ex = _extensions(raw)
        except (ValueError, TypeError, StopIteration, msgpack.UnpackException, kk_card.KKCardError) as exc:
            result.update(state="broken", uarState="unreadable")
            cause = str(exc) or type(exc).__name__
            errors.append(f"KKEx插件扩展数据解析失败，无法读取 UAR（{cause}）")
            return result
        authors = unpack_extension(_fields(ex, "marco.authordata").get("Authors", [])) or []
        if not isinstance(authors, list):
            raise ValueError("作者列表格式异常")
        result["authors"] = [str(a or "") for a in authors]
        result["author"] = next(iter(kk_card._decode_authors_payload(authors)), "")
        versions = unpack_extension(_fields(ex, "MigrationHelper").get("Info", {})) or {}
        if not isinstance(versions, dict):
            raise ValueError("版本提示格式异常")
        result["uarState"] = _read_uar(ex, result, versions)
        if result["uarState"] == "broken":
            result["state"] = "broken"
        elif result["uarState"] in ("complete", "empty"):
            result["state"] = "complete"
        # 先检查其他关键扩展，避免把同时损坏的插件误判为仅 UAR 异常。
        before_resources = len(errors)
        _read_resources(ex, result)
        if result["state"] == "broken" and len(errors) == before_resources:
            result["uarOnlyFailure"] = True
    except Exception as exc:
        errors.append(read_error(exc))
        result["state"] = "broken"
    return result


def game_code(name: str) -> str:
    if not isinstance(name, str):
        return "?"
    value = name.strip().casefold()
    if value in ("kk", "koikatu", "koikatsu", "koikatsu party"):
        return "KK"
    if value in ("kks", "koikatu sunshine", "koikatsu sunshine"):
        return "KKS"
    return "?"


def shader_names(package: dict, game: str) -> list[str]:
    """A multi-game archive can declare different MaterialEditor resources in each section."""
    if package.get("games") and not any(game_code(g) == game for g in package["games"]):
        return []
    return package.get("shaderGames", {}).get(game, package.get("shaders", []))


def _shader_manifest(root, entries: set[str], result: dict) -> None:
    sections = {"MaterialEditor": ("KK", "KKS"), "KK_MaterialEditor": ("KK",),
                "KKS_MaterialEditor": ("KKS",)}
    provided = {"KK": set(), "KKS": set()}
    incomplete = set()
    metadata = set()
    for section in root:
        games = sections.get(section.tag, ())
        for node in ([section] if section.tag == "Shader" else section.findall("Shader")):
            name = node.get("Name", "").strip()
            bundle = node.get("AssetBundle", "").replace("\\", "/").lower()
            if games and name and bundle and "abdata/" + bundle in entries:
                for game in games:
                    provided[game].add(name)
            else:
                incomplete.update(games)
                if name:
                    metadata.add(name)
    result["shaders"] = sorted(provided["KK"] | provided["KKS"])
    result["shaderMetadata"] = sorted(metadata)
    # A missing bundle must not turn a game-specific shader package into a generic Mod.
    if result["shaders"] or incomplete:
        result["shaderGames"] = {game: sorted(names) for game, names in provided.items()}
        result["incompleteShaderGames"] = sorted(incomplete)
        # The minimal runtime accepts shader bundles and their default textures, never item lists or plugins.
        result["shaderOnly"] = not any(
            path.endswith((".dll", ".exe", ".dl_", ".csv", ".zip", ".zipmod", ".bat", ".ps1", ".cmd"))
            or path.startswith(("bepinex/", "userdata/", "abdata/list/", "abdata/studio/"))
            or (path.startswith("abdata/") and not path.endswith(".unity3d"))
            for path in entries if not path.endswith("/")
        ) and all(child.tag in sections or not len(child) for child in root)


def describe_package(path: Path) -> dict:
    """不丢弃同 GUID 版本，不把清单缺失或损坏折叠为没有候选。"""
    result = dict(path=str(path), guid="", name="", version="", author="", games=[], gamesRaw=[],
                  shaders=[], shaderMetadata=[], bodies=[], bodyMetadata=[], migrations=[], error="")
    try:
        with ZipFile(path) as archive:
            root = manifest_root(archive)
            entries = {i.filename.replace("\\", "/").lower() for i in archive.infolist()}
        result["guidRaw"] = root.findtext("guid", "")
        result.update({k: root.findtext(k, "").strip() for k in ("guid", "name", "version", "author")})
        result["gamesRaw"] = [g.text or "" for g in root.findall("game")]
        result["games"] = [g.strip() for g in result["gamesRaw"] if g.strip()]
        if not result["guid"]:
            raise ValueError("manifest.xml 缺少有效 GUID")
        _shader_manifest(root, entries, result)
        for body in root.findall(".//body"):
            guid = body.findtext("guid", "").strip()
            bundle = body.findtext("oo_base/file", "").replace("\\", "/").lower()
            if guid:
                key = "bodies" if bundle and "abdata/" + bundle in entries else "bodyMetadata"
                result[key].append(guid)
        result["migrations"] = [dict(node.attrib) for node in root.findall("./migrationInfo/info")]
    except Exception as exc:
        result["error"] = read_error(exc)
    return result


def iter_package_items(path: Path) -> Iterator[dict]:
    """按 characustom CSV 的原始 ID 枚举物品。不会解压 Unity 资源。"""
    with ZipFile(path) as archive:
        entries = {i.filename.replace("\\", "/").lower() for i in archive.infolist()}
        for item in archive.infolist():
            name = item.filename.replace("\\", "/").lower()
            if not name.startswith("abdata/list/characustom") or not name.endswith(".csv"):
                continue
            if item.file_size > 8 * 1024**2:
                raise ValueError(f"{name} 超出物品表读取上限")
            raw = archive.read(item).decode("utf-8-sig")
            rows = csv.reader(io.StringIO(raw))
            try:
                category = int(next(rows)[0])
                next(rows)
                next(rows)
                header = next(rows)
            except (StopIteration, IndexError, ValueError) as exc:
                raise ValueError(f"{name} 缺少类别或表头") from exc
            for row in rows:
                # 分隔行之后仍可能有物品。截断表格会把后面的 Slot 误报为新版缺失。
                if not row or not any(field.strip() for field in row):
                    continue
                if len(row) < 2:
                    raise ValueError(f"{name} 第 {rows.line_num} 行物品信息不完整")
                fields = dict(zip(header, row))
                bundle = fields.get("MainAB", "")
                yield {"category": category, "slot": int(row[0]), "csv": item.filename,
                       "name": fields.get("Name", ""), "mainAB": bundle,
                       "mainData": fields.get("MainData", ""),
                       "bundlePresent": "abdata/" + bundle.lower() in entries}


_CLOTHES = {
    "Top": 105, "Bot": 106, "Bra": 107, "Shorts": 108, "Gloves": 109, "Pants": 110,
    "Socks": 111, "ShoesInner": 112, "ShoesOuter": 112, "JacketSubA": 210,
}
_CUSTOM = {
    "ChaFileFace.headId": 100, "ChaFileFace.Pupil1": 408, "ChaFileFace.Pupil2": 408,
    "ChaFileBody.detailId": 420, "ChaFileBody.nipId": 423, "ChaFileHair.HairBack": 101,
    "ChaFileHair.HairFront": 102, "ChaFileHair.HairSide": 103, "ChaFileHair.HairOption": 104,
}


def _property_valid(ref: dict) -> bool | None:
    """仅对有映射证据的属性下结论，不能用 LocalSlot 兜底。"""
    prop = re.sub(r"^outfit\d+\.", "", ref["property"])
    if re.fullmatch(r"accessory\d+\.ChaFileAccessory\.PartsInfo\.id", prop):
        return 121 <= ref["category"] <= 130
    expected = _CUSTOM.get(prop)
    if prop.startswith("ChaFileClothes.Clothes"):
        part = prop[len("ChaFileClothes.Clothes"):]
        if re.search(r"Pattern\d+$", part):
            expected = 430
        elif part.endswith("Emblem"):
            expected = 431
        else:
            expected = _CLOTHES.get(part)
    return expected == ref["category"] if expected is not None else None
