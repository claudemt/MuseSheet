from copy import deepcopy
from bisect import bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
from math import lcm
import re
from xml.etree import ElementTree as ET
from xml.parsers import expat


STEPS = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))
LETTERS = "CDEFGAB"
SHARPS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLATS = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
LENGTHS = {
    "long": Fraction(16), "breve": Fraction(8), "whole": Fraction(4),
    "half": Fraction(2), "quarter": Fraction(1), "eighth": Fraction(1, 2),
    "16th": Fraction(1, 4), "32nd": Fraction(1, 8), "64th": Fraction(1, 16),
    "128th": Fraction(1, 32), "256th": Fraction(1, 64), "512th": Fraction(1, 128),
    "1024th": Fraction(1, 256),
}
WRITTEN = {
    base * (2 - Fraction(1, 2 ** dots)): (name, dots)
    for name, base in LENGTHS.items()
    for dots in range(4)
}
ACCIDENTALS = {
    -2: "flat-flat", -1: "flat", Fraction(-1, 2): "quarter-flat", 0: "natural",
    Fraction(1, 2): "quarter-sharp", 1: "sharp", 2: "double-sharp",
}
NOTE_ORDER = (
    "grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie",
    "instrument", "footnote", "level", "voice", "type", "dot", "accidental",
    "time-modification", "stem", "notehead", "notehead-text", "staff",
    "beam", "notations", "lyric", "play", "listen",
)
ATTR_ORDER = (
    "footnote", "level", "divisions", "key", "time", "staves", "part-symbol",
    "instruments", "clef", "staff-details", "transpose", "for-part",
    "directive", "measure-style",
)
DYNAMICS = {
    "p", "pp", "ppp", "pppp", "ppppp", "pppppp", "f", "ff", "fff", "ffff",
    "fffff", "ffffff", "mp", "mf", "sf", "sfp", "sfpp", "fp", "rf", "rfz",
    "sfz", "sffz", "fz", "n", "pf", "sfzp",
}
ARTICULATIONS = {
    "accent", "strong-accent", "staccato", "staccatissimo", "tenuto",
    "detached-legato", "spiccato", "breath-mark", "caesura", "falloff", "doit",
}
ORNAMENTS = {
    "trill-mark", "mordent", "inverted-mordent", "turn", "inverted-turn",
    "delayed-turn", "tremolo",
}
NOTE_MARKS = {"fermata", "arpeggiate", "non-arpeggiate"}


def _number(value, label):
    try:
        if isinstance(value, bool):
            raise ValueError
        return Fraction(str(value))
    except (ValueError, TypeError, ZeroDivisionError) as error:
        raise ValueError(f"{label}必须是有效数值") from error


def _integer(value, label, low, high):
    number = _number(value, label)
    if number.denominator != 1 or not low <= number <= high:
        raise ValueError(f"{label}必须是 {low}–{high} 的整数")
    return int(number)


def _duration(value):
    duration = _number(value, "时值")
    if not 0 < duration <= 64 or duration.denominator > 15360:
        raise ValueError("时值须为 0–64 拍内的正分数")
    return duration


def _text(value, label, limit=512):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label}须为不超过 {limit} 字的文本")
    if any(ord(char) < 32 and char not in "\r\n\t" or 0xD800 <= ord(char) <= 0xDFFF
           or ord(char) in (0xFFFE, 0xFFFF) for char in value):
        raise ValueError(f"{label}含 MusicXML 不能保存的字符")
    return value


def _loose_fraction(value, default=Fraction(0)):
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError):
        return default


def _loose_int(value, default=0, minimum=None):
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        number = int(float(text))
    except (ValueError, OverflowError):
        return default
    if minimum is not None and number < minimum:
        return minimum
    return number


def _put(parent, element, order):
    ranks = {name: index for index, name in enumerate(order)}
    rank = ranks[element.tag]
    for index, sibling in enumerate(parent):
        if ranks.get(sibling.tag, -1) > rank:
            parent.insert(index, element)
            return
    parent.append(element)


def _child(parent, tag, order=None):
    element = parent.find(tag)
    if element is None:
        element = ET.Element(tag)
        if order is None:
            parent.append(element)
        else:
            _put(parent, element, order)
    return element


def _remove(parent, tag):
    for node in parent.findall(tag):
        parent.remove(node)


def _trim_notations(note):
    for notations in note.findall("notations"):
        for group in list(notations):
            if group.tag in ("articulations", "ornaments", "technical") and not len(group):
                notations.remove(group)
        if not len(notations) and not (notations.text or "").strip():
            note.remove(notations)


def _pitch(note):
    pitch = note.find("pitch")
    if pitch is None:
        return None
    step = (pitch.findtext("step") or "").strip().upper()
    if step not in STEPS:
        return None
    alter = _loose_fraction(pitch.findtext("alter"), Fraction(0))
    octave = _loose_int(pitch.findtext("octave"), 4)
    return step, alter, octave


def _midi(pitch):
    step, alter, octave = pitch
    return (octave + 1) * 12 + STEPS[step] + alter


def _json_number(number):
    return int(number) if number.denominator == 1 else float(number)


def _fifths(key, keys):
    if key.get("number") is None:
        keys.clear()
    keys[_loose_int(key.get("number"), 0, 0)] = max(-7, min(7, _loose_int(key.findtext("fifths"), 0)))


def _natural_key(step, fifths):
    if fifths > 0:
        return int(step in "FCGDAEB"[:fifths])
    return -int(step in "BEADGCF"[:-fifths])


def _parse(data, selected=None):
    builder = ET.TreeBuilder(insert_comments=True, insert_pis=True)
    parser = expat.ParserCreate()
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    spans = {}
    encoding = "UTF-8"
    depth = 0
    part_index = -1
    in_part = False
    skip_part = False

    def xml_decl(_version, declared_encoding, _standalone):
        nonlocal encoding
        if declared_encoding:
            encoding = declared_encoding

    def start(name, attributes):
        nonlocal depth, part_index, in_part, skip_part
        depth += 1
        if depth == 2 and name == "part":
            part_index += 1
            in_part = True
            skip_part = selected is not None and part_index not in selected
            if skip_part:
                parser.CharacterDataHandler = None
        if skip_part and depth > 2:
            return
        element = builder.start(name, attributes)
        if (depth == 2 and name in ("work", "movement-number", "movement-title", "identification",
                                    "defaults", "credit", "part-list")
                or in_part and depth == 3 and name == "measure"):
            spans[element] = (parser.CurrentByteIndex, None)

    def end(name):
        nonlocal depth, in_part, skip_part
        depth -= 1
        if skip_part and depth >= 2:
            return
        element = builder.end(name)
        if element in spans:
            offset = parser.CurrentByteIndex
            if data.startswith(b"</" + name.encode("ascii"), offset):
                offset = data.index(b">", offset) + 1
            elif not data[max(0, offset - 2):offset] == b"/>":
                offset = None
            spans[element] = (spans[element][0], offset)
        if depth == 1 and in_part:
            in_part = skip_part = False
            parser.CharacterDataHandler = builder.data

    def comment(body):
        if not skip_part:
            builder.comment(body)

    def instruction(target, body):
        if not skip_part:
            builder.pi(target, body)

    def reject_entities(*_args):
        raise ValueError("乐谱含有自定义 XML 实体")

    parser.XmlDeclHandler = xml_decl
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = builder.data
    parser.CommentHandler = comment
    parser.ProcessingInstructionHandler = instruction
    parser.EntityDeclHandler = reject_entities
    try:
        parser.Parse(data, True)
        root = builder.close()
    except (expat.ExpatError, ET.ParseError, LookupError) as error:
        raise ValueError(f"无法解析 MusicXML：{error}") from error
    if root.tag != "score-partwise" or not root.findall("part") or selected is None and not spans:
        raise ValueError("乐谱须为带有声部和小节的 score-partwise MusicXML")
    return root, spans, encoding


def _read_view(xml):
    raw = xml.replace(b"\x00", b"") if b"\x00" in xml[:32] else xml
    if b"<!ENTITY" in raw:
        raise ValueError("乐谱含有自定义 XML 实体")
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, LookupError, ValueError) as error:
        raise ValueError(f"无法解析 MusicXML：{error}") from error
    if root.tag != "score-partwise" or root.find("part/measure") is None:
        raise ValueError("乐谱须为带有声部和小节的 score-partwise MusicXML")
    return root


@dataclass
class Note:
    element: ET.Element
    measure: "Measure"
    number: int
    onset: Fraction
    duration: Fraction
    divisions: Fraction
    staff: int
    voice: str
    clef_octave: int
    fifths: int
    leader: "Note | None" = None
    members: list = field(default_factory=list)

    @property
    def id(self):
        return f"{self.measure.part}:{self.measure.index}:{self.number}"

    @property
    def position(self):
        return self.measure.start + self.onset

    @property
    def track(self):
        return self.staff, self.voice

    @property
    def grace(self):
        return self.element.find("grace") is not None

    @property
    def group(self):
        return self.leader or self

    @property
    def after(self):
        return self.position + self.duration


@dataclass
class Measure:
    element: ET.Element
    part: int
    index: int
    start: Fraction
    input_divisions: Fraction
    notes: list = field(default_factory=list)
    length: Fraction = Fraction(0)
    output_divisions: Fraction = Fraction(1)
    clefs_before: dict = field(default_factory=dict)
    clef_changes: dict = field(default_factory=dict)


class Document:
    def __init__(self, xml, editable=True, selected=None):
        self.xml = xml
        self.selected = selected
        if editable:
            self.root, self.spans, self.encoding = _parse(xml, selected)
        else:
            self.root = _read_view(xml)
            self.spans = {}
            self.encoding = "utf-8"
        self.changed = {}
        self.splices = []
        self.reindex()

    def reindex(self):
        from ..score2audio.musicxml_timing import clef_at, clef_octave, clef_schedule, inherit_clefs, timed_elements

        self.parts = []
        self.notes = {}
        for part_num, part in enumerate(self.root.findall("part")):
            divisions = Fraction(1)
            clefs = {}
            keys = {}
            bar_start = Fraction(0)
            measures = []
            for bar_num, element in enumerate(part.findall("measure")):
                bar = Measure(element, part_num, bar_num, bar_start, divisions)
                cursor = Fraction(0)
                leader = None
                last_grace = None
                bar.clefs_before = dict(clefs)
                bar.clef_changes = clef_schedule(timed_elements(element, divisions))
                for child in element:
                    tag = child.tag
                    if tag == "attributes":
                        value = _loose_fraction(child.findtext("divisions"), None)
                        if value is not None and value > 0:
                            divisions = value
                        for key in child.findall("key"):
                            _fifths(key, keys)
                    elif tag == "backup":
                        cursor -= max(Fraction(0), _loose_fraction(child.findtext("duration"))) / divisions
                        leader = last_grace = None
                    elif tag == "forward":
                        cursor += max(Fraction(0), _loose_fraction(child.findtext("duration"))) / divisions
                        leader = last_grace = None
                    elif tag == "note":
                        grace = child.find("grace") is not None
                        chord = child.find("chord") is not None
                        base = (last_grace if grace else leader) if chord else None
                        staff = _loose_int(child.findtext("staff"), 1, 1)
                        onset = base.onset if base else cursor
                        clef = clef_at(clefs, bar.clef_changes, staff, onset)
                        voice = (child.findtext("voice") or "").strip() or "1"
                        note = Note(
                            child, bar, len(bar.notes), onset,
                            Fraction(0) if grace else max(Fraction(0), _loose_fraction(child.findtext("duration"))) / divisions,
                            divisions, staff, voice,
                            clef_octave(clef), keys.get(staff, keys.get(0, 0)), base,
                        )
                        bar.notes.append(note)
                        self.notes[note.id] = note
                        if base:
                            base.members.append(note)
                        elif grace:
                            last_grace = note
                        else:
                            leader = note
                            last_grace = None
                            cursor += note.duration
                    bar.length = max(bar.length, cursor)
                measures.append(bar)
                bar.output_divisions = divisions
                bar_start += bar.length
                inherit_clefs(clefs, bar.clef_changes)
            self.parts.append((part, measures))

    def note(self, id_):
        if not isinstance(id_, str) or id_ not in self.notes:
            raise ValueError("当前草稿中找不到选中的音符")
        return self.notes[id_]

    def same_part_notes(self, note):
        measures = self.parts[note.measure.part][1]
        return (candidate for measure in measures for candidate in measure.notes)

    def edit(self, measure):
        element = measure.element
        if element not in self.spans or self.spans[element][1] is None:
            raise ValueError("这个小节的 XML 编码暂不支持原位写入")
        if element not in self.changed:
            self.changed[element] = ET.tostring(element, encoding="unicode")

    def output(self):
        changes = list(self.splices)
        for element, old in self.changed.items():
            content = ET.tostring(element, encoding="unicode")
            if content == old:
                continue
            tail = element.tail
            try:
                element.tail = None
                encoded = ET.tostring(element, encoding=self.encoding, xml_declaration=False)
            finally:
                element.tail = tail
            start, end = self.spans[element]
            changes.append((start, end, encoded))
        chunks = []
        cursor = 0
        for start, end, replacement in sorted(changes):
            chunks.extend((self.xml[cursor:start], replacement))
            cursor = end
        return b"".join([*chunks, self.xml[cursor:]])


def _lyric_details(node):
    segments = [text.text or "" for text in node.findall("text")]
    extend = node.find("extend")
    return {
        "verse": node.get("number", "1"), "text": " ".join(segments), "segments": segments,
        "syllabic": node.findtext("syllabic", "single"), "extend": extend is not None,
        "extendType": extend.get("type", "") if extend is not None else "",
    }


def _note_details(note):
    from ..score2audio.musicxml_timing import clef_at

    node = note.element
    clef = clef_at(note.measure.clefs_before, note.measure.clef_changes, note.staff, note.onset)
    pitch = _pitch(node)
    lyrics = [_lyric_details(lyric) for lyric in node.findall("lyric")]
    accidental = node.find("accidental")
    marks = [sub.tag for tag in node.findall("notations") for sub in tag
             if isinstance(sub.tag, str) and sub.tag not in ("articulations", "ornaments", "technical")]
    for notation_group in ("articulations", "ornaments", "technical"):
        marks.extend(sub.tag for tag in node.findall(f"notations/{notation_group}")
                     for sub in tag if isinstance(sub.tag, str))
    tremolo = node.find("notations/ornaments/tremolo")
    strokes = 0
    if tremolo is not None and tremolo.get("type", "single") == "single":
        try:
            strokes = int((tremolo.text or "").strip())
        except ValueError:
            strokes = 0
    return {
        "id": note.id, "staff": note.staff, "voice": note.voice, "onset": str(note.onset),
        "duration": str(note.duration), "step": pitch[0] if pitch else None,
        "alter": _json_number(pitch[1]) if pitch else 0, "octave": pitch[2] if pitch else None,
        "midi": _json_number(_midi(pitch) + 12 * note.clef_octave) if pitch else None,
        "clefOctave": note.clef_octave, "clef": _clef_info(clef) if clef is not None else None, "fifths": note.fifths,
        "type": node.findtext("type", ""), "dots": len(node.findall("dot")),
        "accidental": node.findtext("accidental", ""),
        "accidentalCautionary": accidental is not None and accidental.get("cautionary") == "yes",
        "accidentalParentheses": accidental is not None and accidental.get("parentheses") == "yes",
        "stem": node.findtext("stem", ""),
        "rest": node.find("rest") is not None, "chord": node.find("chord") is not None,
        "grace": note.grace, "unpitched": node.find("unpitched") is not None,
        "cue": node.find("cue") is not None, "visible": node.get("print-object") != "no",
        "lyric": lyrics[0]["text"] if lyrics else "", "lyrics": lyrics, "marks": marks,
        "tremoloStrokes": strokes,
    }


