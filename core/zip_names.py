"""识别普通 ZIP 的旧代码页。只还原清单名称，读取内容始终用原 ZipInfo。"""
from __future__ import annotations

import re
import struct
import zlib
from collections import defaultdict

try:
    from chardet import detect
except ImportError:
    detect = None


def _unicode_path(extra, raw):
    """Info-ZIP Unicode Path (0x7075) 必须与本条目的原始文件名 CRC 对应。"""
    pos = 0
    while pos + 4 <= len(extra):
        tag, size = struct.unpack_from("<HH", extra, pos)
        pos += 4
        field = extra[pos:pos + size]
        pos += size
        if (tag == 0x7075 and len(field) == size and size > 5 and field[0] == 1
                and struct.unpack_from("<I", field, 1)[0] == zlib.crc32(raw)):
            try:
                return field[5:].decode("utf-8")
            except UnicodeError:
                continue
    return None


# 东亚代码页有大量重叠。仅把常用字区、文字体系和名称中的常见字当作证据。
_HAN = {
    "gb18030": (b"\xb0\xa1", b"\xd7\xf9"),  # GB 2312 一级
    "cp950": (b"\xa4\x40", b"\xc6\x7e"),   # Big5 常用字
    "cp932": (b"\x88\x9f", b"\x98\x72"),   # JIS X 0208 第一水准
}
_COMMON = set("人男女大小新作名中日文語本角色卡片衣服装裝配布鞋靴高跟子图圖画像测试測試文件夹夾目录錄"
              "繁體简体臺灣髪型替版改发髮春夏秋冬花月星桜空音初未来学生模型素材介绍說明置")
_SCRIPTS = (*_HAN, "cp949", "cp1251", "cp866", "cp1252", "cp850", "cp437")


def _hangul_syllable(char):
    # 韩文音节按初声、元音、终声排列。常见开音节和简单收音比任意可解码组合更可信。
    initial, remainder = divmod(ord(char) - 0xAC00, 21 * 28)
    vowel, final = divmod(remainder, 28)
    if initial in (1, 4, 8, 10, 13):
        return False
    if final == 0:
        return vowel in (0, 1, 4, 5, 6, 7, 8, 12, 13, 17, 18, 19, 20)
    return vowel in (0, 4, 6, 8, 13, 18, 20) and final in (1, 4, 8, 16, 17, 19, 21)


def _score(codec, text):
    chars = re.sub(r"[\x00-\x7f]", "", text)
    if codec in ("cp1252", "cp850", "cp437"):
        # 变音字母混排在拉丁词中，比仅能解出一个汉字的候选更可信。
        if (re.fullmatch(r"[À-ÖØ-öø-ýÿŒœŠšŽž]+", chars)
                and re.search(r"[a-zA-Z][ß-öø-ÿœšž]|[À-ÖØ-öø-ÿŒœŠšŽž][a-z]", text)
                and not re.search(r"[a-z][À-ÖØ-Þ]", text)):
            return 4 if re.search(r"[A-Za-z]{3}", text.rsplit(".", 1)[0]) else 2
        return 0
    if codec in ("cp1251", "cp866"):
        if re.fullmatch(r"[А-ЯЁа-яё]{3,}", chars) and re.search(r"[аеёиоуыэюя]", chars.lower()):
            if re.search(r"\b[А-ЯЁ]{4,}\b", text):
                return 3 if codec == "cp1251" or len(chars) > 4 else 2
            if re.search(r"\b[А-ЩЫЭ-ЯЁа-щыэ-яё][а-яё]{2,}\b", text):
                return 4
        return 0
    letters = [c for c in chars if c.isalpha()]
    if not letters:
        return 0
    if codec == "cp949":
        if not all("가" <= c <= "힣" and c.encode(codec) >= b"\xb0\xa1" for c in letters):
            return 0
        if any(c in "한글한국어캐릭터카드옷의상신발소녀이름파일테스트이미지여자남자배포" for c in letters):
            return 4 if len(letters) > 1 else 2
        if len(letters) > 1:
            return 3 if all(map(_hangul_syllable, letters)) else 2
        return 0
    if codec == "cp932" and re.search(r"[ぁ-んァ-ヺ]", text):
        return 4
    if not all("一" <= c <= "鿿" for c in letters):
        return 0
    lo, hi = _HAN[codec]
    common = len(_COMMON.intersection(letters))
    if not all(lo <= c.encode(codec) <= hi for c in letters):
        return 1 + int(bool(common))
    if common:
        return 4 if common > 1 else 3
    return 2 if len(letters) > 1 else 0


