"""配布包只读清单。归档内的名字仅用于展示，不用作落盘路径。"""
from __future__ import annotations

import csv
import hashlib
import io
import lzma
import math
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile
import zlib
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext
from pathlib import Path, PureWindowsPath

from PIL import Image

from core import kk_card, resource_index, settings, write_guard
from core.inventory import additional_dirs, check_cancel, digest_file, fingerprint, linked, walk
from core.mod_index import manifest_root
from core.sevenzip import engine as _engine


_MAX_EXPANDED = 8 * 1024**3
_MAX_ENTRIES = 20_000
_ARCHIVE_LIMIT_MESSAGE = f"解压错误：安装包超过安全限制（文件数>{_MAX_ENTRIES}或体积超过{_MAX_EXPANDED // 1024**3}GB）"
_MAX_PIXELS = 4096**2
_FIRST_PART = re.compile(r"(?i)(.+\.(?:7z|zip))\.(\d{3,})$|(.+\.part)(\d+)\.rar$")
_SIDE_PART = re.compile(r"\.[zr]\d{2,}", re.I)
_MEMBER_TYPES = {".png", ".jpg", ".jpeg", ".txt", ".zipmod", ".zip"}
_PREVIEW = re.compile(r"(?i)preview|readme|^tips|说明|指南|导引|预览|效果图|使用方法")


def _source_path(root):
    """先检查各层入口，绝不先 resolve 到链接指向的文件。"""
    path = Path(root).absolute()
    try:
        for part in (*reversed(path.parents), path):
            st = part.lstat()
            if linked(st) or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                return None
    except FileNotFoundError:
        raise ValueError("请选择存在的文件夹或配布包") from None
    return path.resolve()


def _source_files(root, event):
    """扫描与写入前的来源复核共用同一过滤条件。"""
    paths = walk(root, event, skip_links=True) if root.is_dir() else [(root, root.lstat())]
    for path, st in paths:
        suffix = path.suffix.lower()
        if (suffix in _MEMBER_TYPES or suffix in (".rar", ".7z")
                or _FIRST_PART.fullmatch(path.name) or _SIDE_PART.fullmatch(suffix)):
            yield path, st


