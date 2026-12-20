from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from fractions import Fraction
import io
import math
import re
import zipfile
from xml.etree import ElementTree as ET


MAX_XML_BYTES = 64 * 1024 * 1024
XML_DECLARATION = re.compile(r"^\s*<\?xml\b[^?]*\?>", re.IGNORECASE)
ENTITY = re.compile(r"<!ENTITY\b", re.IGNORECASE)
BOM = b"\xef\xbb\xbf"

STEPS = ("C", "D", "E", "F", "G", "A", "B")
STEP_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NOTE_TYPES = (
    ("maxima", Fraction(32)), ("long", Fraction(16)), ("breve", Fraction(8)),
    ("whole", Fraction(4)), ("half", Fraction(2)), ("quarter", Fraction(1)),
    ("eighth", Fraction(1, 2)), ("16th", Fraction(1, 4)), ("32nd", Fraction(1, 8)),
    ("64th", Fraction(1, 16)), ("128th", Fraction(1, 32)), ("256th", Fraction(1, 64)),
    ("512th", Fraction(1, 128)), ("1024th", Fraction(1, 256)),
)
TYPE_ALIASES = {
    "maxima": "maxima", "long": "long", "longa": "long", "breve": "breve", "double-whole": "breve",
    "whole": "whole", "semibreve": "whole", "half": "half", "minim": "half",
    "quarter": "quarter", "crotchet": "quarter", "eighth": "eighth", "quaver": "eighth",
    "16th": "16th", "sixteenth": "16th", "32nd": "32nd", "thirty-second": "32nd",
    "64th": "64th", "sixty-fourth": "64th", "128th": "128th", "256th": "256th",
    "512th": "512th", "1024th": "1024th",
}
CLEF_SIGNS = {
    "g": "G", "treble": "G", "violin": "G", "french": "G",
    "f": "F", "bass": "F", "baritone-f": "F", "subbass": "F",
    "c": "C", "alto": "C", "tenor": "C", "soprano": "C", "mezzo-soprano": "C",
    "percussion": "percussion", "tab": "TAB", "jianpu": "jianpu", "none": "none",
}
ACCIDENTAL_ALIASES = {
    "sharp": "sharp", "natural": "natural", "flat": "flat",
    "double-sharp": "double-sharp", "sharp-sharp": "sharp-sharp",
    "flat-flat": "flat-flat", "double-flat": "flat-flat",
    "natural-sharp": "natural-sharp", "natural-flat": "natural-flat",
    "quarter-flat": "quarter-flat", "quarter-sharp": "quarter-sharp",
    "three-quarters-flat": "three-quarters-flat", "three-quarters-sharp": "three-quarters-sharp",
}
ACCIDENTALS = set(ACCIDENTAL_ALIASES.values())
BEAM_VALUES = {"begin", "continue", "end", "forward hook", "backward hook", "hook"}
LYRIC_SYLLABIC = {"single", "begin", "middle", "end"}
ALTER_ORDER = ["divisions", "key", "time", "staves", "part-symbol", "instruments", "clef", "staff-details",
               "transpose", "directive", "measure-style", "footnote", "level"]
NOTE_ORDER = ["grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument",
              "footnote", "level", "voice", "type", "dot", "accidental", "time-modification", "stem",
              "notehead", "notehead-text", "staff", "beam", "notations", "lyric", "play", "listen"]
DIRECTION_ORDER = ["direction-type", "offset", "footnote", "level", "voice", "staff", "sound"]
MEASURE_ORDER = ["print", "attributes", "note", "backup", "forward", "direction", "barline", "grouping",
                 "sound", "listening"]


class ImportError(ValueError):
    pass


def _local(name):
    if not isinstance(name, str):
        return name
    return name.rsplit("}", 1)[-1]


def _strip_namespaces(root):
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        element.tag = _local(element.tag)
        if element.attrib:
            cleaned = {}
            for key, value in element.attrib.items():
                local = _local(key)
                if local == "xmlns" or local.startswith("xmlns:"):
                    continue
                cleaned.setdefault(local, value)
            element.attrib.clear()
            element.attrib.update(cleaned)


def _first(element, tag):
    return next((child for child in element if isinstance(child.tag, str) and child.tag == tag), None)