def _clef_info(clef):
    return {"sign": clef.findtext("sign"), "line": clef.findtext("line", "2"),
            "octave": clef.findtext("clef-octave-change", "0")}


def _indexed_measures(bars):
    meter = None
    for bar in bars:
        for attributes in bar.element.findall("attributes"):
            time = attributes.find("time")
            if time is not None:
                meter = {"beats": time.findtext("beats"), "beatType": time.findtext("beat-type")}
        clefs = {staff: _clef_info(clef) for staff, clef in bar.clefs_before.items()}
        events = []
        for staff, changes in bar.clef_changes.items():
            for at, clef in changes:
                event = _clef_info(clef)
                events.append({"staff": staff, "at": str(at), **event})
                if not at:
                    clefs[staff] = event
        marks = []
        if bar.element.find("direction") is not None:
            for direction, at in _direction_events(bar):
                if direction.get("print-object") == "no":
                    continue
                for item in direction.findall("direction-type/*"):
                    if item.get("print-object") == "no":
                        continue
                    if item.tag in ("rehearsal", "words"):
                        label = " ".join((item.text or "").split())
                    elif item.tag == "dynamics":
                        label = " ".join(child.text or "" if child.tag == "other-dynamics" else child.tag for child in item)
                    else:
                        continue
                    if label:
                        voice = direction.findtext("voice")
                        marks.append({"label": label, "type": item.tag, "at": str(at), "staff": direction.findtext("staff", "1"),
                                      **({"voice": voice} if voice else {})})
        yield {"index": bar.index, "number": bar.element.get("number", str(bar.index + 1)),
               "duration": str(bar.length), "start": str(bar.start), "meter": meter, "clefs": clefs,
               "clefEvents": events, **({"directions": marks} if marks else {}),
               "notes": [_note_details(note) for note in bar.notes]}


def _indexed_tempos(document):
    from ..score2audio.score import _metronome_bpm

    result = {}
    for _, bars in document.parts:
        for bar in bars:
            for direction, at in _direction_events(bar):
                sound = direction.find("sound")
                marked = sound.get("tempo") if sound is not None else None
                metro = direction.find("direction-type/metronome")
                try:
                    value = float(marked) if marked else (_metronome_bpm(metro) if metro is not None else None)
                except (TypeError, ValueError):
                    continue
                if value and value > 0:
                    event = result.setdefault((bar.index, at), {"bpm": value})
                    if metro is None or metro.get("print-object") == "no" or "perMinute" in event:
                        continue
                    printed = (metro.findtext("per-minute") or "").strip()
                    if not printed:
                        continue
                    event["perMinute"] = printed
                    unit_name = (metro.findtext("beat-unit") or "quarter").strip().lower()
                    dots = len(metro.findall("beat-unit-dot"))
                    event["beatUnit"] = unit_name
                    event["unit"] = unit_name
                    event["dots"] = dots
                    event["dotted"] = dots > 0
                    words = []
                    for group in direction.findall("direction-type"):
                        for item in group:
                            if item is metro:
                                break
                            if item.tag == "words" and item.get("halign") != "right" and item.get("print-object") != "no":
                                label = " ".join((item.text or "").split())
                                if label:
                                    words.append(label)
                        if metro in group:
                            break
                    if words:
                        event["beforeMetronome"] = words
    return [{"measure": bar, "at": str(at), **event} for (bar, at), event in sorted(result.items())]


def _staff_count(part, bars):
    declared = (_loose_int(node.text, 1, 1) for node in part.findall("measure/attributes/staves") if node.text)
    written = (note.staff for bar in bars for note in bar.notes)
    return max(1, max(declared, default=1), max(written, default=1))


def _index(document, prior_index=None):
    from .header import header
    from ..score2audio.instruments import assigned_patch, part_patch, staff_patches

    descriptions = {node.get("id"): node for node in document.root.findall("part-list/score-part")}
    names = {pid: node.findtext("part-name", "") for pid, node in descriptions.items()}
    patches = {part.get("id"): part_patch(descriptions[part.get("id")],
                                           lyrics=any(note.element.find("lyric/text") is not None
                                                      for bar in bars for note in bar.notes))
               for part, bars in document.parts if part.get("id") in descriptions}
    overrides = {pid: staff_patches(descriptor) for pid, descriptor in descriptions.items()}
    staves = {part.get("id"): _staff_count(part, bars) for part, bars in document.parts}
    tempos = prior_index.get("tempos", []) if prior_index is not None and document.selected is not None else _indexed_tempos(document)
    metadata = prior_index.get("header", {}) if prior_index is not None and document.selected is not None else header(document.root)
    return {"header": metadata, "tempos": tempos, "parts": [
        prior_index["parts"][part_num]
        if prior_index is not None and document.selected is not None and part_num not in document.selected
        else {"id": part.get("id", str(part_num)), "name": names.get(part.get("id"), part.get("id", "")),
         "program": patches.get(part.get("id")),
         "programOverride": assigned_patch(descriptions[part.get("id")]) if part.get("id") in descriptions else None,
         "staves": staves[part.get("id")],
         "staffPrograms": {staff: overrides.get(part.get("id"), {}).get(staff, patches.get(part.get("id")))
                           for staff in range(1, staves[part.get("id")] + 1)},
         "staffProgramOverrides": overrides.get(part.get("id"), {}),
         "measures": list(_indexed_measures(bars))}
        for part_num, (part, bars) in enumerate(document.parts)
    ]}


def inspect(xml: bytes) -> dict:
    try:
        return _index(Document(xml, editable=False))
    except ValueError as original:
        from .importing import normalize_musicxml

        try:
            normalized = normalize_musicxml(xml).xml
        except ValueError:
            raise original
        return _index(Document(normalized, editable=False))