def _zip_special(entry):
    kind = stat.S_IFMT(entry.external_attr >> 16)
    return kind not in (0, stat.S_IFREG, stat.S_IFDIR) or bool(entry.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _is_mod_zip(path):
    if path.suffix.lower() != ".zip":
        return False
    try:
        with zipfile.ZipFile(path) as z:
            return any(e.filename.casefold() == "manifest.xml" and not _zip_special(e) for e in z.infolist())
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def _sources(root, event):
    """按外层压缩包和未打包文件夹分组。连续分卷只读一次。"""
    loose, archives = [], {}
    for path, _ in _source_files(root, event):
        part = _FIRST_PART.fullmatch(path.name)
        if part:
            digits = part[2] or part[4]
            first = (part[1] + "." if part[1] else part[3]) + "1".zfill(len(digits))
            path = path.with_name(first if part[1] else first + ".rar")
        elif _SIDE_PART.fullmatch(path.suffix):
            path = path.with_suffix(".rar" if path.suffix[1].lower() == "r" else ".zip")
        elif path.suffix.lower() not in (".zip", ".rar", ".7z") or _is_mod_zip(path):
            loose.append(path)
            continue
        archives[path] = None
    if loose:
        base = root if root.is_dir() else root.parent
        if archives and all(p.parent != base for p in loose):
            groups = defaultdict(list)
            for p in loose:
                groups[base / p.relative_to(base).parts[0]].append(p)
            yield from groups.items()
        else:
            yield base, loose
    for path in archives:
        yield path, None


def _volumes(path):
    """7-Zip 会自行打开相邻分卷，调用前也要核实这些路径。"""
    try:
        st = path.lstat()
    except FileNotFoundError:
        raise ValueError("缺少首卷") from None
    if linked(st) or not stat.S_ISREG(st.st_mode):
        return {}
    result = {path: fingerprint(path, st)}
    part = _FIRST_PART.fullmatch(path.name)
    if part:
        prefix, suffix = (part[1] + ".", "") if part[1] else (part[3], ".rar")
        pattern = re.compile(re.escape(prefix) + r"(\d+)" + re.escape(suffix), re.I)
        start = 1
    elif path.suffix.lower() in (".zip", ".rar"):
        pattern = re.compile(re.escape(path.stem) + r"\." + path.suffix[1] + r"(\d{2,})", re.I)
        start = 0 if path.suffix.lower() == ".rar" else 1
    else:
        return result
    parts = []
    for other in path.parent.iterdir():
        match = pattern.fullmatch(other.name)
        if match:
            st = other.lstat()
            if linked(st) or not stat.S_ISREG(st.st_mode):
                return {}
            result[other] = fingerprint(other, st)
            parts.append(int(match[1]))
    if sorted(parts) != list(range(start, start + len(parts))):
        raise ValueError("分卷缺失或编号重复")
    return result


def _member_name(name):
    value = name.replace("\\", "/").removesuffix("/")
    parts = value.split("/")
    if (not value or len(value) > 4096 or re.search(r'[<>:"|?*\x00-\x1f]', value)
            or any(not p or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in parts)):
        raise ValueError("解压错误：压缩包含非法路径")
    return value


def _zip_members(archive):
    if len(archive.infolist()) > _MAX_ENTRIES:
        raise ValueError(_ARCHIVE_LIMIT_MESSAGE)
    known_roots = {e.orig_filename.partition("/")[0] for e in archive.infolist()
                   if e.flag_bits & 0x800 and not _zip_special(e)}
    for entry in archive.infolist():
        if _zip_special(entry):
            continue
        name = entry.orig_filename
        # 部分 ZIP 混用 UTF-8 和旧代码页。仅用已声明的同名顶层目录核对旧编码。
        if not entry.flag_bits & 0x800:
            raw = name.encode("cp437")
            for codec in ("utf-8", "cp932", "gbk"):
                try:
                    decoded = raw.decode(codec)
                except UnicodeError:
                    continue
                if codec == "utf-8" or ("/" in decoded and decoded.partition("/")[0] in known_roots):
                    name = decoded
                    break
        if entry.flag_bits & 1:
            raise ValueError("压缩包有密码，请先解压，再选择解压后的文件夹")
        yield _member_name(name), entry.file_size, None if entry.is_dir() else entry


def _verify_mod(path, event):
    """只允许完整的资源归档。zipmod 永远按原包复制，绝不解出其中的文件。"""
    executable = (".exe", ".dll", ".dl_", ".com", ".msi", ".cmd", ".bat", ".ps1", ".vbs",
                  ".scr", ".lnk", ".url", ".hta", ".js", ".jar", ".py", ".sh")
    with zipfile.ZipFile(path) as z:
        # 整包复制无法仅排除其中的特殊成员，故忽略该 Mod，继续处理其他资源。
        if any(_zip_special(entry) for entry in z.infolist()):
            return False
        manifest = manifest_root(z)
        if manifest.tag != "manifest" or len(manifest.findall("guid")) != 1:
            raise ValueError("Zipmod XML格式异常或 GUID 不唯一")
        names = set()
        total = 0
        for name, size, member in _zip_members(z):
            check_cancel(event)
            key = name.casefold()
            total += size
            if key in names or len(names) >= _MAX_ENTRIES or total > _MAX_EXPANDED:
                raise ValueError(f"Zipmod违反安全限制（含重复路径、文件数>{_MAX_ENTRIES}或体积超过{_MAX_EXPANDED // 1024**3} GB）")
            names.add(key)
            if member is None:
                continue
            if key.startswith(("bepinex/", "userdata/", "plugins/")) or key.endswith(executable):
                raise ValueError("Mod 混有程序或游戏目录文件，跳过自动安装")
            with z.open(member) as stream:
                while stream.read(1024**2):
                    check_cancel(event)
    return True


def _copy_limited(src, dest, limit, event):
    total = 0
    while True:
        check_cancel(event)
        chunk = src.read(1024**2)
        if not chunk:
            return total
        total += len(chunk)
        if total > limit:
            raise ValueError("归档展开量超过限制")
        dest.write(chunk)


def _seven(path, member, dest, limit, event):
    # 只接收标准输出。即使归档实际内容与列表不符，解压器也不能按成员名创建文件。
    exe = _engine()
    cmd = ["l", "-slt", "-ba"] if member is None else ["x", "-so", "-spd"]
    args = [str(exe), *cmd, "-sccUTF-8", "-bd", "--", str(path)]
    if member is not None:
        args.append(member)
    with subprocess.Popen(args, cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            count = _copy_limited(proc.stdout, dest, limit, event)
            if proc.wait() != 0:
                raise ValueError("归档读取失败，请检查分卷、密码和文件完整性")
            return count
        finally:
            if proc.poll() is None:
                proc.kill()


def _seven_members(path, event):
    listing = io.BytesIO()
    _seven(path, None, listing, 16 * 1024**2, event)
    blocks = listing.getvalue().decode("utf-8").replace("\r\n", "\n").strip("\n").split("\n\n")
    if len(blocks) > _MAX_ENTRIES:
        raise ValueError(_ARCHIVE_LIMIT_MESSAGE)
    ignored, members = set(), []
    for block in blocks:
        check_cancel(event)
        fields = {}
        for line in block.splitlines():
            key, sep, value = line.partition(" = ")
            if not sep or key in fields:
                raise ValueError("解压错误：文件列表解析失败")
            fields[key] = value
        name = fields.get("Path", "")
        attrs = fields.get("Attributes", "")
        key = name.replace("\\", "/").rstrip("/").casefold()
        if (any(fields.get(k) for k in ("Symbolic Link", "Hard Link", "Copy Link"))
                or fields.get("Reparse Point") not in (None, "", "-")
                or fields.get("Alternate Stream") == "+" or "L" in attrs
                or re.search(r"(?:^|\s)[lbpcs][rwxstST-]{9}", attrs + " " + fields.get("Mode", ""))):
            ignored.add(key)
            continue
        if fields.get("Encrypted") == "+":
            raise ValueError("压缩包有密码，请先解压，再选择解压后的文件夹")
        is_dir = fields.get("Folder") == "+" or attrs.startswith("D")
        members.append((key, name, int(fields.get("Size", "-1")), is_dir))
    # 7-Zip 按名称读取，链接与普通文件同名时无法单独指定后者。
    for key, name, size, is_dir in members:
        if key not in ignored:
            yield _member_name(name), size, None if is_dir else name


@contextmanager
def _unpack(path, root, event):
    volumes = _volumes(path)
    if not volumes:
        yield []
        return
    tmp = Path(tempfile.gettempdir())
    write_guard.ensure_writable(tmp)
    tmp = tmp.resolve()
    cfg = settings.load()
    games = [Path(cfg[k]).resolve() for k in ("kk_game_dir", "kks_game_dir") if cfg.get(k)]
    roots = [root, *games, *(Path(p).resolve() for p in cfg.get("mod_dirs", []) if p)]
    for game in games:
        roots.extend(Path(p) for p in additional_dirs(game))
    if any(tmp.is_relative_to(p) for p in roots):
        raise ValueError("临时目录落在来源或游戏扫描范围内")
    is_zip = path.suffix.lower() == ".zip" and len(volumes) == 1
    with (zipfile.ZipFile(path) if is_zip else nullcontext()) as archive:
        members = []
        names = set()
        total = 0
        for name, size, member in (_zip_members(archive) if archive else _seven_members(path, event)):
            check_cancel(event)
            if name.casefold() in names:
                raise ValueError(f"归档内路径重复 {name}")
            names.add(name.casefold())
            if member is None or Path(name).suffix.lower() not in _MEMBER_TYPES:
                continue
            total += size
            if size < 0 or total > _MAX_EXPANDED:
                raise ValueError(_ARCHIVE_LIMIT_MESSAGE)
            members.append((name, size, member))
        if total > shutil.disk_usage(tmp).free:
            raise ValueError("临时卷可用空间不足")
        with tempfile.TemporaryDirectory(prefix="kktools-inventory-", dir=tmp) as work:
            files = []
            for i, (name, size, member) in enumerate(members):
                check_cancel(event)
                suffix = Path(name).suffix.lower()
                target = Path(work) / f"{i}{suffix}"
                with target.open("xb") as out:
                    if archive:
                        with archive.open(member) as src:
                            actual = _copy_limited(src, out, size, event)
                    else:
                        actual = _seven(path, member, out, size, event)
                if size != actual:
                    raise ValueError(f"归档成员长度不符 {name}")
                files.append((name, target))
            if _volumes(path) != volumes:
                raise ValueError("压缩包已更新，请重新扫描")
            yield files


def _pixels(src, dimensions=None):
    with Image.open(src, formats=["PNG", "JPEG"]) as image:
        if dimensions is not None and image.size not in dimensions:
            return None
        if image.width * image.height > _MAX_PIXELS:
            raise ValueError("像素数超过预览限制")
        return image.width, image.height, hashlib.sha256(image.convert("RGBA").tobytes()).hexdigest()


def _textures(plugin, entry):
    """只遍历有实际引用的贴图，保留独立于纹理 ID 的槽位和换装信息。"""
    unpack = resource_index.unpack_extension
    data = entry[1]
    if not data:
        return
    if plugin == "KSOX":
        if entry[0] != 2:
            raise ValueError("暂不支持此 KSOX 版本")
        for outfit, slots in unpack(data["Lookup"]).items():
            for slot, tex_id in slots.items():
                yield tex_id, data[f"_TextureID_{tex_id}"], {"outfit": int(outfit), "type": int(slot)}
    elif plugin == "KCOX":
        if entry[0] != 1:
            raise ValueError("暂不支持此 KCOX 版本")
        for outfit, slots in unpack(data["Overlays"]).items():
            for slot, record in slots.items():
                if record[0]:
                    yield f"{outfit}/{slot}", record[0], {"outfit": int(outfit), "slot": str(slot)}
    else:
        dictionary = unpack(data.get("TextureDictionary") or {})
        for row in unpack(data.get("MaterialTexturePropertyList") or []):
            tex_id = row.get("TexID")
            if tex_id is not None:
                keys = ("CoordinateIndex", "ObjectType", "Slot", "MaterialName", "Property")
                yield tex_id, dictionary[tex_id], {k: str(row[k]) for k in keys if k in row}


def _match_textures(cards, candidates, event):
    dimensions = {tuple(p["size"]) for p in candidates if "size" in p}
    for card, path in cards:
        check_cancel(event)
        matched = defaultdict(list)
        errors = []
        try:
            ex = resource_index.card_extensions(path)
        except (ValueError, TypeError, IndexError, KeyError, AttributeError, StopIteration,
                OSError, struct.error, kk_card.KKCardError) as exc:
            errors.append(str(exc))
            ex = {}
        card["textureCounts"] = {}
        card["ksoxSlots"] = []
        for plugin, key in (("KSOX", "KSOX"), ("KCOX", "KCOX"),
                            ("MaterialEditor", "com.deathweasel.bepinex.materialeditor")):
            if not ex.get(key):
                continue
            textures = {}
            try:
                for tex_id, blob, use in _textures(plugin, ex[key]):
                    textures.setdefault(tex_id, (blob, []))[1].append(use)
                card["textureCounts"][plugin] = len(textures)
                if plugin == "KSOX":
                    card["ksoxSlots"] = [
                        dict(use, id=str(tex_id)) for tex_id, (_, uses) in textures.items() for use in uses
                    ]
                if plugin == "MaterialEditor":
                    stored = resource_index.unpack_extension(ex[key][1].get("TextureDictionary") or {})
                    card["unusedMaterialTextures"] = sorted(str(k) for k in stored if k not in textures)
                for tex_id, (blob, uses) in textures.items():
                    check_cancel(event)
                    digest = hashlib.sha256(blob).hexdigest()
                    pixels = None
                    if dimensions and any(digest != p["sha256"] for p in candidates):
                        try:
                            pixels = _pixels(io.BytesIO(blob), dimensions)
                        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                            errors.append(f"{plugin} 纹理 {tex_id} 无法比对像素")
                    for p in candidates:
                        if digest == p["sha256"]:
                            mode = "bytes"
                        elif pixels and p.get("pixelHash") == pixels[2] and tuple(p["size"]) == pixels[:2]:
                            mode = "pixels"
                        else:
                            continue
                        matched[p["path"]].append({"card": card["path"], "plugin": plugin, "id": str(tex_id),
                                                  "match": mode, "uses": uses})
            except (ValueError, TypeError, IndexError, KeyError, AttributeError, StopIteration) as exc:
                errors.append(f"{plugin} 引用未解析 {exc}")
        if errors:
            card["textureErrors"] = errors
            card["reason"] += "，内嵌贴图出现问题，请核验"
        for p in candidates:
            if p["path"] in matched:
                p["matches"].extend(matched[p["path"]])
            elif errors or "pixelHash" not in p:
                p["unknownCards"].append(card["path"])
            else:
                p["unmatchedCards"].append(card["path"])
    for p in candidates:
        modes = {m["match"] for m in p["matches"]}
        if modes:
            mode = "bytes" if "bytes" in modes else "pixels"
            note = "卡内已有完全一致的贴图" if mode == "bytes" else "卡内已有外观一致的贴图"
            if p["unmatchedCards"] or p["unknownCards"]:
                note += "，其他卡单独确认"
        elif p["unknownCards"] or "pixelHash" not in p:
            mode, note = "unknown", "贴图未能完整核验"
        else:
            mode, note = "unmatched", "没有匹配的内嵌贴图，跳过"
        p.update(textureMatch=mode, reason=note)


def _assign_card_target(row, game):
    """按指定游戏规划去向。转换仅改变原生版本，服装、插件与贴图沿用原始数据。"""
    kind = row["kind"]
    effective = row["game"] if row["game"] != "?" else (game if kind != "character" else "")
    row.update(targetGame=effective, target="")
    if game and effective and game != effective:
        row["reason"] = "属于另一游戏，保留原卡"
    elif not effective:
        row["reason"] = "游戏版本待确认"
    elif kind == "scene":
        row.update(target="UserData/studio/scene", reason="场景依赖待核验")
    elif kind == "character" and row["sex"] is None:
        row["reason"] = "角色性别待核验"
    else:
        folder = "UserData/coordinate" if kind == "coordinate" else "UserData/chara/" + ("female" if row["sex"] else "male")
        row.update(target=folder, reason="按指定游戏归位" if row["game"] == "?" else "按卡片版本归位")
    if row["errors"]:
        row["reason"] += "，依赖解析出现问题，请核验"
    if row.get("textureErrors"):
        row["reason"] += "，内嵌贴图出现问题，请核验"


def _assign_shaders(row, game):
    if game:
        row["shaders"] = resource_index.shader_names(row, game)
        if not row["error"] and row.get("shaderOnly") and not row["shaders"]:
            row["error"] = row["reason"] = f"着色器包未声明适用于 {game} 的着色器"


def _inspect(source, name, path, game, event):
    out = dict(source=str(source), path=name, name=Path(name).name, bytes=path.stat().st_size,
               sha256=digest_file(path, event), kind="other", target="", game="?", reason="未识别的文件，跳过")
    with path.open("rb") as f:
        signature = f.read(8)
        if signature == kk_card.PNG_SIGNATURE:
            f.seek(0)
            if not kk_card._skip_first_png_stream(f) or f.tell() > out["bytes"]:
                out.update(kind="unknown", reason="PNG 数据不完整")
                return out
            tail = f.tell() < out["bytes"]
            tail_offset = f.tell()
    if signature == kk_card.PNG_SIGNATURE and tail:
        if out["bytes"] > 512 * 1024**2:
            out.update(kind="unknown", reason="卡片超出预览上限")
            return out
        try:
            with Image.open(path, formats=["PNG"]) as cover:
                cover.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            out.update(kind="unknown", reason="PNG 校验失败，跳过")
            return out
        info = resource_index.describe_card(path)
        kind = info["kind"]
        if kind == "scene":
            with path.open("rb") as stream:
                stream.seek(tail_offset)
                body = stream.read()
            if b"KStudio" not in body and "【KoiKatuChara".encode() not in body:
                kind = "unknown"
        if kind not in ("character", "coordinate", "scene"):
            out.update(kind="unknown", reason="未知 PNG 尾部数据，待确认")
            return out
        out.update({k: info[k] for k in ("kind", "game", "sex", "author", "authors", "state", "refs", "errors", "shaders")})
        if info.get("uarOnlyFailure"):
            out["uarOnlyFailure"] = True
        out["name"] = info["name"] or out["name"]
        _assign_card_target(out, game)
    elif signature == kk_card.PNG_SIGNATURE:
        if _PREVIEW.search(out["name"]):
            out.update(kind="png", textureMatch="preview", reason="疑似预览或说明图，跳过")
        else:
            out.update(kind="png", matches=[], unknownCards=[], unmatchedCards=[])
            try:
                width, height, pixels = _pixels(path)
                out.update(size=[width, height], pixelHash=pixels)
            except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
                out.update(textureMatch="unknown", reason="无法解码像素")
    elif signature.startswith(b"\xff\xd8\xff"):
        out.update(kind="jpg", reason="非PNG图片，跳过")
    elif path.suffix.lower() == ".zipmod" or _is_mod_zip(path):
        package = resource_index.describe_package(path)
        out.update({k: package[k] for k in ("guid", "author", "version", "games", "error")})
        out.update(kind="mod", name=package["name"] or out["name"], referencedBy=[], reason=package["error"] or "待核验引用",
                   shaders=package["shaders"], shaderGames=package.get("shaderGames", {}), shaderOnly=package.get("shaderOnly", False))
        _assign_shaders(out, game)
        games = {resource_index.game_code(x) for x in package["games"]}
        if len(games) == 1:
            out["game"] = games.pop()
    elif path.suffix.lower() == ".txt":
        out.update(kind="txt", reason="附带文档，跳过")
    elif path.suffix.lower() == ".png":
        out.update(kind="unknown", reason="PNG 文件头无效")
    return out


def _shoe_parameters(path):
    if path.stat().st_size > 64 * 1024:
        return False
    try:
        values = {}
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip() and not line.lstrip().startswith(("#", ";")):
                key, value = line.split("=", 1)
                if key.strip() in values or not math.isfinite(float(value)):
                    return False
                values[key.strip()] = float(value)
        return {"angleAnkle", "angleLeg", "height"} <= values.keys()
    except ValueError:
        return False


def _group(source, members, game, event, on_character=None):
    files, cards, textures = [], [], []
    for name, path in members:
        check_cancel(event)
        before = fingerprint(path)
        row = _inspect(source, name, path, game, event)
        if row["kind"] == "character" and on_character is not None:
            on_character(row, path)
        if row["kind"] in ("character", "coordinate"):
            cards.append((row, path))
        elif row["kind"] == "png" and "matches" in row:
            textures.append(row)
        elif row["kind"] == "txt":
            row["_shoe"] = _shoe_parameters(path)
        elif row["kind"] == "mod":
            try:
                if not _verify_mod(path, event):
                    continue
                items = {}
                for item in resource_index.iter_package_items(path):
                    check_cancel(event)
                    key = item["category"], item["slot"]
                    # 同一类别和 Slot 出现两行时，不能凭遍历顺序认定鞋名。
                    items[key] = None if key in items else item["name"]
                row["_items"] = items
            except (ValueError, IndexError, KeyError, RuntimeError, EOFError, csv.Error, zipfile.BadZipFile,
                    zlib.error, lzma.LZMAError) as exc:
                if not row["error"]:
                    row["error"] = row["reason"] = f"Mod 无法核验 {exc}"
        if fingerprint(path) != before:
            raise ValueError(f"配布包文件已更新{name}")
        files.append(row)
    _match_textures(cards, textures, event)
    return files


def _link_resources(files, game, stiletto_version, issues, *, for_install=False):
    """按整包核验。不能把不同版本的物品表拼接成一个满足要求的版本。"""
    mods, shoes = defaultdict(list), defaultdict(list)
    conflicts = set()
    for row in files:
        if row["kind"] == "mod" and not row["error"]:
            mods[row["guid"]].append(row)
    for card in files:
        if card["kind"] not in ("character", "coordinate"):
            continue
        needed = defaultdict(list)
        for ref in card["refs"]:
            needed[ref["guid"]].append(ref)
        card["missing"], card["conflicts"], card["otherSources"] = [], [], []
        mismatched = 0
        for guid, refs in needed.items():
            for ref in refs:
                valid = resource_index._property_valid(ref)
                if valid is None:
                    ref["propertyState"] = "unknown"
                elif valid:
                    ref["propertyState"] = "verified"
                else:
                    ref["propertyState"] = "conflict"
                    mismatched += 1
            if any(r["propertyState"] == "conflict" for r in refs):
                card["missing"].append(guid)
                continue
            candidates = []
            for mod in mods[guid]:
                games = {resource_index.game_code(g) for g in mod["games"]}
                if games and card["targetGame"] and card["targetGame"] not in games:
                    continue
                if all(mod["_items"].get((r["category"], r["slot"])) is not None for r in refs):
                    candidates.append(mod)
            if not candidates:
                card["missing"].append(guid)
                continue
            conflict = len({m["sha256"] for m in candidates}) > 1
            if conflict:
                card["conflicts"].append(guid)
            elif not any(m["source"] == card["source"] for m in candidates):
                card["otherSources"].append(guid)
            for mod in candidates:
                link = {"card": card["path"], "source": card["source"], "game": card["targetGame"],
                        "references": len(refs), "conflict": conflict, "ordinals": [r["ordinal"] for r in refs]}
                mod["referencedBy"].append(link)
                if card["target"] and not conflict:
                    for ref in refs:
                        if ref["category"] == 112 and ref["propertyState"] == "verified":
                            name = mod["_items"][112, ref["slot"]]
                            if name:
                                heel = dict(link, guid=guid, slot=ref["slot"])
                                if heel not in shoes[name + ".txt"]:
                                    shoes[name + ".txt"].append(heel)
        # 安装清单还需结合游戏现场和实际写入计划判断缺失，不能沿用只读盘点的结论。
        if for_install:
            continue
        if card["missing"]:
            card["reason"] += f"，本批配布包未能核实{len(card['missing'])}个 ModID"
        if card["conflicts"]:
            card["reason"] += f"，{len(card['conflicts'])}个Mod出现版本冲突"
        if card["otherSources"]:
            card["reason"] += f"，{len(card['otherSources'])} 个 ModID 由其他配布包提供"
        if mismatched:
            card["reason"] += f"，{mismatched}条物品属性与类别不匹配"
    for guid, packages in mods.items():
        selected = [m for m in packages if any(r["game"] and (not game or game == r["game"]) for r in m["referencedBy"])]
        conflict = len({m["sha256"] for m in selected}) > 1
        if conflict:
            conflicts.add(guid)
            issues.append(f"检测到GUID重复：{guid}，请手动核对并处理冲突")
        for mod in packages:
            mod.pop("_items")
            if mod in selected:
                if conflict:
                    mod["reason"] = "检测到模组GUID重复且数据存在差异，请检查"
                else:
                    mod.update(target="mods/KKTools", reason=f"已匹配 {len(mod['referencedBy'])} 张卡的物品引用")
            else:
                target = f" {game} " if game else ""
                mod["reason"] = f"本批未匹配到引用该 zipmod 的{target}角色卡或服装卡"

    version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:\.\d+)?", stiletto_version)
    txts = defaultdict(list)
    for row in files:
        if row["kind"] == "txt":
            txts[row["name"]].append(row)
    for name, items in txts.items():
        conflict = len({r["sha256"] for r in items}) > 1
        for row in items:
            valid = row.pop("_shoe")
            if name not in shoes:
                continue
            row.update(stiletto=True, referencedBy=shoes[name])
            if conflict:
                row["reason"] = "鞋名相同但配置不同，禁止改名或覆盖"
            elif any(link["guid"] in conflicts for link in shoes[name]):
                row["reason"] = "鞋子所属的 Mod 存在版本冲突，无法确定适用的高跟鞋配置"
            elif not valid:
                row["reason"] = "高跟鞋插件配置存在无效参数"
            elif not version:
                row["reason"] = "鞋名精确命中，Stiletto 未启用或版本未知"
            else:
                modern = tuple(map(int, version.groups())) >= (2, 4, 0)
                row.update(reason=f"鞋名精确命中，Stiletto {stiletto_version}",
                           target="BepInEx/config/Stiletto/Heels" if modern else "BepInEx/Stiletto")


def _scan_distributions(root, game, progress, cancel_event, on_character=None):
    """只解包一次，在临时成员仍可读时预演选中的角色卡转换。"""
    if game not in ("", "KK", "KKS"):
        raise ValueError("目标游戏必须是 KK 或 KKS，也可暂不指定")
    check_cancel(cancel_event)
    if root is None:
        return [], [], 0
    issues, files = [], []
    sources = list(_sources(root, cancel_event))
    groups = 0
    for i, (source, paths) in enumerate(sources):
        check_cancel(cancel_event)
        if progress:
            progress(i, len(sources), f"只读检查 {source.name}")
        try:
            if paths is None:
                with _unpack(source, root, cancel_event) as members:
                    rows = _group(source, members, game, cancel_event, on_character)
            else:
                rows = _group(source, [(p.relative_to(source).as_posix(), p) for p in paths], game, cancel_event, on_character)
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error, lzma.LZMAError) as exc:
            issues.append(f"{source}：{exc}")
            continue
        if rows:
            files.extend(rows)
            groups += 1
    check_cancel(cancel_event)
    if progress:
        progress(len(sources), len(sources), "配布包清单完成")
    return files, issues, groups


def inventory_distributions(root: Path, game: str, progress=None, cancel_event=None, *, stiletto_version="") -> dict:
    """只读解析一个配布包或文件夹，列出建议位置，不向游戏目录写入文件。"""
    files, issues, groups = _scan_distributions(_source_path(root), game, progress, cancel_event)
    _link_resources(files, game, stiletto_version, issues)
    return _summarize(files, issues, groups)


def _summarize(files, issues, groups):
    unique = {}
    for row in files:
        row["duplicate"] = row["sha256"] in unique
        unique[row["sha256"]] = row["bytes"]
    return {"files": files, "issues": issues, "groups": groups, "counts": dict(Counter(r["kind"] for r in files)),
            "totalBytes": sum(r["bytes"] for r in files), "uniqueBytes": sum(unique.values())}