def _text(element, tag, default=""):
    child = _find_tag(element, tag)
    if child is None or child.text is None:
        return default
    return child.text


def _find_tag(element, tag):
    if element is None:
        return None
    for child in element:
        if isinstance(child.tag, str) and (child.tag == tag or child.tag.endswith("}" + tag)):
            return child
    return None


def _findall_tag(element, tag):
    if element is None:
        return []
    return [child for child in element if isinstance(child.tag, str)
            and (child.tag == tag or child.tag.endswith("}" + tag))]


def _decode_meta(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if data.startswith(BOM):
        return data.decode("utf-8-sig", errors="replace")
    probe = data[:4096]
    if b"\x00" in probe:
        if probe[1:2] == b"\x00":
            return data.decode("utf-16-le", errors="replace")
        if probe[0:1] == b"\x00":
            return data.decode("utf-16-be", errors="replace")
    match = re.search(rb"encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]", probe, re.IGNORECASE)
    candidates = []
    if match:
        candidates.append(match.group(1).decode("ascii", errors="ignore"))
    candidates += ["utf-8-sig", "utf-16", "gb18030", "latin-1"]
    for encoding in candidates:
        try:
            return data.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _parse_xml_bytes(data: bytes):
    if len(data) > MAX_XML_BYTES:
        raise ImportError("MusicXML 文件过大，无法导入。")
    text = _decode_meta(data)
    text = text.lstrip("\ufeff\x00")
    if ENTITY.search(text):
        raise ImportError("乐谱含有自定义 XML 实体，无法安全导入。")
    text = XML_DECLARATION.sub("", text, count=1)
    text = _strip_doctype(text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except ET.ParseError:
            raise ImportError(f"无法解析 MusicXML：{error}") from error
    if not isinstance(root.tag, str):
        raise ImportError("MusicXML 文件内容为空。")
    _strip_namespaces(root)
    return root


def _strip_doctype(text: str) -> str:
    while True:
        match = re.search(r"<!DOCTYPE\b", text, re.IGNORECASE)
        if not match:
            return text
        start = match.start()
        index = match.end()
        depth = 0
        quote = None
        length = len(text)
        while index < length:
            char = text[index]
            if quote:
                if char == quote:
                    quote = None
            elif char in ("'", '"'):
                quote = char
            elif char == "[":
                depth += 1
            elif char == "]":
                depth = max(0, depth - 1)
            elif char == ">" and depth == 0:
                index += 1
                break
            index += 1
        text = text[:start] + text[index:]


def _archive_member_path(path: str) -> str | None:
    normalized = str(path or "").replace("\\", "/")
    if ":" in normalized.split("/", 1)[0]:
        return None
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _read_archive(data: bytes) -> bytes:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise ImportError("压缩的 MusicXML（.mxl）文件已损坏。") from error
    with archive:
        entries = {}
        for info in archive.infolist():
            if info.is_dir():
                continue
            safe = _archive_member_path(info.filename)
            if safe is not None:
                entries.setdefault(safe, info)
        selected = None
        container = entries.get("META-INF/container.xml")
        if container is None:
            container = next((info for name, info in entries.items()
                              if name.casefold() == "meta-inf/container.xml"), None)
        if container is not None:
            if container.flag_bits & 0x1:
                raise ImportError("无法导入加密的 .mxl 文件。")
            if container.file_size > 1024 * 1024:
                raise ImportError("压缩包中的 container.xml 过大。")
            try:
                raw = archive.read(container)
                info_root = ET.fromstring(raw.decode("utf-8", errors="replace"))
                _strip_namespaces(info_root)
                candidates = [node.get("full-path") for node in info_root.iter("rootfile")
                              if node.get("full-path")]
            except (ET.ParseError, ValueError, KeyError):
                candidates = []
            for path in candidates:
                normalized = _archive_member_path(path)
                if normalized is None:
                    raise ImportError("压缩包中的乐谱路径不安全。")
                info = entries.get(normalized)
                if info is not None:
                    selected = info
                    break
        if selected is None:
            xml_names = [name for name in entries
                         if not name.startswith("__MACOSX/") and not name.startswith("META-INF/")
                         and name.casefold().endswith((".musicxml", ".xml"))]
            xml_names.sort(key=lambda name: (not name.casefold().endswith(".musicxml"), len(name), name))
            if not xml_names:
                raise ImportError("压缩包中没有找到 MusicXML 乐谱文件。")
            selected = entries[xml_names[0]]
        if selected.flag_bits & 0x1:
            raise ImportError("无法导入加密的 .mxl 文件。")
        if selected.file_size > MAX_XML_BYTES:
            raise ImportError("MusicXML 文件过大，无法导入。")
        try:
            with archive.open(selected) as handle:
                data = handle.read(MAX_XML_BYTES + 1)
        except (zipfile.BadZipFile, RuntimeError, OSError, EOFError) as error:
            raise ImportError("无法读取 .mxl 压缩包中的乐谱。") from error
        if len(data) > MAX_XML_BYTES:
            raise ImportError("MusicXML 文件过大，无法导入。")
        return data


def _timewise_to_partwise(root: ET.Element) -> ET.Element:
    output = ET.Element("score-partwise", dict(root.attrib))
    measure_nodes = []
    for child in list(root):
        if not isinstance(child.tag, str):
            continue
        local = child.tag
        if local == "measure":
            measure_nodes.append(child)
        elif local == "part":
            continue
        else:
            output.append(deepcopy(child))
    part_order = []
    part_attrs = {}
    per_part = defaultdict(list)
    for measure in measure_nodes:
        number = measure.get("number")
        extra = []
        for part in list(measure):
            if not isinstance(part.tag, str):
                continue
            if part.tag != "part":
                extra.append(deepcopy(part))
                continue
            pid = (part.get("id") or "").strip()
            if not pid:
                pid = f"P{len(part_order) + 1}"
            if pid not in part_attrs:
                part_attrs[pid] = {"id": pid}
                part_order.append(pid)
            part_attrs[pid].update({key: value for key, value in part.attrib.items() if key != "id"})
            created = ET.Element("measure", dict(measure.attrib))
            if number:
                created.set("number", number)
            for item in extra:
                created.append(deepcopy(item))
            for item in list(part):
                if isinstance(item.tag, str):
                    created.append(deepcopy(item))
            per_part[pid].append(created)
    if not part_order:
        raise ImportError("乐谱中没有可显示的声部。")
    for pid in part_order:
        part = ET.SubElement(output, "part", part_attrs[pid])
        for measure in per_part[pid]:
            part.append(measure)
    return output


def _normalize_root(root: ET.Element) -> ET.Element:
    local = _local(root.tag)
    if local == "score":
        candidate = next((child for child in root if isinstance(child.tag, str)
                          and _local(child.tag) in ("score-partwise", "score-timewise", "partwise")), None)
        if candidate is None:
            raise ImportError("乐谱文件缺少 MusicXML 根元素。")
        root = candidate
        _strip_namespaces(root)
        local = _local(root.tag)
    if local == "partwise":
        local = "score-partwise"
        root.tag = "score-partwise"
    if local == "score-timewise":
        root = _timewise_to_partwise(root)
    elif local != "score-partwise":
        raise ImportError("仅支持 score-partwise MusicXML（可导入 .mxl 或 score-timewise 文件）。")
    root.tag = "score-partwise"
    return root


def _to_fraction(value, default=None):
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        result = Fraction(text)
    except (ValueError, ZeroDivisionError):
        try:
            number = float(text)
        except ValueError:
            return default
        if not math.isfinite(number):
            return default
        result = Fraction(str(number))
    return result


def _to_float(value):
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", text)
        if not match:
            return None
        try:
            number = float(match.group(0))
        except ValueError:
            return None
    return number if math.isfinite(number) else None


def _to_int(value, default=None, minimum=None, maximum=None):
    number = _to_float(value)
    if number is None:
        return default
    result = int(number)
    if number != result and abs(number - result) > 1e-9:
        result = int(round(number))
    if minimum is not None and result < minimum:
        result = minimum
    if maximum is not None and result > maximum:
        result = maximum
    return result


def _format_number(value):
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return str(value.numerator)
        number = float(value)
    else:
        number = float(value)
    if number == int(number):
        return str(int(number))
    return format(number, ".12g")