def _guess(raw, known, minimum=2):
    best, options = 0, {}
    for codec in _SCRIPTS:
        try:
            text = raw.decode(codec)
        except UnicodeError:
            continue
        score = 5 if text in known else _score(codec, text)
        if score > best:
            best, options = score, {}
        if score == best:
            options.setdefault(text, codec)
    return next(iter(options.values())) if best >= minimum and len(options) == 1 else None


# 未设置 UTF-8 标志的双字节文字有时也能按 UTF-8 解出相邻的拉丁、希腊或西里尔字母。
# 仅在这种混排有明确的旧编码候选时消歧，声明过的 UTF-8 及 Unicode Path 永远优先。
_MIXED = re.compile(r"[À-ɏ][Ͱ-ԯ]|[Ͱ-ԯ][À-ɏ]")


def _hint(parts):
    # 短文件名不足以做统计推断，合并目录中的名字并限制探测量。
    if not detect:
        return None
    sample = bytearray()
    for part in parts:
        sample.extend(part + b"\n")
        if len(sample) >= 8192:
            break
    if len(sample) < 32:
        return None
    try:
        result = detect(bytes(sample[:8192]))
        if not result or (result.get("confidence") or 0) < 0.9:
            return None
        encoding = (result.get("encoding") or "").lower().replace("_", "-")
    except (LookupError, ValueError, TypeError, RuntimeError):
        # 探测器只提供线索，无法判定时仍按原名展示。
        return None
    return {
        "gb2312": "gb18030", "gbk": "gb18030", "gb18030": "gb18030", "big5": "cp950",
        "shift-jis": "cp932", "euc-jp": "euc_jp", "euc-kr": "cp949", "koi8-r": "koi8_r",
        "windows-1251": "cp1251", "ibm866": "cp866", "windows-1252": "cp1252",
        "iso-8859-1": "latin-1", "iso-8859-2": "iso8859-2",
    }.get(encoding)


def decode_names(entries, *, validate_original=None):
    """先收集可信路径，再按同层、上层的证据消歧。没有把握则保留 zipfile 提供的名称。"""
    known, pending, result = set(), {}, {}
    for entry in entries:
        name = entry.orig_filename
        if len(name) > 4096 * 4:
            raise ValueError("解压错误：压缩包含非法路径")
        if not entry.flag_bits & 0x800:
            raw = name.encode("cp437")
            name = _unicode_path(entry.extra, raw)
            if name is not None and validate_original:
                # Unicode Path 可能提供与原始字节完全不同的名字，两者都必须通过路径检查。
                validate_original(entry.orig_filename)
            if name is None:
                try:
                    name = raw.decode("utf-8")
                except UnicodeError:
                    name = None
                if not name or _MIXED.search(name):
                    pending[entry] = raw.split(b"/")
                    continue
        known.update(name.split("/"))
        result[entry] = (name, False)

    tree = defaultdict(dict)
    for parts in pending.values():
        parent = b""
        for part in parts:
            if not part.isascii() and part not in tree[parent]:
                try:
                    text = part.decode("utf-8")
                    codec = _guess(part, known, 3) if _MIXED.search(text) else None
                    codec = codec or "utf-8"
                except UnicodeError:
                    codec = _guess(part, known)
                tree[parent][part] = codec
            parent += part + b"/"

    hints = {}
    for parent, siblings in tree.items():
        votes = {c for c in siblings.values() if c and c != "utf-8"}
        if len(votes) == 1:
            hints[parent] = next(iter(votes))
        elif not votes:
            hints[parent] = _hint(siblings)

    for entry, parts in pending.items():
        parent, hint, decoded = b"", None, []
        for part in parts:
            hint = hints.get(parent) or hint
            codec = "ascii" if part.isascii() else tree[parent][part]
            if not codec:
                # 短目录名可由直接子项的统一编码佐证，优先于其他目录的推断。
                codec = hints.get(parent + part + b"/") or hint
            if not codec:
                break
            try:
                decoded.append(part.decode(codec))
            except UnicodeError:
                break
            if codec not in ("ascii", "utf-8"):
                hint = codec
            parent += part + b"/"
        if len(decoded) == len(parts):
            result[entry] = ("/".join(decoded), False)
        else:
            result[entry] = (entry.orig_filename, True)
    return result