def _parse_pitch(command, original=None):
    if "delta" in command:
        if original is None:
            raise ValueError("请为新音符指定音名与八度")
        delta = _integer(command["delta"], "半音数", -127, 127)
        if delta % 12 == 0:
            step, alter, octave = original
            return step, alter, _integer(octave + delta // 12, "八度", 0, 9)
        number = _midi(original) + delta
        if number.denominator != 1:
            raise ValueError("微分音的移调须指定记谱音名与八度")
        octave, interval = divmod(int(number), 12)
        spelling = (SHARPS if delta > 0 else FLATS)[interval]
        alter = {"#": 1, "b": -1}.get(spelling[1:], 0)
        return spelling[0], Fraction(alter), _integer(octave - 1, "八度", 0, 9)
    step = command.get("step", original[0] if original else None)
    if step not in STEPS:
        raise ValueError("音名须为 A–G")
    alter = _number(command.get("alter", original[1] if original else 0), "升降")
    if alter not in ACCIDENTALS:
        raise ValueError("暂支持重降至重升之间的常用升降记号")
    octave = _integer(command.get("octave", original[2] if original else None), "八度", 0, 9)
    return step, alter, octave


def _previous_alter(note, step, octave):
    alteration = _natural_key(step, note.fifths)
    for candidate in sorted(note.measure.notes, key=lambda item: (item.onset, item.number)):
        if (candidate.onset, candidate.number) >= (note.onset, note.number):
            break
        if candidate.staff == note.staff:
            pitch = _pitch(candidate.element)
            if pitch and (pitch[0], pitch[2]) == (step, octave):
                alteration = pitch[1]
    return alteration


def _write_pitch(note, spelling, accidental=False):
    step, alter, octave = spelling
    node = note.element
    _remove(node, "rest")
    _remove(node, "unpitched")
    pitch = _child(node, "pitch", NOTE_ORDER)
    _child(pitch, "step", ("step", "alter", "octave")).text = step
    if alter:
        _child(pitch, "alter", ("step", "alter", "octave")).text = str(_json_number(alter))
    else:
        _remove(pitch, "alter")
    _child(pitch, "octave", ("step", "alter", "octave")).text = str(octave)
    present = node.find("accidental")
    if accidental or present is not None or alter != _previous_alter(note, step, octave):
        _child(node, "accidental", NOTE_ORDER).text = ACCIDENTALS[alter]


def _tie_types(note):
    return {
        node.get("type") for node in [*note.element.findall("tie"), *note.element.findall("notations/tied")]
        if node.get("type") in ("start", "stop", "continue")
    }


def _tie_neighbors(document, note):
    kinds = _tie_types(note)
    neighbors = []
    pitch = _pitch(note.element)
    for forward, own, other in ((False, "stop", "start"), (True, "start", "stop")):
        if own not in kinds and "continue" not in kinds:
            continue
        matches = [
            candidate for candidate in document.same_part_notes(note)
            if candidate.id != note.id and candidate.voice == note.voice and not candidate.grace
            and _pitch(candidate.element) == pitch
            and {other, "continue"} & _tie_types(candidate)
            and (candidate.position == note.after if forward else candidate.after == note.position)
        ]
        same_staff = [candidate for candidate in matches if candidate.staff == note.staff]
        matches = same_staff or matches
        if len(matches) != 1:
            raise ValueError("同音延音线端点缺失或重合，需先明确连线端点")
        neighbors.append((matches[0], other))
    return neighbors


def _remove_tie(node, kind):
    for parent, tag in [(node, "tie"), *((child, "tied") for child in node.findall("notations"))]:
        for child in parent.findall(tag):
            if child.get("type") == kind:
                parent.remove(child)
            elif child.get("type") == "continue":
                child.set("type", "stop" if kind == "start" else "start")
    _trim_notations(node)


def _unlink_ties(document, note):
    for neighbor, kind in _tie_neighbors(document, note):
        document.edit(neighbor.measure)
        _remove_tie(neighbor.element, kind)
    _remove_tie(note.element, "start")
    _remove_tie(note.element, "stop")


def _pitch_command(document, note, command):
    previous = _pitch(note.element)
    if previous is None:
        raise ValueError("请用输入模式把休止替换为音符")
    spelling = _parse_pitch(command, previous)
    if spelling == previous and command.get("type") != "accidental":
        return
    if not 0 <= _midi(spelling) + 12 * note.clef_octave <= 127:
        raise ValueError("实际发声音高超出 MIDI 范围")
    document.edit(note.measure)
    if command.get("tie") == "detach":
        _unlink_ties(document, note)
    chain = [note]
    visited = {note.id}
    for current in chain:
        for neighbor, _ in _tie_neighbors(document, current):
            if neighbor.id not in visited:
                chain.append(neighbor)
                visited.add(neighbor.id)
    for current in chain:
        if not 0 <= _midi(spelling) + 12 * current.clef_octave <= 127:
            raise ValueError("延音链的实际发声音高超出 MIDI 范围")
        document.edit(current.measure)
        _write_pitch(current, spelling, command.get("type") == "accidental")
    return visited


def _clear_accidental(document, note, command):
    pitch = _pitch(note.element)
    if pitch is None:
        return
    step, _, octave = pitch
    _pitch_command(document, note, {"step": step, "octave": octave,
                                    "alter": _previous_alter(note, step, octave)})
    document.edit(note.measure)
    _remove(note.element, "accidental")


RESPELLINGS = {
    0: [("C", 0), ("B", 1)], 1: [("C", 1), ("D", -1)], 2: [("D", 0), ("C", 2)],
    3: [("D", 1), ("E", -1)], 4: [("E", 0), ("F", -1)], 5: [("F", 0), ("E", 1)],
    6: [("F", 1), ("G", -1)], 7: [("G", 0), ("F", 2)], 8: [("G", 1), ("A", -1)],
    9: [("A", 0), ("G", 2)], 10: [("A", 1), ("B", -1)], 11: [("B", 0), ("C", -1)],
}


def _respell(document, note, command):
    pitch = _pitch(note.element)
    if pitch is None:
        raise ValueError("请选择带音高的音符")
    step, alter, octave = pitch
    midi = _midi(pitch)
    if midi.denominator != 1:
        raise ValueError("微分音不能使用等音转换")
    options = RESPELLINGS[int(midi) % 12]
    current = (step, int(alter))
    first, second = (options[1], options[0]) if note.fifths < 0 else (options[0], options[1])
    choice = second if current == first else first
    if choice == current:
        return
    new_step, new_alter = choice
    new_octave = (int(midi) - STEPS[new_step] - new_alter) // 12 - 1
    if not 0 <= new_octave <= 9:
        raise ValueError("等音转换后的八度超出范围")
    _pitch_command(document, note, {"type": "accidental", "step": new_step,
                                    "alter": new_alter, "octave": new_octave})


def _transpose_key_target(old_fifths, delta, target=None):
    if target is not None:
        if (7 * (target - old_fifths) - delta) % 12:
            raise ValueError("目标调与半音数不匹配")
        return target
    candidates = [f for f in range(-7, 8) if (7 * (f - old_fifths) - delta) % 12 == 0]
    if not candidates:
        raise ValueError("无法确定移调后的调号")
    def rank(fifths):
        if abs(fifths) != 6:
            return abs(fifths), 0
        positive = old_fifths > 0 or old_fifths == 0 and delta > 0
        return abs(fifths), 0 if (fifths > 0) == positive else 1
    return min(candidates, key=rank)


def _transpose_mapping(old_fifths, delta, target=None):
    new_fifths = _transpose_key_target(old_fifths, delta, target)
    return (4 * (new_fifths - old_fifths)) % 7, new_fifths


def _transpose_pitch(pitch, delta, shift):
    step, alter, octave = pitch
    midi = _midi(pitch) + delta
    new_step = LETTERS[(LETTERS.index(step) + shift) % 7]
    new_octave = round((midi - STEPS[new_step]) / 12) - 1
    new_alter = midi - ((new_octave + 1) * 12 + STEPS[new_step])
    return new_step, new_alter, new_octave, midi


def _write_transposed_pitch(note, spelling):
    step, alter, octave = spelling
    pitch = _child(note.element, "pitch", NOTE_ORDER)
    _child(pitch, "step", ("step", "alter", "octave")).text = step
    if alter:
        _child(pitch, "alter", ("step", "alter", "octave")).text = str(_json_number(alter))
    else:
        _remove(pitch, "alter")
    _child(pitch, "octave", ("step", "alter", "octave")).text = str(octave)


def _write_transposed_key(key, old_fifths, new_fifths):
    fifths = key.find("fifths")
    changed = False
    if fifths is None:
        fifths = ET.Element("fifths")
        mode = key.find("mode")
        if mode is not None:
            key.insert(list(key).index(mode), fifths)
        else:
            key.append(fifths)
        changed = True
    if fifths.text != str(new_fifths):
        fifths.text = str(new_fifths)
        changed = True
    cancel = key.find("cancel")
    if cancel is not None:
        value = str(abs(new_fifths) if old_fifths and _loose_int(cancel.text, 0) else 0)
        if cancel.text != value:
            cancel.text = value
            changed = True
    return changed


def _insert_part_key(document, bar, new_fifths):
    document.edit(bar)
    attributes = next(iter(bar.element.findall("attributes")), None)
    if attributes is None:
        attributes = ET.Element("attributes")
        bar.element.insert(0, attributes)
    key = ET.Element("key")
    ET.SubElement(key, "fifths").text = str(new_fifths)
    _put(attributes, key, ATTR_ORDER)


def _transpose_score(document, command):
    delta = _integer(command.get("delta"), "半音数", -127, 127)
    if delta == 0:
        raise ValueError("整曲移调的半音数不能为 0")
    target = command.get("fifths")
    if target is not None:
        target = _integer(target, "目标调号升降数", -7, 7)
    key_entries = []
    parts_with_keys = []
    for part, bars in document.parts:
        found = False
        for bar in bars:
            for attributes in bar.element.findall("attributes"):
                for key in attributes.findall("key"):
                    found = True
                    fifths = key.find("fifths")
                    old = max(-7, min(7, _loose_int(fifths.text if fifths is not None else 0, 0)))
                    key_entries.append((bar, key, old))
        parts_with_keys.append((part, bars, found))
    old_keys = {old for _, _, old in key_entries}
    if target is not None and len(old_keys) > 1:
        raise ValueError("曲目包含多个调号，请使用半音数移调")
    base = next(iter(old_keys), 0)
    cache = {}
    def mapping(old):
        if old not in cache:
            hint = target if target is not None and (not old_keys or old == base) else None
            cache[old] = _transpose_mapping(old, delta, hint)
        return cache[old]
    if target is not None:
        mapping(base)
    updates = []
    for note in document.notes.values():
        pitch = _pitch(note.element)
        if pitch is None:
            continue
        shift, new_fifths = mapping(note.fifths)
        step, alter, octave, midi = _transpose_pitch(pitch, delta, shift)
        if not 0 <= octave <= 9:
            raise ValueError(f"{note.id} 移调后的八度超出 0–9 范围")
        if not 0 <= midi + 12 * note.clef_octave <= 127:
            raise ValueError(f"{note.id} 移调后实际发声音高超出 MIDI 范围（0–127）")
        if alter not in ACCIDENTALS:
            raise ValueError(f"{note.id} 移调后的临时记号超出常用范围")
        updates.append((note, (step, alter, octave), new_fifths))
    for bar, key, old in key_entries:
        _, new_fifths = mapping(old)
        document.edit(bar)
        _write_transposed_key(key, old, new_fifths)
    for part, bars, found in parts_with_keys:
        if not found and bars:
            _, new_fifths = mapping(0)
            if new_fifths:
                _insert_part_key(document, bars[0], new_fifths)
    for note, spelling, _ in updates:
        document.edit(note.measure)
        _write_transposed_pitch(note, spelling)
    by_measure = {}
    for item in updates:
        note = item[0]
        by_measure.setdefault((note.measure.part, note.measure.index), []).append(item)
    for part, bars in document.parts:
        for bar in bars:
            entries = by_measure.get((bar.part, bar.index))
            if not entries:
                continue
            state = {}
            context = None
            for note, spelling, new_fifths in entries:
                current = (note.fifths, new_fifths)
                if current != context:
                    state.clear()
                    context = current
                step, alter, octave = spelling
                key = note.staff, step, octave
                previous = state.get(key, _natural_key(step, new_fifths))
                needed = alter != previous
                existing = note.element.find("accidental")
                if needed:
                    accidental = existing if existing is not None else _child(note.element, "accidental", NOTE_ORDER)
                    accidental.text = ACCIDENTALS[alter]
                elif existing is not None:
                    note.element.remove(existing)
                state[key] = alter
    document.reindex()


def _stem(document, note, command):
    value = command.get("value")
    if value not in (None, "up", "down"):
        raise ValueError("符干方向无效")
    group = note.group
    current = (group.element.findtext("stem") or "").strip()
    if value is None:
        value = "down" if current == "up" else "up"
    document.edit(group.measure)
    for member in [group, *group.members]:
        _child(member.element, "stem", NOTE_ORDER).text = value


def _accidental_style(document, note, command):
    style = command.get("style")
    value = command.get("value")
    if style not in ("cautionary", "parentheses"):
        raise ValueError("临时记号样式无效")
    if value not in (None, "yes", "no"):
        raise ValueError("临时记号样式取值无效")
    pitch = _pitch(note.element)
    if pitch is None or note.element.find("rest") is not None:
        raise ValueError("请选择带临时记号或音高的音符")
    document.edit(note.measure)
    accidental = note.element.find("accidental")
    if accidental is None:
        accidental = _child(note.element, "accidental", NOTE_ORDER)
        accidental.text = ACCIDENTALS.get(pitch[1], "natural")
    current = accidental.get(style) == "yes"
    target = (not current) if value is None else value == "yes"
    if target:
        accidental.set(style, "yes")
    else:
        accidental.attrib.pop(style, None)


def _lyric_command(document, note, command):
    if _pitch(note.element) is None and note.element.find("unpitched") is None:
        raise ValueError("请为有音符的歌唱位置添加歌词")
    text = _text(command.get("text", ""), "歌词")
    verse = _text(str(command.get("verse", "1")), "歌词行", 32)
    if not verse.strip():
        raise ValueError("歌词行不能为空")
    syllabic = command.get("syllabic")
    if syllabic is not None and syllabic not in ("single", "begin", "middle", "end"):
        raise ValueError("未知的歌词音节类型")
    document.edit(note.measure)
    lyric = next((ly for ly in note.element.findall("lyric") if ly.get("number", "1") == verse), None)
    extend = command.get("extend")
    subwords = command.get("elision")
    if subwords is not None and (not isinstance(subwords, list) or len(subwords) > 32):
        raise ValueError("同音分字须为不超过 32 项的列表")
    if not text and not extend and not subwords:
        if lyric is not None:
            note.element.remove(lyric)
        return
    if lyric is None:
        lyric = ET.Element("lyric", {"number": verse})
        _put(note.element, lyric, NOTE_ORDER)
    if syllabic is not None:
        _child(lyric, "syllabic", ("syllabic", "text", "elision", "extend", "end-line", "end-paragraph")).text = syllabic
    segments = [_text(segment, "歌词") for segment in subwords] if subwords else ([text] if text else [])
    previous = lyric.findall("text")
    if len(previous) == len(segments):
        for node, segment in zip(previous, segments):
            node.text = segment
    else:
        for tag in ("text", "elision"):
            _remove(lyric, tag)
        suffix = next((i for i, node in enumerate(lyric)
                       if node.tag in ("extend", "end-line", "end-paragraph")), len(lyric))
        for index, segment in enumerate(segments):
            if index:
                separator = ET.Element("elision")
                separator.text = "\u00a0"
                lyric.insert(suffix, separator)
                suffix += 1
            node = ET.Element("text")
            node.text = segment
            lyric.insert(suffix, node)
            suffix += 1
    if extend is not None:
        _remove(lyric, "extend")
        if extend:
            attributes = {"type": extend} if extend in ("start", "continue", "stop") else {}
            _put(lyric, ET.Element("extend", attributes), ("syllabic", "text", "elision", "extend", "end-line", "end-paragraph"))


def _attributes(measure):
    for index, node in enumerate(measure):
        if node.tag == "attributes":
            return node
        if node.tag in ("note", "backup", "forward", "direction", "harmony", "figured-bass"):
            break
    else:
        index = len(measure)
    attributes = ET.Element("attributes")
    measure.insert(index, attributes)
    return attributes


def _has_divisions_at_start(measure):
    for node in measure:
        if node.tag in ("note", "backup", "forward", "direction", "harmony", "figured-bass"):
            break
        if node.tag == "attributes" and node.find("divisions") is not None:
            return True
    return False


def _grid(document, note, lengths):
    bar = note.measure
    scale = lcm(*((length * note.divisions).denominator for length in lengths))
    if scale == 1:
        return note.divisions
    if note.divisions * scale > 15360:
        raise ValueError("该小节需要过细的时值单位，无法安全写入")
    document.edit(bar)
    if not _has_divisions_at_start(bar.element):
        divisions = _child(_attributes(bar.element), "divisions", ATTR_ORDER)
        divisions.text = str(bar.input_divisions)
    for element in bar.element.iter():
        if element.tag in ("offset", "duration", "divisions") and element.text:
            element.text = str(_number(element.text, "小节时值") * scale)
    following = document.parts[bar.part][1][bar.index + 1:]
    if following and not _has_divisions_at_start(following[0].element):
        document.edit(following[0])
        node = _child(_attributes(following[0].element), "divisions", ATTR_ORDER)
        node.text = str(bar.output_divisions)
    return note.divisions * scale


def _written(length, modification=None):
    written = length
    if modification is not None:
        actual = _number(modification.findtext("actual-notes", "1"), "连音实际数")
        normal = _number(modification.findtext("normal-notes", "1"), "连音正常数")
        if actual <= 0 or normal <= 0:
            raise ValueError("连音比例必须为正数")
        written *= actual / normal
    if written not in WRITTEN:
        raise ValueError(f"{length} 拍无法写成一个音符，请使用附点、连音或分成多个音符")
    return WRITTEN[written]


def _set_length(node, length, divisions, modification=None):
    kind, dots = _written(length, modification)
    if (length * divisions).denominator != 1:
        raise ValueError("时值未落在小节的记谱单位上")
    rest = node.find("rest")
    if rest is not None:
        rest.attrib.pop("measure", None)
    _child(node, "duration", NOTE_ORDER).text = str(length * divisions)
    _child(node, "type", NOTE_ORDER).text = kind
    _remove(node, "dot")
    for _ in range(dots):
        _put(node, ET.Element("dot"), NOTE_ORDER)


def _partition(length):
    pieces = []
    for candidate in sorted(WRITTEN, reverse=True):
        while candidate <= length:
            pieces.append(candidate)
            length -= candidate
    if length:
        raise ValueError("空出来的时值需要连音组休止，无法直接填补")
    return pieces


def _rest(note, length, divisions, modification=None):
    rest = ET.Element("note")
    ET.SubElement(rest, "rest")
    ET.SubElement(rest, "voice").text = note.voice
    ET.SubElement(rest, "staff").text = str(note.staff)
    _set_length(rest, length, divisions, modification)
    if modification is not None:
        _put(rest, deepcopy(modification), NOTE_ORDER)
    return rest


def _next_silence(document, last, remaining, overwrite=False):
    if remaining <= 0:
        return []
    bar = last.measure
    ordered = list(bar.element)
    nodes = {item.element: item for item in bar.notes}
    after = last.group.onset + last.group.duration
    plan = []
    for element in ordered[ordered.index(last.element) + 1:]:
        if not isinstance(element.tag, str):
            continue
        if element.tag == "forward":
            if (element.findtext("staff", str(last.staff)), element.findtext("voice", last.voice)) != (str(last.staff), last.voice):
                break
            duration = max(Fraction(0), _loose_fraction(element.findtext("duration"))) / last.divisions
        else:
            candidate = nodes.get(element)
            if (
                candidate is None or candidate.track != last.track or candidate.onset != after
                or candidate.divisions != last.divisions or candidate.grace or candidate.leader
                or any(element.find(tag) is not None for tag in ("notations", "lyric", "time-modification"))
            ):
                break
            if element.find("rest") is None and (
                not overwrite or candidate.members or _tie_types(candidate)
            ):
                break
            duration = candidate.duration
        if duration <= 0:
            break
        spent = min(remaining, duration)
        if element.tag == "note" and element.find("rest") is None and spent < duration:
            _written(duration - spent)
        plan.append((element, duration - spent))
        remaining -= spent
        if not remaining:
            return plan
        after += duration
    raise ValueError("后面没有足够的同声部连续休止。请先处理下一拍或小节边界")


def _resize_space(note, last, shifts, divisions):
    bar = note.measure.element
    if shifts and isinstance(shifts[0], Fraction):
        offset = list(bar).index(last.element) + 1
        for index, length in enumerate(shifts):
            bar.insert(offset + index, _rest(note, length, divisions))
        return
    for node, remainder in shifts:
        index = list(bar).index(node)
        if not remainder:
            bar.remove(node)
        elif node.tag == "forward":
            node.find("duration").text = str(remainder * divisions)
        elif node.find("rest") is None:
            _set_length(node, remainder, divisions)
        else:
            lengths = _partition(remainder)
            _set_length(node, lengths[0], divisions)
            for offset, length in enumerate(lengths[1:], 1):
                bar.insert(index + offset, _rest(note, length, divisions))


BEAM_LEVELS = {name: index for index, name in enumerate((
    "eighth", "16th", "32nd", "64th", "128th", "256th", "512th", "1024th"
), 1)}


def _beam_beats(document, bar):
    time = _current_time(document.parts[bar.part][1][:bar.index + 1])
    if time is None:
        return [Fraction(1)] * 4, True
    groups = []
    simple_duple = False
    for beats, beat_type in zip(time.findall("beats"), time.findall("beat-type")):
        counts = [int(count) for count in beats.text.split("+")]
        unit = Fraction(4, int(beat_type.text))
        if len(counts) > 1:
            groups.extend(count * unit for count in counts)
        elif counts[0] > 3 and counts[0] % 3 == 0 and unit <= Fraction(1, 2):
            groups.extend([3 * unit] * (counts[0] // 3))
        else:
            groups.extend([unit] * counts[0])
            simple_duple = len(time.findall("beats")) == 1 and counts[0] in (2, 4) and unit >= 1
    return groups, simple_duple


def _metrical_rests(document, note, start, length):
    beats, _ = _beam_beats(document, note.measure)
    cursor = Fraction()
    end = start + length
    result = []
    for beat in beats:
        left = max(start, cursor)
        cursor += beat
        right = min(end, cursor)
        if right <= left:
            continue
        try:
            result.extend(_partition(right - left))
        except ValueError:
            return _partition(length)
    return result if sum(result) == length else _partition(length)


def _beam_run(run):
    if len(run) < 2:
        return
    for index, (note, level) in enumerate(run):
        for number in range(1, level + 1):
            left = index > 0 and run[index - 1][1] >= number
            right = index + 1 < len(run) and run[index + 1][1] >= number
            if left and right:
                value = "continue"
            elif left or right:
                value = "end" if left else "begin"
            elif number > 1:
                value = "backward hook" if index else "forward hook"
            else:
                continue
            beam = ET.Element("beam", number=str(number))
            beam.text = value
            _put(note.element, beam, NOTE_ORDER)


def _rebeam(document, bar, track):
    notes = [note for note in bar.notes if not note.leader and not note.grace and note.track == track]
    notes.sort(key=lambda note: note.onset)
    if any(member.staff != note.staff for note in notes for member in note.members):
        return
    if any(note.staff != track[0] and note.voice == track[1] and note.element.find("beam") is not None
           for note in bar.notes):
        levels = [beam.text for note in notes for beam in note.element.findall("beam")
                  if beam.get("number", "1") == "1"]
        depth = 0
        for edge in levels:
            depth += (edge == "begin") - (edge == "end")
            if depth < 0 or edge == "continue" and not depth:
                return
        if depth:
            return
    if not any(note.element.find("beam") is not None
               or note.element.findtext("type") in BEAM_LEVELS for note in notes):
        return
    beats, simple_duple = _beam_beats(document, bar)
    boundaries = []
    for beat in beats:
        boundaries.append((boundaries[-1] if boundaries else Fraction()) + beat)
    document.edit(bar)
    run = []
    for note in notes:
        _remove(note.element, "beam")
        level = BEAM_LEVELS.get(note.element.findtext("type"), 0)
        if not level or note.element.find("rest") is not None:
            _beam_run(run)
            run = []
            continue
        if run:
            previous, previous_level = run[-1]
            beat = bisect_right(boundaries, note.onset)
            old_beat = bisect_right(boundaries, previous.onset)
            four_eighths = (simple_duple and beat % 2 == 1 and level == previous_level == 1
                            and all(item.duration == Fraction(1, 2) for item, _ in run)
                            and note.duration == Fraction(1, 2))
            if previous.after != note.position or beat != old_beat and not four_eighths:
                _beam_run(run)
                run = []
        run.append((note, level))
    _beam_run(run)


def _fill_beams(document, bar, track):
    notes = sorted((note for note in bar.notes if note.track == track and not note.leader), key=lambda note: note.onset)
    beats, _ = _beam_beats(document, bar)
    left = Fraction()
    for beat in beats:
        right = left + beat
        group = [note for note in notes if note.onset < right and (note.onset >= left or note.onset + note.duration > left)]
        if len(group) > 1 and group[0].onset == left and group[-1].onset + group[-1].duration == right:
            run = []
            for note in group:
                cluster = [note, *note.members]
                written = note.element.findtext("type")
                level = BEAM_LEVELS.get(written)
                dots = len(note.element.findall("dot"))
                if (not level or note.grace or note.duration != LENGTHS[written] * (2 - Fraction(1, 2 ** dots))
                        or any(member.track != track or any(member.element.find(tag) is not None for tag in
                               ("beam", "rest", "time-modification", "cue", "notations/tuplet"))
                               or member.element.get("print-object") == "no" for member in cluster)):
                    break
                if run and run[-1][0].after != note.position:
                    break
                run.append((note, level))
            if len(run) == len(group):
                document.edit(bar)
                _beam_run(run)
        left = right


def _beam_selection(document, command):
    if "range" in command:
        from .passages import _rect

        first, last, staves = _rect(document, command["range"])
        return {(part, bar.index, note.track)
                for part, staff in staves for bar in document.parts[part][1][first:last + 1]
                for note in bar.notes if note.staff == staff}
    ids = command.get("ids", [command.get("id")])
    if not isinstance(ids, list) or not ids or len(ids) > 10000:
        raise ValueError("音符选区无效")
    return {(note.measure.part, note.measure.index, note.track) for note in map(document.note, ids)}


def _rhythm(document, note, command):
    base = note.group
    if base.grace:
        raise ValueError("请使用倚音属性设置倚音的书面值")
    wanted = _duration(command.get("duration"))
    if wanted == base.duration:
        return
    group = [base, *base.members]
    if any(member.duration != base.duration for member in group):
        raise ValueError("和弦中的时值不一致，请先修正该和弦")
    if any(_tie_types(member) for member in group):
        raise ValueError("时值调整前请先处理该音的延音线")
    modification = base.element.find("time-modification")
    if modification is not None:
        raise ValueError("请选择整个连音组后修改其节奏")
    _written(wanted)
    last = group[-1]
    change = wanted - base.duration
    if change < 0:
        shifts = (_metrical_rests(document, base, base.onset + wanted, -change)
                  if command.get("overwrite") else _partition(-change))
    else:
        shifts = _next_silence(document, last, change, overwrite=bool(command.get("overwrite")))
    lengths = [wanted, *(shifts if change < 0 else [duration for _, duration in shifts])]
    document.edit(base.measure)
    divisions = _grid(document, base, lengths)
    for member in group:
        _set_length(member.element, wanted, divisions)
    _resize_space(base, last, shifts, divisions)


def _detachable_spans(note):
    for group in note.element.findall("notations"):
        for marker in group:
            if marker.tag in ("slur", "glissando", "slide"):
                yield group, marker
        for ornaments in group.findall("ornaments"):
            for marker in ornaments.findall("tremolo"):
                if marker.get("type") in ("start", "stop"):
                    yield ornaments, marker


def _drop_note_spans(document, note):
    spans = list(_detachable_spans(note))
    if not spans:
        return
    rows = list(document.same_part_notes(note))
    index = rows.index(note)
    for parent, marker in spans:
        side = marker.get("type")
        if side not in ("start", "stop"):
            raise ValueError("此记号的续接端点需要单独处理")
        candidates = rows[index + 1:] if side == "start" else reversed(rows[:index])
        number = marker.get("number", "1")
        for other in candidates:
            if other.voice != note.voice:
                continue
            match = next(((group, node) for group, node in _detachable_spans(other)
                          if node.tag == marker.tag and node.get("number", "1") == number), None)
            if match is None:
                continue
            partner_parent, partner = match
            if partner.get("type") == ("stop" if side == "start" else "start"):
                document.edit(other.measure)
                partner_parent.remove(partner)
                _trim_notations(other.element)
            break
        parent.remove(marker)
    _trim_notations(note.element)


def _to_rest(document, note, whole_chord=False):
    if note.element.find("rest") is not None:
        return
    document.edit(note.measure)
    _drop_note_spans(document, note)
    if whole_chord:
        for member in note.members:
            _drop_note_spans(document, member)
            _unlink_ties(document, member)
            note.measure.element.remove(member.element)
    if note.grace:
        if note.members or note.leader:
            raise ValueError("请先处理倚音和弦")
        document.edit(note.measure)
        note.measure.element.remove(note.element)
        return
    if note.leader is not None:
        document.edit(note.measure)
        _unlink_ties(document, note)
        note.measure.element.remove(note.element)
        return
    if note.members and not whole_chord:
        replacement = note.members[0]
        if (replacement.duration != note.duration or replacement.staff != note.staff
                or replacement.voice != note.voice):
            raise ValueError("该跨谱表和弦的主音不能单独删除")
        for tag in ("lyric", "beam"):
            if replacement.element.find(tag) is None:
                for node in note.element.findall(tag):
                    _put(replacement.element, deepcopy(node), NOTE_ORDER)
        document.edit(note.measure)
        _unlink_ties(document, note)
        _remove(replacement.element, "chord")
        note.measure.element.remove(note.element)
        return
    document.edit(note.measure)
    _unlink_ties(document, note)
    for tag in ("pitch", "unpitched", "accidental", "lyric", "stem", "notehead", "notehead-text", "beam"):
        _remove(note.element, tag)
    _child(note.element, "rest", NOTE_ORDER)
    for notations in note.element.findall("notations"):
        for tag in ("ornaments", "articulations", "arpeggiate", "non-arpeggiate", "glissando", "slide"):
            _remove(notations, tag)
    _trim_notations(note.element)


def _input_pitch(document, note, command):
    articulations = command.get("articulations", [])
    if (not isinstance(articulations, list) or len(articulations) > 4
            or any(not isinstance(mark, str) or mark not in ARTICULATIONS for mark in articulations)):
        raise ValueError("无效的录入发音记号")
    extra_marks = command.get("marks", [])
    if not isinstance(extra_marks, list) or len(extra_marks) > 16:
        raise ValueError("无效的录入音符记号")
    for item in extra_marks:
        if (not isinstance(item, dict) or not isinstance(item.get("mark"), str)
                or item["mark"] not in ORNAMENTS | NOTE_MARKS):
            raise ValueError("无效的录入音符记号")
    dynamic = command.get("dynamic")
    if dynamic is not None and (not isinstance(dynamic, str) or dynamic not in DYNAMICS):
        raise ValueError("无效的录入力度记号")
    text = command.get("text")
    if text is not None and (not isinstance(text, str) or not text.strip() or len(text) > 512):
        raise ValueError("无效的录入表情文字")
    if command.get("duration") is not None:
        _rhythm(document, note, command)
        original_id = note.id
        document.reindex()
        note = document.note(original_id)
    spelling = _parse_pitch(command, _pitch(note.element))
    if not 0 <= _midi(spelling) + 12 * note.clef_octave <= 127:
        raise ValueError("实际发声音高超出 MIDI 范围")
    if command.get("chord"):
        base = note.group
        if _pitch(base.element) is None or base.grace:
            raise ValueError("请先录入和弦的主音")
        if any(_pitch(member.element) == spelling for member in [base, *base.members]):
            return
        document.edit(base.measure)
        node = ET.Element("note")
        ET.SubElement(node, "chord")
        for tag in ("duration", "voice", "type", "dot", "time-modification", "staff"):
            for child in note.element.findall(tag):
                node.append(deepcopy(child))
        last = base.members[-1] if base.members else base
        bar = base.measure.element
        bar.insert(list(bar).index(last.element) + 1, node)
        target = Note(node, base.measure, last.number + 1, base.onset, base.duration,
                      note.divisions, note.staff, note.voice, note.clef_octave, note.fifths, base)
        _write_pitch(target, spelling)
    elif _pitch(note.element) is not None:
        _pitch_command(document, note, command)
    else:
        document.edit(note.measure)
        _write_pitch(note, spelling)
    if command.get("explicit"):
        _child((target if command.get("chord") else note).element,
               "accidental", NOTE_ORDER).text = ACCIDENTALS[spelling[1]]
    if articulations:
        group = note.group
        document.edit(group.measure)
        marks = _child(_child(group.element, "notations", NOTE_ORDER), "articulations")
        for mark in articulations:
            if marks.find(mark) is None:
                ET.SubElement(marks, mark)
    if extra_marks:
        leader = note.group
        document.edit(leader.measure)
        for item in extra_marks:
            mark = item["mark"]
            root = _child(leader.element, "notations", NOTE_ORDER)
            if mark in ORNAMENTS:
                root = _child(root, "ornaments")
            if root.find(mark) is not None:
                continue
            _new_mark_element(root, mark, item)
    if dynamic is not None:
        _set_direction(document, note, {"type": "mark", "mark": dynamic}, dynamic)
    if text is not None:
        _set_direction(document, note, {"type": "mark", "mark": "words", "text": text}, "words")


def _range_groups(document, first, last):
    first, last = first.group, last.group
    if first.measure is not last.measure or first.track != last.track:
        raise ValueError("此命令请选择同一小节、同一声部的连续音符")
    if last.onset < first.onset:
        first, last = last, first
    group = [note for note in first.measure.notes
             if not note.leader and not note.grace and note.track == first.track
             and first.onset <= note.onset <= last.onset]
    order = list(first.measure.element)
    occupied = {item.element for base in group for item in [base, *base.members]}
    inline = [node for node in order[order.index(first.element):
                                    order.index((last.members or [last])[-1].element) + 1]
              if isinstance(node.tag, str)]
    if not all(element in occupied for element in inline):
        raise ValueError("选区中有其他谱表或方向记号，请缩小选区")
    if any(a.onset + a.duration != b.onset for a, b in zip(group, group[1:])):
        raise ValueError("选定声部的音符在拍点上不连续")
    return group


def _tuplet(document, first, command):
    last = document.note(command["end"]) if command.get("end") else first
    groups = _range_groups(document, first, last)
    if not groups:
        raise ValueError("请先选中有时值的音符或休止")
    first, last = groups[0], groups[-1]
    actual = _integer(command.get("actual", 3), "连音实际数", 2, 32)
    normal = _integer(command.get("normal", 2), "连音正常数", 1, 32)
    if actual == normal:
        raise ValueError("实际数与正常数不能相同")
    members = [note for group in groups for note in [group, *group.members]]
    if any(note.element.find("time-modification") is not None or _tie_types(note) for note in members):
        raise ValueError("请先处理选区中的嵌套连音组或延音线")
    if any(note.divisions != first.divisions for note in members):
        raise ValueError("不能跨时值单位的位置建立连音组")
    if len(groups) == 1:
        slot = first.duration / actual
        if first.duration / normal not in WRITTEN:
            raise ValueError("该时值无法均分为指定连音组")
        lengths = [slot]
    else:
        lengths = [note.duration * Fraction(normal, actual) for note in groups]
    modification = ET.Element("time-modification")
    ET.SubElement(modification, "actual-notes").text = str(actual)
    ET.SubElement(modification, "normal-notes").text = str(normal)
    for length in lengths:
        _written(length, modification)
    change = (sum(lengths) - sum(note.duration for note in groups)) if len(groups) > 1 else Fraction(0)
    shifts = (_partition(-change) if change < 0
              else _next_silence(document, (last.members or [last])[-1], change))
    needed = [*lengths, *(shifts if change < 0 else [duration for _, duration in shifts])]
    document.edit(first.measure)
    divisions = _grid(document, first, needed)
    for group, length in zip(groups, lengths):
        for note in [group, *group.members]:
            _set_length(note.element, length, divisions, modification)
            _put(note.element, deepcopy(modification), NOTE_ORDER)
    end = last.element
    bar = first.measure.element
    if len(groups) == 1:
        offset = list(bar).index((first.members or [first])[-1].element) + 1
        for index in range(actual - 1):
            end = _rest(first, lengths[0], divisions, modification)
            bar.insert(offset + index, end)
    else:
        _resize_space(first, (last.members or [last])[-1], shifts, divisions)
    ET.SubElement(_child(first.element, "notations", NOTE_ORDER), "tuplet",
                  {"type": "start", "number": "1", "bracket": "yes"})
    ET.SubElement(_child(end, "notations", NOTE_ORDER), "tuplet", {"type": "stop", "number": "1"})


def _direction_events(bar):
    cursor = Fraction()
    divisions = bar.input_divisions
    for child in bar.element:
        if child.tag == "attributes":
            value = _loose_fraction(child.findtext("divisions"), None)
            if value is not None and value > 0:
                divisions = value
        elif child.tag in ("backup", "forward"):
            sign = -1 if child.tag == "backup" else 1
            cursor += sign * max(Fraction(0), _loose_fraction(child.findtext("duration"))) / divisions
        elif child.tag == "note" and child.find("chord") is None and child.find("grace") is None:
            cursor += max(Fraction(0), _loose_fraction(child.findtext("duration"))) / divisions
        elif child.tag == "direction":
            offset = _loose_fraction(child.findtext("offset")) / divisions
            yield child, cursor + offset


def _direction(note, kind, attributes=None, placement=None, after=False, node=None):
    direction = ET.Element("direction", {"placement": placement} if placement else {})
    contents = ET.SubElement(direction, "direction-type")
    marker = node if node is not None else ET.Element(kind, attributes or {})
    contents.append(marker)
    ET.SubElement(direction, "voice").text = note.voice
    ET.SubElement(direction, "staff").text = str(note.staff)
    base = note.group
    group = [base, *base.members]
    anchor = group[-1] if after else base
    parent = base.measure.element
    parent.insert(list(parent).index(anchor.element) + int(after), direction)
    return direction, marker


def _placement(command, default=None):
    placement = command.get("placement", default)
    if placement not in (None, "above", "below"):
        raise ValueError("记号位置须为 above 或 below")
    return placement


def _remove_direction_item(direction, kind):
    changed = False
    for contents in direction.findall("direction-type"):
        item = contents.find(kind)
        if item is None:
            continue
        contents.remove(item)
        changed = True
        if not len(contents):
            direction.remove(contents)
    return changed


def _direction_empty(direction):
    return all(child.tag in ("offset", "voice", "staff") for child in direction)


_TEMPO_UNIT_SIZES = {
    "maxima": 32, "long": 16, "breve": 8, "whole": 4, "half": 2,
    "quarter": 1, "eighth": 0.5, "16th": 0.25, "32nd": 0.125, "64th": 0.0625,
}
_TEMPO_UNIT_ALIASES = {
    "♩": "quarter", "𝅘𝅥": "quarter", "q": "quarter",
    "𝅗𝅥": "half", "h": "half",
    "♪": "eighth", "𝅘𝅥𝅮": "eighth", "e": "eighth",
    "𝅝": "whole", "w": "whole", "𝅘𝅥𝅯": "16th", "𝅘𝅥𝅰": "32nd",
}


def _tempo_unit_size(name):
    name = str(name or "quarter").strip().lower()
    name = _TEMPO_UNIT_ALIASES.get(name, name)
    name = name.rstrip(".")
    tied = name.split("+")
    total = 0.0
    for part in tied:
        match = re.fullmatch(r"(\d+)(?:th|nd|rd|st)", part)
        size = 4 / int(match.group(1)) if match else _TEMPO_UNIT_SIZES.get(part)
        if not size:
            raise ValueError("速度拍值须为 whole/half/quarter/eighth/16th 等有效拍值")
        total += size
    return total


def _tempo_number(value, label="速度"):
    number = _number(value, label)
    if not 15 <= number <= 500:
        raise ValueError(f"{label}必须在 15–500 之间")
    formatted = (str(number.numerator) if number.denominator == 1
                 else f"{float(number):g}")
    return number, formatted


def _tempo_format(value):
    number = float(value)
    return str(int(number)) if abs(number - round(number)) < 1e-9 else f"{number:g}"


def _tempo_values(command, local):
    raw_unit = next((command.get(key) for key in
                     ("beatUnit", "beat_unit", "beat-unit", "unit") if command.get(key) is not None), None)
    has_unit = raw_unit is not None
    raw_dots = next((command.get(key) for key in
                     ("dots", "dot", "dotted", "beatUnitDots", "beat-unit-dots")
                     if command.get(key) is not None), None)
    has_dots = raw_dots is not None
    unit_name = None
    dots = 0
    if has_unit:
        unit_text = str(raw_unit).strip().lower()
        unit_match = re.match(r"^([^.+]+)([.·]+)?$", unit_text)
        if unit_match:
            unit_name = unit_match.group(1)
            unit_name = _TEMPO_UNIT_ALIASES.get(unit_name, unit_name)
            if unit_match.group(2):
                dots = len(unit_match.group(2))
    if has_dots:
        if isinstance(raw_dots, bool):
            dots = 1 if raw_dots else 0
        elif isinstance(raw_dots, str) and raw_dots.strip().lower() in ("true", "yes", "on"):
            dots = 1
        elif isinstance(raw_dots, str) and raw_dots.strip().lower() in ("false", "no", "off", ""):
            dots = 0
        else:
            dots = _integer(raw_dots, "附点数", 0, 3)
    existing_unit, existing_dots = None, 0
    for _, node in local:
        metro = node.find("direction-type/metronome")
        if metro is not None:
            existing_unit = (metro.findtext("beat-unit") or "quarter").strip().lower()
            existing_unit = _TEMPO_UNIT_ALIASES.get(existing_unit, existing_unit)
            existing_dots = len(metro.findall("beat-unit-dot"))
            break
    if unit_name is None:
        unit_name = existing_unit or "quarter"
        if not has_dots:
            dots = existing_dots
    elif not has_dots:
        dots = 0
    size = _tempo_unit_size(unit_name)
    factor = size * (2 - 0.5 ** dots)
    printed_raw = command.get("perMinute")
    if printed_raw is not None:
        printed_number, printed = _tempo_number(printed_raw)
        quarter_number = printed_number * Fraction(str(factor)) if isinstance(factor, float) and factor.is_integer() else printed_number * factor
    elif has_unit or has_dots:
        printed_number, printed = _tempo_number(command.get("bpm"))
        quarter_number = printed_number * factor
    else:
        quarter_value = _integer(command.get("bpm"), "速度", 15, 500)
        quarter_number = Fraction(quarter_value)
        printed_number = quarter_number / Fraction(str(factor))
        if not 15 <= printed_number <= 500:
            raise ValueError("折算后的拍速必须在 15–500 之间")
        printed = _tempo_format(printed_number)
    quarter = _tempo_format(quarter_number)
    if not 15 <= float(quarter_number) <= 1000:
        raise ValueError("折算后的四分音符速度必须在 15–1000 之间")
    return unit_name, dots, printed, quarter


def _set_direction(document, note, command, mark):
    is_tempo = mark == "tempo"
    is_text = mark in ("text", "words")
    kind = "metronome" if is_tempo else ("words" if is_text else "dynamics")
    position = _number(command.get("at", str(note.onset)), "速度拍位") if is_tempo else note.onset
    if is_tempo and not 0 <= position < note.measure.length:
        raise ValueError("速度须放在小节内")
    local = []
    if is_tempo:
        for _, measures in document.parts:
            if note.measure.index < len(measures):
                bar = measures[note.measure.index]
                local.extend((bar, node) for node, time in _direction_events(bar)
                             if time == position and
                             (node.find("direction-type/metronome") is not None or
                              node.find("sound[@tempo]") is not None))
    else:
        local = [(note.measure, node) for node, time in _direction_events(note.measure)
                 if time == note.onset and node.findtext("staff", "1") == str(note.staff)
                 and node.findtext("voice") in (None, "", note.voice)
                 and node.find(f"direction-type/{kind}") is not None]
        if is_text:
            local = [(bar, node) for bar, node in local
                     if command.get("oldText") == node.findtext("direction-type/words")]
    if command.get("remove"):
        if mark in DYNAMICS:
            local = [(bar, node) for bar, node in local
                     if node.find(f"direction-type/dynamics/{mark}") is not None]
    elif is_tempo:
        unit, dots, printed, quarter = _tempo_values(command, local)
        metronome = ET.Element("metronome")
        ET.SubElement(metronome, "beat-unit").text = unit
        for _ in range(dots):
            ET.SubElement(metronome, "beat-unit-dot")
        ET.SubElement(metronome, "per-minute").text = printed
    elif is_text:
        text = _text(command.get("text"), "文字记号")
        if not text.strip():
            raise ValueError("文字记号不能为空")
    for bar, node in local:
        document.edit(bar)
        _remove_direction_item(node, kind)
        if is_tempo or kind == "dynamics":
            sound = node.find("sound")
            if sound is not None:
                sound.attrib.pop("tempo" if is_tempo else "dynamics", None)
                if not sound.attrib and not len(sound):
                    node.remove(sound)
        if _direction_empty(node):
            bar.element.remove(node)
    if command.get("remove"):
        return
    if is_tempo:
        top = document.parts[0][1][note.measure.index]
        anchors = [candidate for candidate in top.notes if candidate.leader is None and not candidate.grace and candidate.staff == 1]
        if not anchors:
            raise ValueError("需要第一谱表的小节拍位才能放置速度")
        anchor = max((candidate for candidate in anchors if candidate.onset <= position),
                     key=lambda candidate: candidate.onset, default=anchors[0])
        offset = position - anchor.onset
        document.edit(top)
        divisions = _grid(document, anchor, [abs(offset)])
        direction, _ = _direction(anchor, kind, placement=_placement(command, "above"), node=metronome)
        _remove(direction, "voice")
        _remove(direction, "staff")
        if offset:
            ET.SubElement(direction, "offset", sound="yes").text = str(offset * divisions)
        ET.SubElement(direction, "sound", {"tempo": quarter})
    elif is_text:
        document.edit(note.measure)
        _, marker = _direction(note, kind, placement=_placement(command, "above"))
        marker.text = text
    else:
        document.edit(note.measure)
        _, marker = _direction(note, kind, placement=_placement(command, "below"))
        ET.SubElement(marker, mark)


def _new_mark_element(root, mark, command):
    placement = _placement(command)
    attrs = {"placement": placement} if placement and mark not in ("arpeggiate", "non-arpeggiate", "fermata") else {}
    node = ET.SubElement(root, mark, attrs)
    if mark == "tremolo":
        node.set("type", "single")
        node.text = str(_integer(command.get("strokes", 3), "震音线数", 1, 8))
    elif mark == "fermata":
        orientation = command.get("orientation", "upright")
        if orientation not in ("upright", "inverted"):
            raise ValueError("延长号方向无效")
        node.set("type", orientation)
    elif mark in ("arpeggiate", "non-arpeggiate"):
        property_name = "direction" if mark == "arpeggiate" else "type"
        choices = ("up", "down") if mark == "arpeggiate" else ("top", "bottom")
        value = command.get("direction" if mark == "arpeggiate" else "orientation")
        if value is not None:
            if value not in choices:
                raise ValueError("琶音记号的方向无效")
            node.set(property_name, value)
    return node


def _mark(document, note, command):
    mark = command.get("mark")
    if mark is None or not isinstance(mark, str):
        raise ValueError("请选择要应用的记号")
    mark = {"trill": "trill-mark", "arpeggio": "arpeggiate"}.get(mark, mark)
    if mark in DYNAMICS or mark in ("text", "words", "tempo"):
        return _set_direction(document, note, command, mark)
    document.edit(note.measure)
    if mark == "grace":
        if _pitch(note.element) is None or note.grace or command.get("remove"):
            raise ValueError("请选择普通音符，在该音前输入倚音")
        spelling = _parse_pitch(command, _pitch(note.element))
        if not 0 <= _midi(spelling) + 12 * note.clef_octave <= 127:
            raise ValueError("倚音的实际发声音高超出 MIDI 范围")
        node = ET.Element("note")
        ET.SubElement(node, "grace", {"slash": "yes"} if command.get("slash", True) else {})
        ET.SubElement(node, "voice").text = note.voice
        ET.SubElement(node, "type").text = "eighth"
        ET.SubElement(node, "staff").text = str(note.staff)
        base = note.group
        bar = note.measure.element
        bar.insert(list(bar).index(base.element), node)
        target = Note(node, note.measure, base.number, base.onset, Fraction(),
                      note.divisions, note.staff, note.voice, note.clef_octave, note.fifths)
        _write_pitch(target, spelling)
        return
    if mark not in ARTICULATIONS | ORNAMENTS | NOTE_MARKS:
        raise ValueError("暂未提供此类型的记号编辑")
    if note.element.find("rest") is not None and mark != "fermata":
        raise ValueError("这个记号需要选中音符")
    container = "articulations" if mark in ARTICULATIONS else "ornaments" if mark in ORNAMENTS else None
    path = f"notations/{container}/{mark}" if container else f"notations/{mark}"
    if command.get("remove") and note.element.find(path) is None:
        return
    root = _child(note.element, "notations", NOTE_ORDER)
    if mark in ARTICULATIONS:
        root = _child(root, "articulations")
    elif mark in ORNAMENTS:
        root = _child(root, "ornaments")
    existing = root.find(mark)
    if existing is not None:
        if mark == "tremolo" and existing.get("type", "single") == "single" and not command.get("remove"):
            existing.text = str(_integer(command.get("strokes", existing.text or 3), "震音线数", 1, 8))
            return
        if mark == "tremolo" and existing.get("type") in ("start", "stop"):
            other_edge = "stop" if existing.get("type") == "start" else "start"
            partners = [candidate for candidate in document.same_part_notes(note)
                        if candidate.id != note.id and candidate.track == note.track
                        and candidate.voice == note.voice]
            partner = min((candidate for candidate in partners
                           if (marker := candidate.element.find("notations/ornaments/tremolo")) is not None
                           and marker.get("type") == other_edge),
                          key=lambda candidate: abs(candidate.position - note.position), default=None)
            if partner is not None:
                marker = partner.element.find("notations/ornaments/tremolo")
                parent = next(item for item in partner.element.findall("notations") if marker in list(item))
                parent.remove(marker)
                _trim_notations(partner.element)
                document.edit(partner.measure)
        root.remove(existing)
        _trim_notations(note.element)
        if not command.get("remove"):
            fresh = _child(note.element, "notations", NOTE_ORDER)
            if mark in ARTICULATIONS:
                fresh = _child(fresh, "articulations")
            elif mark in ORNAMENTS:
                fresh = _child(fresh, "ornaments")
            _new_mark_element(fresh, mark, command)
    elif not command.get("remove"):
        _new_mark_element(root, mark, command)


DIRECTION_SPANS = {
    "crescendo": ("wedge", "crescendo"), "diminuendo": ("wedge", "diminuendo"),
    "pedal": ("pedal", "start"), "8va": ("octave-shift", "down"),
    "8vb": ("octave-shift", "up"), "15ma": ("octave-shift", "down"),
    "15mb": ("octave-shift", "up"),
}


def _span_number(events, start, end):
    occupied = set()
    open_ = {}
    for position, number, edge in sorted(events, key=lambda item: item[0]):
        if edge == "stop":
            beginning = open_.pop(number, None)
            if ((beginning is None and start <= position)
                    or (beginning is not None and beginning <= end and position >= start)):
                occupied.add(number)
        elif edge not in ("continue", "change", "discontinue"):
            if number in open_:
                occupied.add(number)
            open_[number] = position
    occupied.update(number for number, position in open_.items() if position <= end)
    for index in range(1, 17):
        if str(index) not in occupied:
            return str(index)
    raise ValueError("选区内同时存在的线条已用完编号")


def _direction_span(document, start, end, command, mark):
    if start.track != end.track:
        raise ValueError("力度线、踏板与八度线的端点须在同一谱表和声部")
    name, edge = DIRECTION_SPANS[mark]
    after = name in ("pedal", "octave-shift")
    end_position = end.after if after else end.position
    rows = [(bar, element, node, bar.start + time)
            for bar in document.parts[start.measure.part][1]
            for element, time in _direction_events(bar)
            for node in element.findall(f"direction-type/{name}")]
    starts = {node.get("number", "1"): (bar, element, node) for bar, element, node, time in rows
              if time == start.position and node.get("type") == edge and
              element.findtext("staff", "1") == str(start.staff) and
              element.findtext("voice", start.voice) == start.voice and
              (name != "octave-shift" or node.get("size", "8") == ("15" if mark.startswith("15") else "8"))}
    matches = [(starts[node.get("number", "1")], (bar, element, node)) for bar, element, node, time in rows
               if time == end_position and node.get("number", "1") in starts and node.get("type") == "stop"
               and element.findtext("staff", "1") == str(end.staff)
               and element.findtext("voice", end.voice) == end.voice]
    if matches:
        for bar, element, marker in matches[0]:
            document.edit(bar)
            parent = next(item for item in element.findall("direction-type") if marker in list(item))
            parent.remove(marker)
            if not len(parent):
                element.remove(parent)
            if _direction_empty(element):
                bar.element.remove(element)
        return
    if command.get("remove"):
        return
    number = _span_number([(time, node.get("number", "1"), node.get("type"))
                           for _, _, node, time in rows], start.position, end_position)
    attrs = {"number": number}
    if name == "octave-shift":
        attrs["size"] = "15" if mark.startswith("15") else "8"
    if name == "pedal":
        attrs["line"] = "yes"
    placement = _placement(command, "above" if mark in ("8va", "15ma") else "below")
    _direction(start, name, {**attrs, "type": edge}, placement)
    _direction(end, name, {**attrs, "type": "stop"}, placement, after=after)


def _note_span(document, start, end, command, mark):
    if _pitch(start.element) is None or _pitch(end.element) is None:
        raise ValueError("请选择带音高的两个符头作为端点")
    if mark == "tie":
        if start.voice != end.voice or _pitch(start.element) != _pitch(end.element) or start.after != end.position:
            raise ValueError("同音延音线只能连接同声部、同音高的紧邻音符")
        if start.clef_octave != end.clef_octave:
            raise ValueError("延音线两端的实际发声音高需要一致")
        if "start" in _tie_types(start) and "stop" in _tie_types(end):
            partners = {item.id for item, _ in _tie_neighbors(document, start)}
            if end.id in partners:
                _remove_tie(start.element, "start")
                _remove_tie(end.element, "stop")
                return
        if command.get("remove"):
            return
        if "start" in _tie_types(start) or "stop" in _tie_types(end):
            raise ValueError("所选端点已与另一音符相连")
        for note, edge in ((start, "start"), (end, "stop")):
            _put(note.element, ET.Element("tie", {"type": edge}), NOTE_ORDER)
            ET.SubElement(_child(note.element, "notations", NOTE_ORDER), "tied", {"type": edge})
        return
    if mark == "tremolo":
        if start.duration != end.duration or start.after != end.position or start.track != end.track:
            raise ValueError("双音震音须选择同声部、时值相同的相邻音")
        strokes = _integer(command.get("strokes", 3), "震音线数", 1, 8)
        existing = [note.element.find("notations/ornaments/tremolo") for note in (start, end)]
        if all(marker is not None for marker in existing) and [marker.get("type") for marker in existing] == ["start", "stop"]:
            for note, marker in zip((start, end), existing):
                note.element.find("notations/ornaments").remove(marker)
                _trim_notations(note.element)
            return
        if command.get("remove"):
            return
        if any(marker is not None for marker in existing):
            raise ValueError("端点已包含震音")
        for note, edge in ((start, "start"), (end, "stop")):
            root = _child(_child(note.element, "notations", NOTE_ORDER), "ornaments")
            ET.SubElement(root, "tremolo", {"type": edge}).text = str(strokes)
        return
    starts = {node.get("number", "1"): node for node in start.element.findall(f"notations/{mark}")
              if node.get("type") == "start"}
    matches = [node for node in end.element.findall(f"notations/{mark}")
               if node.get("type") == "stop" and node.get("number", "1") in starts]
    if matches:
        target = matches[0]
        for note, node in ((start, starts[target.get("number", "1")]), (end, target)):
            parent = next(item for item in note.element.findall("notations") if node in list(item))
            parent.remove(node)
            _trim_notations(note.element)
        return
    if command.get("remove"):
        return
    number = _span_number([(note.position, node.get("number", "1"), node.get("type"))
                           for note in document.same_part_notes(start)
                           for node in note.element.findall(f"notations/{mark}")], start.position, end.position)
    for note, edge in ((start, "start"), (end, "stop")):
        attributes = {"type": edge, "number": number}
        placement = _placement(command)
        if placement:
            attributes["placement"] = placement
        ET.SubElement(_child(note.element, "notations", NOTE_ORDER), mark, attributes)


def _span(document, first, command):
    if command.get("end") is None:
        raise ValueError("请选择记号的起止音符")
    second = document.note(command["end"])
    if first.measure.part != second.measure.part:
        raise ValueError("暂不能新建跨乐器声部的记号")
    start, end = sorted((first, second), key=lambda note: (note.position, note.measure.index, note.number))
    mark = command.get("mark")
    if not isinstance(mark, str):
        raise ValueError("请选择要应用的线条")
    if end.position == start.position and mark not in ("pedal", "8va", "8vb", "15ma", "15mb"):
        raise ValueError("此记号需要两个不同的起音位置")
    document.edit(start.measure)
    document.edit(end.measure)
    if mark in DIRECTION_SPANS:
        return _direction_span(document, start, end, command, mark)
    if mark in ("tie", "slur", "glissando", "slide", "tremolo"):
        return _note_span(document, start, end, command, mark)
    raise ValueError("暂未提供此类型的跨音记号")


def _time_node(command):
    beats = str(command.get("beats", ""))
    try:
        numbers = [int(count.strip()) for count in beats.split("+")]
    except ValueError as error:
        raise ValueError("拍号分子须为整数或 3+2 一类的组合") from error
    if not numbers or any(n < 1 for n in numbers) or sum(numbers) > 64:
        raise ValueError("拍号的分子超出支持范围")
    denominator = _integer(command.get("beatType"), "拍号分母", 1, 64)
    if denominator & (denominator - 1):
        raise ValueError("拍号分母须为 2 的整数幂")
    result = ET.Element("time")
    ET.SubElement(result, "beats").text = "+".join(map(str, numbers))
    ET.SubElement(result, "beat-type").text = str(denominator)
    return result, Fraction(sum(numbers) * 4, denominator)


def _replace_attribute(bar, new):
    root = _attributes(bar.element)
    prior = next((child for child in root.findall(new.tag)
                  if child.get("number", "1") == new.get("number", "1")), None)
    if prior is not None:
        root.remove(prior)
    _put(root, new, ATTR_ORDER)


def _attribute(document, note, command):
    mark = command.get("mark")
    if mark == "time":
        new, length = _time_node(command)
        if command.get("scope") == "selection":
            from .commands import change_meter

            change_meter(document, note, command, new, length)
            return
        for _, measures in document.parts:
            if note.measure.index >= len(measures):
                continue
            current = measures[note.measure.index]
            for following in measures[note.measure.index:]:
                if following is not current and following.element.find("attributes/time") is not None:
                    break
                if following.length != length and not (following.element.get("implicit") == "yes"
                                                       and following.length < length):
                    raise ValueError(f"第 {following.element.get('number')} 小节有 {following.length} 拍，请先调整到 {length} 拍")
            document.edit(current)
            _replace_attribute(current, deepcopy(new))
        return
    if mark == "key":
        new = ET.Element("key")
        fifths = _integer(command.get("fifths"), "调号升降数", -7, 7)
        ET.SubElement(new, "fifths").text = str(fifths)
        if command.get("mode") is not None:
            mode = command["mode"]
            if mode not in ("major", "minor", "none", "dorian", "phrygian", "lydian", "mixolydian", "aeolian", "ionian", "locrian"):
                raise ValueError("不支持该调式")
            ET.SubElement(new, "mode").text = mode
        for _, bars in document.parts:
            if note.measure.index < len(bars):
                target = bars[note.measure.index]
                document.edit(target)
                _replace_attribute(target, deepcopy(new))
        return
    if mark == "clef":
        from .commands import change_clef
        sign = command.get("sign")
        if sign not in ("G", "F", "C", "percussion"):
            raise ValueError("暂支持高音、低音、中音和打击乐谱号")
        new = ET.Element("clef", {"number": str(note.staff)})
        ET.SubElement(new, "sign").text = sign
        if sign != "percussion":
            line = _integer(command.get("line", {"G": 2, "F": 4, "C": 3}[sign]), "谱号线", 1, 5)
            ET.SubElement(new, "line").text = str(line)
        octave = _integer(command.get("octaveChange", note.clef_octave), "谱号八度", -2, 2)
        if octave:
            ET.SubElement(new, "clef-octave-change").text = str(octave)
        change_clef(document, note, command, new)
        return
    raise ValueError("请选择谱号、调号或拍号")


BARLINE_COMMANDS = {
    "repeat-start", "repeat-end", "ending-start", "ending-stop", "ending-discontinue",
    "double", "final",
}


def _barline(document, note, command):
    mark = command.get("mark")
    if mark not in BARLINE_COMMANDS:
        raise ValueError("未知的小节线类型")
    location = "left" if mark in ("repeat-start", "ending-start") else "right"
    for _, measures in document.parts:
        if note.measure.index >= len(measures):
            continue
        bar = measures[note.measure.index]
        existing = next((node for node in bar.element.findall("barline")
                         if node.get("location", "right") == location), None)
        if existing is None:
            if command.get("remove"):
                continue
            existing = ET.Element("barline", {"location": location})
            document.edit(bar)
            if location == "left":
                bar.element.insert(0, existing)
            else:
                bar.element.append(existing)
        else:
            document.edit(bar)
        if mark.startswith("repeat"):
            kind = "repeat"
            attrs = {"direction": "forward" if mark == "repeat-start" else "backward"}
        elif mark.startswith("ending"):
            kind = "ending"
            number = str(command.get("number", "1"))
            if number not in ("1", "2"):
                raise ValueError("现有播放引擎支持第一和第二反复房子")
            attrs = {"number": number, "type": mark.partition("-")[2]}
        else:
            kind = "bar-style"
            attrs = {}
        _remove(existing, kind)
        if not command.get("remove"):
            value = ET.Element(kind, attrs)
            if kind == "bar-style":
                value.text = "light-light" if mark == "double" else "light-heavy"
            _put(existing, value, ("bar-style", "footnote", "level", "wavy-line", "segno", "coda", "fermata", "ending", "repeat"))
        if not len(existing):
            bar.element.remove(existing)


def _voice(document, note, command):
    voice = str(_integer(command.get("voice"), "声部序号", 1, 16))
    first = note.group
    if any(_tie_types(member) or member.element.find("notations/slur") is not None
           for member in [first, *first.members]):
        raise ValueError("调整 voice 前请先处理连线及声部归属")
    if any(candidate.track == (first.staff, voice) and not candidate.grace and
           candidate is not first and candidate.group is not first and
           candidate.onset < first.onset + first.duration and
           candidate.onset + candidate.duration > first.onset for candidate in first.measure.notes):
        raise ValueError("目标 voice 在该时段已有音符或休止")
    document.edit(first.measure)
    for member in [first, *first.members]:
        _child(member.element, "voice", NOTE_ORDER).text = voice


def _nominal_length(time):
    if time is None:
        return None
    top = time.findall("beats")
    bottom = time.findall("beat-type")
    if not top or len(top) != len(bottom):
        return None
    try:
        return sum(Fraction(sum(map(int, beats.text.split("+"))) * 4, int(beat_type.text))
                   for beats, beat_type in zip(top, bottom))
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _current_time(measures):
    for bar in reversed(measures):
        marker = bar.element.find("attributes/time")
        if marker is not None:
            return marker
    return None


def _empty_measure(number, source, divisions, duration, context, inherit):
    bar = ET.Element("measure", {"number": number})
    if inherit:
        _inherit_attributes([item.element for item in context], bar)
    if (duration * divisions).denominator != 1:
        raise ValueError("当前时值单位无法精确写入整小节休止")
    staves = next((candidate.element.findtext("attributes/staves")
                  for candidate in reversed(context)
                  if candidate.element.find("attributes/staves") is not None), "1")
    staff_count = max(int(staves or 1), *(note.staff for note in source.notes), 1)
    for staff in range(1, staff_count + 1):
        if staff > 1:
            ET.SubElement(ET.SubElement(bar, "backup"), "duration").text = str(duration * divisions)
        node = ET.SubElement(bar, "note")
        ET.SubElement(node, "rest", {"measure": "yes"})
        ET.SubElement(node, "duration").text = str(duration * divisions)
        ET.SubElement(node, "voice").text = "1"
        if staff_count > 1:
            ET.SubElement(node, "staff").text = str(staff)
    return bar


def _delete_measures(document, first, last):
    for _, measures in document.parts:
        removed = measures[first:last + 1]
        if not removed:
            continue
        spans = {}
        for bar in removed:
            if bar.element.find("barline/repeat") is not None or bar.element.find("barline/ending") is not None:
                raise ValueError("选区包含反复边界")
            for node in bar.element.findall("direction/sound"):
                if any(key in node.attrib for key in ("dacapo", "dalsegno", "segno", "coda", "tocoda", "fine")):
                    raise ValueError("选区包含反复跳转")
            for note in bar.notes:
                for neighbor, _ in _tie_neighbors(document, note) if _tie_types(note) else ():
                    if not first <= neighbor.measure.index <= last:
                        raise ValueError("选区边缘有跨小节延音线")
                markers = [(n, note.track) for path in ("slur", "glissando", "slide", "ornaments/tremolo")
                           for n in note.element.findall(f"notations/{path}")]
                for node, track in markers:
                    edge = node.get("type")
                    if edge in ("start", "stop"):
                        spans.setdefault((node.tag, node.get("number", "1"), track[1]), []).append(edge)
            for direction in bar.element.findall("direction"):
                for path in ("wedge", "pedal", "octave-shift", "dashes", "bracket"):
                    for node in direction.findall(f"direction-type/{path}"):
                        edge = node.get("type")
                        if edge in ("start", "crescendo", "diminuendo", "up", "down", "stop"):
                            key = (path, node.get("number", "1"), direction.findtext("staff", "1"))
                            spans.setdefault(key, []).append("stop" if edge == "stop" else "start")
        for edges in spans.values():
            depth = 0
            for edge in edges:
                depth += 1 if edge == "start" else -1
                if depth < 0:
                    break
            if depth:
                raise ValueError("选区边缘有跨小节记号")
        if last + 1 < len(measures) and any(bar.element.find("attributes") is not None for bar in removed):
            target = measures[last + 1]
            document.edit(target)
            _inherit_attributes([bar.element for bar in measures[:last + 1]], target.element, unchanged_prefix=first)
        if first == 0 and last + 1 < len(measures):
            target = measures[last + 1]
            target_note = next((note for note in target.notes if not note.grace), None)
            if target_note and not target.element.findall("direction/sound[@tempo]"):
                tempo = next((direction for bar in reversed(removed) for direction in reversed(bar.element.findall("direction"))
                              if direction.find("sound[@tempo]") is not None), None)
                if tempo is not None:
                    document.edit(target)
                    inherited = deepcopy(tempo)
                    _remove(inherited, "offset")
                    target.element.insert(list(target.element).index(target_note.element), inherited)
        for bar in removed:
            begin, finish = document.spans[bar.element]
            if finish is None:
                raise ValueError("这个小节的 XML 编码暂不支持原位写入")
            document.splices.append((begin, finish, b""))
        label = measures[0].element.get("number", "")
        if label.isascii() and label.isdigit() and (label == "0" or not label.startswith("0")):
            base = int(label)
            if all(bar.element.get("number") == str(base + index) for index, bar in enumerate(measures)):
                for index, bar in enumerate(measures[last + 1:], first):
                    document.edit(bar)
                    bar.element.set("number", str(base + index))


def _measure_command(document, note, command):
    action = command.get("action")
    if action not in ("insert-after", "insert-before", "delete"):
        raise ValueError("请选择在前插入、在后插入或删除小节")
    index = note.measure.index
    lengths = {len(measures) for _, measures in document.parts}
    if len(lengths) != 1 or index >= next(iter(lengths)):
        raise ValueError("需要各乐器声部的书面小节对齐后才能插入或删除")
    if action == "delete":
        end = document.note(command["end"]).measure.index if "end" in command else index
        first, last = sorted((index, end))
        if last - first + 1 >= next(iter(lengths)):
            raise ValueError("至少保留一个小节")
        _delete_measures(document, first, last)
        return
    existing = {bar.element.get("number") for _, measures in document.parts for bar in measures}
    label = note.measure.element.get("number", str(index + 1))
    suffix = 1
    while f"{label}-{suffix}" in existing:
        suffix += 1
    number = f"{label}-{suffix}"
    for _, measures in document.parts:
        bar = measures[index]
        begin, finish = document.spans[bar.element]
        if finish is None:
            raise ValueError("这个小节的 XML 编码暂不支持原位写入")
        slot = index + int(action == "insert-after")
        if slot > 0 and slot < len(measures):
            left, right = measures[slot - 1:slot + 1]
            if any("start" in _tie_types(left_note) and left_note.after == right.start
                   for left_note in left.notes):
                raise ValueError("插入位置有跨小节延音线，请先处理连线")
        context = measures[:slot] or measures[:1]
        duration = _nominal_length(_current_time(context))
        if duration is None or duration <= 0:
            raise ValueError("需要有效拍号才能建立整小节休止")
        if slot:
            divisions = measures[slot - 1].output_divisions
        else:
            divisions = measures[0].notes[0].divisions if bar.notes else bar.output_divisions
        inserted = _empty_measure(number, context[-1], divisions, duration, context, inherit=slot == 0)
        payload = ET.tostring(inserted, encoding=document.encoding, xml_declaration=False)
        offset = finish if action == "insert-after" else begin
        raw = b"\n " + payload if action == "insert-after" else payload + b"\n "
        document.splices.append((offset, offset, raw))


def _protected_paste(group):
    return any(
        _tie_types(item) or item.element.find("time-modification") is not None
        or item.staff != group.staff or item.voice != group.voice
        or any(item.element.find(f"notations/{tag}") is not None
               for tag in ("slur", "tuplet", "glissando", "slide", "wavy-line"))
        or any(tremolo.get("type", "single") != "single"
               for tremolo in item.element.findall("notations/ornaments/tremolo"))
        for item in [group, *group.members]
    )


def _paste_into_group(document, target, source):
    total = sum(group.duration for group in source)
    end = target.onset + total
    eligible = [note for note in target.measure.notes if not note.leader and not note.grace
                and note.track == target.track and target.onset <= note.onset < end]
    if not eligible:
        raise ValueError("所选段落的节拍与目标位置不齐")
    last = eligible[-1]
    beyond = last.onset + last.duration - end
    if beyond < 0 or beyond and (
        last.element.find("rest") is None or last.members
        or last.element.find("notations") is not None
    ):
        raise ValueError("所选段落的节拍与目标位置不齐")
    groups = _range_groups(document, eligible[0], eligible[-1])
    if any(_protected_paste(note) for note in [*source, *groups]):
        raise ValueError("选区里有连线、跨谱表和弦或连音组，暂不能安全粘贴")
    copies = []
    for group in source:
        for member in [group, *group.members]:
            copied = deepcopy(member.element)
            copied.tail = None
            for attribute in ("id", "default-x", "default-y", "relative-x", "relative-y"):
                copied.attrib.pop(attribute, None)
            _child(copied, "voice", NOTE_ORDER).text = target.voice
            _child(copied, "staff", NOTE_ORDER).text = str(target.staff)
            pitch = _pitch(copied)
            if pitch and member.clef_octave != target.clef_octave:
                octave = _integer(pitch[2] + member.clef_octave - target.clef_octave, "八度", 0, 9)
                copied.find("pitch/octave").text = str(octave)
            copies.append((copied, member.duration))
    document.edit(target.measure)
    tail = _metrical_rests(document, target, end, beyond) if beyond else []
    divisions = _grid(document, target, [*(duration for _, duration in copies), *tail])
    sibling = target.measure.element
    index = list(sibling).index(groups[0].element)
    for group in groups:
        for member in [group, *group.members]:
            sibling.remove(member.element)
    for offset, (node, duration) in enumerate(copies):
        _set_length(node, duration, divisions)
        sibling.insert(index + offset, node)
    for offset, duration in enumerate(tail, index + len(copies)):
        sibling.insert(offset, _rest(target, duration, divisions))


def _paste(document, destination, command, clipboard=None):
    origin = clipboard or Document(document.xml, editable=False, selected=document.selected)
    a = origin.note(command.get("source")).group
    b = origin.note(command.get("sourceEnd", command.get("source"))).group
    if a.measure.part != b.measure.part or a.track != b.track:
        raise ValueError("剪贴段落须在同一声部")
    first, last = sorted((a, b), key=lambda note: (note.measure.index, note.onset))
    dst = destination.group
    dst_part, dst_number, dst_track = dst.measure.part, dst.measure.index, dst.track
    changes = set()
    for measure in origin.parts[first.measure.part][1][first.measure.index:last.measure.index + 1]:
        lane = [note for note in measure.notes if note.track == first.track and not note.leader and not note.grace
                and (measure is not first.measure or note.onset >= first.onset)
                and (measure is not last.measure or note.onset <= last.onset)]
        if not lane:
            continue
        source = _range_groups(origin, lane[0], lane[-1])
        offset = measure.index - first.measure.index
        destination_bars = document.parts[dst_part][1]
        if dst_number + offset >= len(destination_bars):
            raise ValueError("目标谱段超出最后一个小节")
        bar = destination_bars[dst_number + offset]
        onset = dst.onset if not offset else lane[0].onset
        target = next((note for note in bar.notes if note.track == dst_track and not note.leader
                       and not note.grace and note.onset == onset), None)
        if target is None:
            raise ValueError("目标声部没有对齐的拍点")
        _paste_into_group(document, target, source)
        changes.add((dst_part, bar.index, dst_track))
        if measure is not last.measure:
            document.reindex()
    return changes


_PASSAGE_PITCH = re.compile(r"^([A-Ga-g])(#{1,2}|b{1,2}|x)?(-?\d+)$")


def _passage_pitch(value):
    if isinstance(value, dict):
        return {key: value[key] for key in ("step", "alter", "octave") if key in value}
    if not isinstance(value, str):
        raise ValueError("音高须为 C4、F#4、Bb3 一类的音名")
    match = _PASSAGE_PITCH.fullmatch(value.strip())
    if not match:
        raise ValueError(f"无法识别音高：{value}")
    spelling = match.group(2) or ""
    alter = {"": 0, "#": 1, "##": 2, "x": 2, "b": -1, "bb": -2}[spelling]
    return {"step": match.group(1).upper(), "alter": alter, "octave": int(match.group(3))}


def _passage_staff(document, chosen, patch):
    parts = {part for part, _ in chosen}
    part = patch.get("part")
    if part is None:
        if len(parts) == 1:
            part = next(iter(parts))
        else:
            raise ValueError("事件须指定 part 声部索引")
    if type(part) is not int or part not in parts:
        raise ValueError("事件所属声部不在选区内")
    allowed = sorted(staff for p, staff in chosen if p == part)
    staff = patch.get("staff")
    if staff is None:
        if len(allowed) == 1:
            staff = allowed[0]
        else:
            raise ValueError("事件须指定 staff 谱表编号")
    if type(staff) is not int or (part, staff) not in chosen:
        raise ValueError("事件所属谱表不在选区内")
    return part, staff


def _passage_note(document, part, measure, staff, voice, onset, rest=None):
    bar = document.parts[part][1][measure]
    matches = [note for note in bar.notes
               if not note.leader and not note.grace and note.staff == staff
               and note.voice == voice and note.onset == onset
               and (rest is None or (note.element.find("rest") is not None) == rest)]
    if not matches:
        kind = "休止" if rest else "音符"
        raise ValueError(f"小节索引 {measure} 谱表 {staff} 拍点 {onset} 找不到可写入的{kind}")
    return matches[0]


def _passage_rest(document, part, measure, staff):
    bar = document.parts[part][1][measure]
    rests = [note for note in bar.notes
             if not note.leader and not note.grace and note.staff == staff and note.onset == 0
             and note.element.find("rest") is not None]
    if len(rests) != 1:
        raise ValueError(f"小节索引 {measure} 谱表 {staff} 清除后没有唯一的整小节休止")
    return rests[0]


def _passage_span_point(document, chosen, first, last, point):
    if not isinstance(point, dict):
        raise ValueError("线条端点须为包含 measure/at 的对象")
    part, staff = _passage_staff(document, chosen, point)
    measure = _integer(point.get("measure"), "小节索引", first, last)
    onset = _number(point.get("at", point.get("onset", 0)), "端点拍点")
    voice = point.get("voice")
    if voice is not None:
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 32:
            raise ValueError("端点声部无效")
        voice = voice.strip()
    bar = document.parts[part][1][measure]
    candidates = [note for note in bar.notes
                  if not note.leader and not note.grace and note.staff == staff
                  and note.onset == onset and (voice is None or note.voice == voice)]
    if not candidates:
        raise ValueError(f"小节索引 {measure} 谱表 {staff} 拍点 {onset} 找不到线条端点")
    return candidates[0]


def _write_passage(document, command):
    from . import passages

    first, last, chosen = passages._rect(document, command.get("range"))
    raw_events = command.get("events", [])
    if not isinstance(raw_events, list) or len(raw_events) > 4096:
        raise ValueError("write-passage 的 events 须为不超过 4096 项的事件列表")
    raw_spans = command.get("spans", [])
    if not isinstance(raw_spans, list) or len(raw_spans) > 256:
        raise ValueError("write-passage 的 spans 须为不超过 256 项的线条列表")
    groups = {}
    for raw in raw_events:
        if not isinstance(raw, dict):
            raise ValueError("write-passage 的每个事件须为对象")
        part, staff = _passage_staff(document, chosen, raw)
        if "measure" not in raw or raw.get("measure") is None:
            raise ValueError("事件须指定 measure 小节索引")
        measure = _integer(raw.get("measure"), "小节索引", first, last)
        at = _number(raw.get("at", 0), "事件起点")
        if at < 0:
            raise ValueError("事件起点不能为负数")
        duration = _duration(raw.get("duration"))
        voice = raw.get("voice")
        if voice is not None:
            if isinstance(voice, (int, float)) and not isinstance(voice, bool):
                voice = str(voice)
            if not isinstance(voice, str) or not voice.strip() or len(voice) > 32:
                raise ValueError("事件声部无效")
            voice = voice.strip()
        rest = bool(raw.get("rest"))
        if rest and ("pitch" in raw or "chord" in raw or "step" in raw):
            raise ValueError("休止事件不能同时指定音高或和弦")
        if rest:
            pitch = None
            chords = []
        else:
            if "pitch" in raw:
                pitch = _passage_pitch(raw["pitch"])
            elif "step" in raw:
                pitch = _passage_pitch({key: raw[key] for key in ("step", "alter", "octave") if key in raw})
            else:
                raise ValueError("事件须提供 pitch 音高或 rest: true")
            chords = raw.get("chord", [])
            if not isinstance(chords, list) or len(chords) > 15:
                raise ValueError("和弦须为不超过 15 个音高的列表")
            chords = [_passage_pitch(value) for value in chords]
        stem = raw.get("stem")
        if stem is not None and stem not in ("up", "down"):
            raise ValueError("stem 须为 up、down 或省略")
        groups.setdefault((part, staff, measure), []).append({
            "raw": raw, "part": part, "staff": staff, "measure": measure,
            "at": at, "duration": duration, "voice": voice, "rest": rest,
            "pitch": pitch, "chords": chords, "stem": stem,
        })
    for (part, staff, measure), items in groups.items():
        bar = document.parts[part][1][measure]
        items.sort(key=lambda item: item["at"])
        cursor = Fraction()
        for item in items:
            if item["at"] != cursor:
                kind = "重叠" if item["at"] < cursor else "空缺"
                raise ValueError(f"小节索引 {measure} 谱表 {staff} 在拍点 {cursor} 处存在时值{kind}，事件须从 0 开始连续覆盖整小节")
            cursor += item["duration"]
        if cursor != bar.length:
            raise ValueError(f"小节索引 {measure} 谱表 {staff} 的事件合计 {cursor} 拍，与小节长度 {bar.length} 拍不一致，须完整覆盖整小节")
    passages.change_passage(document, {"type": "clear-passage", "range": command.get("range")})
    document.reindex()
    beams = set()
    for (part, staff, measure), items in sorted(groups.items()):
        voices = {item["voice"] for item in items if item["voice"] is not None}
        if len(voices) > 1:
            raise ValueError(f"小节索引 {measure} 谱表 {staff} 暂只支持单个声部，收到多个 voice")
        rest_note = _passage_rest(document, part, measure, staff)
        voice = next(iter(voices)) if voices else rest_note.voice
        if rest_note.voice != voice:
            document.edit(rest_note.measure)
            _child(rest_note.element, "voice", NOTE_ORDER).text = voice
            document.reindex()
        beams.add((part, measure, (staff, voice)))
        for item in items:
            raw = item["raw"]
            location = f"小节索引 {measure} 谱表 {staff} 拍点 {item['at']}"
            try:
                if item["rest"]:
                    try:
                        _written(item["duration"])
                        pieces = [item["duration"]]
                    except ValueError:
                        try:
                            pieces = _partition(item["duration"])
                        except ValueError as error:
                            raise ValueError("休止时值无法按音符时值安全拆分") from error
                    cursor = item["at"]
                    for piece in pieces:
                        target = _passage_note(document, part, measure, staff, voice, cursor, rest=True)
                        _rhythm(document, target, {"duration": piece})
                        document.reindex()
                        cursor += piece
                    continue
                target = _passage_note(document, part, measure, staff, voice, item["at"], rest=True)
                entry = {"duration": item["duration"], **item["pitch"]}
                for key in ("articulations", "marks", "dynamic", "text", "explicit"):
                    if key in raw:
                        entry[key] = raw[key]
                _input_pitch(document, target, entry)
                document.reindex()
                for chord_pitch in item["chords"]:
                    base = _passage_note(document, part, measure, staff, voice, item["at"], rest=False)
                    _input_pitch(document, base, {"chord": True, **chord_pitch})
                    document.reindex()
                if "lyric" in raw or "elision" in raw:
                    base = _passage_note(document, part, measure, staff, voice, item["at"], rest=False)
                    lyric = {"type": "lyric"}
                    for key in ("lyric", "verse", "syllabic", "extend", "elision"):
                        if key in raw:
                            lyric["text" if key == "lyric" else key] = raw[key]
                    _lyric_command(document, base, lyric)
                if item["stem"] is not None:
                    base = _passage_note(document, part, measure, staff, voice, item["at"], rest=False)
                    _stem(document, base, {"value": item["stem"]})
            except ValueError as error:
                raise ValueError(f"{location}：{error}") from error
    document.reindex()
    for raw_span in raw_spans:
        if not isinstance(raw_span, dict) or not isinstance(raw_span.get("mark"), str):
            raise ValueError("write-passage 的每个线条须为包含 mark、from、to 的对象")
        start = _passage_span_point(document, chosen, first, last, raw_span.get("from"))
        end = _passage_span_point(document, chosen, first, last, raw_span.get("to"))
        span = {key: value for key, value in raw_span.items() if key not in ("from", "to")}
        span.update({"type": "span", "id": start.id, "end": end.id})
        try:
            _span(document, start, span)
        except ValueError as error:
            raise ValueError(f"线条 {raw_span.get('mark')}：{error}") from error
    return beams


_COMMANDS = {
    "pitch": _pitch_command, "accidental": _pitch_command, "lyric": _lyric_command,
    "rhythm": _rhythm, "insert": _input_pitch, "mark": _mark, "span": _span,
    "tuplet": _tuplet, "attribute": _attribute, "barline": _barline, "voice": _voice,
    "measure": _measure_command, "clear-accidental": _clear_accidental,
    "respell": _respell, "stem": _stem, "accidental-style": _accidental_style,
}


def _selected_parts(commands):
    if any(
        not isinstance(item, dict) or item.get("type") in ("barline", "measure", "clear-passage", "paste-passage",
                                                              "write-passage", "instrument", "structure", "metadata",
                                                              "transpose_score", "transpose-score")
        or item.get("type") == "rebeam" and "range" in item
        or item.get("type") == "clear" and item.get("system")
        or item.get("type") == "attribute" and item.get("mark") in ("key", "time")
        or item.get("type") == "mark" and item.get("mark") == "tempo"
        for item in commands
    ):
        return None
    parts = set()
    for item in commands:
        values = [item.get(field) for field in ("id", "end", "source", "sourceEnd")]
        if isinstance(item.get("ids"), list):
            values.extend(item["ids"])
        for value in values:
            if isinstance(value, str):
                prefix = value.partition(":")[0]
                if prefix.isascii() and prefix.isdigit() and len(prefix) <= 6:
                    parts.add(int(prefix))
    return parts


def _apply(xml, command, use_selection=True, clipboard_xml=None):
    if not isinstance(command, dict):
        raise ValueError("编辑命令须为对象")
    action = command.get("type")
    if action in ("transpose_score", "transpose-score"):
        commands = [command]
    elif action == "transpose":
        ids = command.get("ids")
        if not isinstance(ids, list):
            raise ValueError("请先选定要移调的音符")
        commands = [{"type": "pitch", "id": id_, "delta": command.get("delta")} for id_ in ids]
    else:
        commands = command.get("commands") if action == "batch" else [command]
    if not isinstance(commands, list) or not 1 <= len(commands) <= 4096:
        raise ValueError("编辑批次须有 1–4096 个命令")
    document = Document(xml, selected=_selected_parts(commands) if use_selection else None)
    clipboard = Document(clipboard_xml, editable=False) if clipboard_xml is not None else None
    transpose = all(isinstance(item, dict) and item.get("type") == "pitch"
                    and "delta" in item and item.get("delta") == commands[0].get("delta")
                    and item.get("tie") != "detach" for item in commands)
    transposed = set()
    beams = set()
    missing_beams = set()
    for index, item in enumerate(commands):
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            raise ValueError("无效的编辑命令")
        action = item["type"]
        if transpose:
            note = document.note(item.get("id"))
            if note.id not in transposed:
                transposed.update(_pitch_command(document, note, item) or ())
        elif action in ("transpose_score", "transpose-score"):
            if len(commands) != 1:
                raise ValueError("整曲移调须作为一次独立编辑保存")
            _transpose_score(document, item)
        elif action == "metadata":
            from .header import edit_header

            if len(commands) != 1:
                raise ValueError("曲目信息须作为一次独立编辑保存")
            edit_header(document, item)
        elif action == "structure":
            from .commands import apply_structure

            apply_structure(document, item)
        elif action == "instrument":
            from ..score2audio.instruments import assign

            part_list = document.root.find("part-list")
            descriptor = next((node for node in part_list.findall("score-part") if node.get("id") == item.get("part")), None) if part_list is not None else None
            if descriptor is None or document.spans.get(part_list, (None, None))[1] is None:
                raise ValueError("找不到可编辑的谱表乐器")
            staff = item.get("staff")
            if staff is not None:
                target = next((pair for pair in document.parts if pair[0].get("id") == item.get("part")), None)
                if target is None or type(staff) is not int or not 1 <= staff <= _staff_count(*target):
                    raise ValueError("找不到可编辑的谱表乐器")
            document.changed.setdefault(part_list, ET.tostring(part_list, encoding="unicode"))
            assign(descriptor, item.get("program"), staff)
        elif action in ("rest", "delete"):
            note = document.note(item.get("id"))
            whole_chord = action == "rest" and bool(item.get("wholeChord"))
            if whole_chord:
                note = note.group
            beams.add((note.measure.part, note.measure.index, note.track))
            if item.get("duration") is not None:
                _rhythm(document, note, item)
                identifier = note.id
                document.reindex()
                note = document.note(identifier)
            _to_rest(document, note, whole_chord=whole_chord)
        elif action == "clear":
            first = document.note(item.get("id"))
            last = document.note(item.get("end", first.id))
            low, high = sorted((first.measure.index, last.measure.index))
            if item.get("bars"):
                groups = [note for _, bars in document.parts for bar in bars[low:high + 1] for note in bar.notes
                          if not note.leader and (item.get("system") or
                              (bar.part == first.measure.part and note.staff == first.staff))]
            elif "ids" in item:
                ids = item["ids"]
                if not isinstance(ids, list) or not ids or len(ids) > 10000:
                    raise ValueError("音符选区无效")
                groups = list({note.id: note for note in (document.note(id_).group for id_ in ids)}.values())
            else:
                groups = [note for note in first.measure.notes if not note.leader and note.track == first.track
                          and min(first.onset, last.onset) <= note.onset <= max(first.onset, last.onset)]
            for note in reversed(groups):
                beams.add((note.measure.part, note.measure.index, note.track))
                _to_rest(document, note, whole_chord=True)
        elif action in ("clear-passage", "paste-passage", "move-span"):
            from . import passages
            if action == "move-span":
                passages.move_span(document, item)
            else:
                passages.change_passage(document, item, clipboard)
        elif action == "write-passage":
            beams.update(_write_passage(document, item))
        elif action == "paste":
            target = document.note(item.get("id"))
            beams.update(_paste(document, target, item, clipboard))
        elif action == "rebeam":
            mode = item.get("mode", "reset")
            if mode not in ("reset", "fill"):
                raise ValueError("无效的符梁操作")
            (missing_beams if mode == "fill" else beams).update(_beam_selection(document, item))
        elif action in _COMMANDS:
            if action == "measure" and len(commands) > 1:
                raise ValueError("插入或删除小节须为单独的编辑命令")
            note = document.note(item.get("id"))
            if action in ("rhythm", "tuplet") or action == "insert" and not item.get("chord"):
                beams.add((note.measure.part, note.measure.index, note.track))
            _COMMANDS[action](document, note, item)
        else:
            raise ValueError(f"未知的编辑命令：{action}")
        changed_index = action in ("rest", "delete", "clear", "clear-passage", "paste-passage", "write-passage",
                                   "rhythm", "insert", "tuplet", "attribute", "voice", "paste", "respell",
                                   "stem", "accidental-style") or (
            action == "mark" and item.get("mark") == "grace"
        )
        if index + 1 < len(commands) and changed_index:
            document.reindex()
    if beams or missing_beams:
        document.reindex()
        for part, measure, track in sorted(beams):
            _rebeam(document, document.parts[part][1][measure], track)
        for part, measure, track in sorted(missing_beams - beams):
            _fill_beams(document, document.parts[part][1][measure], track)
    output = document.output()
    return output, document


def apply(xml: bytes, command: dict) -> bytes:
    return _apply(xml, command)[0]


def apply_with_index(xml: bytes, command: dict, prior_index: dict | None = None,
                     clipboard_xml: bytes | None = None) -> tuple[bytes, dict | None]:
    output, document = _apply(xml, command, use_selection=prior_index is not None,
                              clipboard_xml=clipboard_xml)
    if output == xml:
        return output, None
    if document.splices:
        return output, inspect(output)
    document.reindex()
    return output, _index(document, prior_index)


def _inherit_attributes(previous, first, unchanged_prefix=None):
    from ..score2audio.musicxml_timing import clef_schedule, inherit_clefs, timed_elements

    inherited = {}
    clefs = {}
    divisions = Fraction(1)
    unchanged = {}
    for index, bar in enumerate(previous):
        if index == unchanged_prefix:
            unchanged = {**inherited, **{("clef", str(staff)): clef for staff, clef in clefs.items()}}
        timing = list(timed_elements(bar, divisions))
        if timing:
            divisions = timing[-1][2]
        inherit_clefs(clefs, clef_schedule(timing))
        for attributes in bar.findall("attributes"):
            for entry in attributes:
                if entry.tag in ("divisions", "key", "time", "staves", "part-symbol", "instruments",
                                 "staff-details", "transpose"):
                    number = entry.get("number", "" if entry.tag in ("key", "time") else "1")
                    key = entry.tag, number
                    if entry.get("number") is None and entry.tag in ("key", "time"):
                        inherited = {item: node for item, node in inherited.items() if item[0] != entry.tag}
                    inherited[key] = entry
    inherited.update({("clef", str(staff)): clef for staff, clef in clefs.items()})
    if not inherited:
        return
    target = _attributes(first)
    explicit = {(entry.tag, entry.get("number", "" if entry.tag in ("key", "time") else "1"))
                for entry in target}
    general = {entry.tag for entry in target if entry.get("number") is None and entry.tag in ("key", "time")}
    def attributes_match(earlier, later):
        return earlier is not None and later is not None and (
            ET.canonicalize(ET.tostring(earlier), strip_text=True)
            == ET.canonicalize(ET.tostring(later), strip_text=True)
        )

    changed_maps = {key[0] for key in unchanged.keys() | inherited.keys()
                    if key[0] in ("key", "time") and not attributes_match(unchanged.get(key), inherited.get(key))}
    for key, entry in inherited.items():
        if key in explicit or key[0] in general:
            continue
        if key[0] not in changed_maps and attributes_match(unchanged.get(key), entry):
            continue
        _put(target, deepcopy(entry), ATTR_ORDER)
    if not len(target):
        first.remove(target)


def _inherit_spans(previous, first):
    active = {}
    for bar in previous:
        for direction in bar.findall("direction"):
            for contents in direction.findall("direction-type"):
                for marker in contents:
                    if marker.tag not in ("wedge", "pedal", "octave-shift"):
                        continue
                    edge = marker.get("type")
                    key = marker.tag, marker.get("number", "1"), direction.findtext("staff", "1")
                    if edge in ("stop", "discontinue"):
                        active.pop(key, None)
                    elif edge in ("start", "sostenuto", "resume", "crescendo", "diminuendo", "up", "down"):
                        active[key] = (direction, marker)
    if not active:
        return
    index = next((i for i, entry in enumerate(first)
                  if entry.tag in ("note", "backup", "forward", "direction")), len(first))
    for offset, (original, marker) in enumerate(active.values()):
        direction = ET.Element("direction", original.attrib)
        if marker.tag == "pedal":
            direction.set("data-pedal-resumed", "true")
        ET.SubElement(direction, "direction-type").append(deepcopy(marker))
        for tag in ("voice", "staff"):
            existing = original.find(tag)
            if existing is not None:
                direction.append(deepcopy(existing))
        first.insert(index + offset, direction)


def _separate_numbered_meter(measure):
    for attributes in [node for node in measure if node.tag == "attributes"]:
        grouped = set()
        extras = []
        for entry in list(attributes):
            if entry.tag not in ("key", "time"):
                continue
            if entry.tag in grouped:
                attributes.remove(entry)
                extras.append(entry)
            else:
                grouped.add(entry.tag)
        position = list(measure).index(attributes) + 1
        for offset, entry in enumerate(extras):
            extra = ET.Element("attributes")
            extra.append(entry)
            measure.insert(position + offset, extra)


def render_window(xml: bytes, start: int, count: int) -> bytes:
    try:
        root = _read_view(xml)
    except ValueError as original:
        from .importing import normalize_musicxml

        try:
            root = _read_view(normalize_musicxml(xml).xml)
        except ValueError:
            raise original
    start = _integer(start, "起始小节", 0, 100000)
    count = _integer(count, "显示小节数", 1, 128)
    for part_num, part in enumerate(root.findall("part")):
        measures = part.findall("measure")
        visible = measures[start:start + count]
        for bar in [*measures[:start], *measures[start + count:]]:
            part.remove(bar)
        if not visible:
            continue
        if start:
            _inherit_attributes(measures[:start], visible[0])
            _separate_numbered_meter(visible[0])
            _inherit_spans(measures[:start], visible[0])
        for index, bar in enumerate(visible, start):
            for ordinal, note in enumerate(bar.findall("note")):
                note.set("data-musesheet-id", f"{part_num}:{index}:{ordinal}")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
