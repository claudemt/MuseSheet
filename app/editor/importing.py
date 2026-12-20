from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import re
from xml.etree import ElementTree as ET

from .musicxml_source import (
    ALTER_ORDER, BEAM_VALUES, CLEF_SIGNS, DIRECTION_ORDER, LYRIC_SYLLABIC, MAX_XML_BYTES,
    MEASURE_ORDER, NOTE_ORDER, NOTE_TYPES, STEP_PC, TYPE_ALIASES, ACCIDENTAL_ALIASES,
    ImportError, _find_tag, _findall_tag, _first, _format_number, _normalize_root, _parse_xml_bytes,
    _read_archive, _text, _to_float, _to_fraction, _to_int,
)


@dataclass(frozen=True)
class ImportedScore:
    xml: bytes
    title: str
    composer: str


def _clean_attributes(attributes: ET.Element):
    for element in list(attributes):
        if not isinstance(element.tag, str):
            attributes.remove(element)
            continue
        tag = element.tag
        if tag == "divisions":
            value = _to_fraction(element.text)
            if value is None or value <= 0:
                attributes.remove(element)
            else:
                element.text = _format_number(value)
        elif tag == "key":
            number = _to_int(element.get("number"), None, 0, 16)
            if number is None:
                element.attrib.pop("number", None)
            else:
                element.set("number", str(number))
            fifths = _find_tag(element, "fifths")
            if fifths is None:
                element.insert(0, ET.Element("fifths"))
                fifths = element[0]
            fifths.text = str(_to_int(fifths.text, 0, -7, 7))
        elif tag == "time":
            for beats in _findall_tag(element, "beats"):
                text = (beats.text or "").strip()
                if not text or any(part.strip() and _to_int(part, None) is None for part in text.split("+")):
                    beats.text = "4"
                elif _to_int(text, None, 1) is None:
                    total = sum(_to_int(part, 0, 1) for part in text.split("+") if part.strip())
                    beats.text = str(max(1, total))
            for beat_type in _findall_tag(element, "beat-type"):
                value = _to_int(beat_type.text, None)
                beat_type.text = str(value) if value in (1, 2, 4, 8, 16, 32, 64) else "4"
            if _find_tag(element, "beats") is None and _find_tag(element, "senza-misura") is None:
                ET.SubElement(element, "beats").text = "4"
            if _find_tag(element, "beat-type") is None and _find_tag(element, "senza-misura") is None:
                ET.SubElement(element, "beat-type").text = "4"
        elif tag == "staves":
            value = _to_int(element.text, None, 1, 16)
            if value is None:
                attributes.remove(element)
            else:
                element.text = str(value)
        elif tag == "clef":
            number = _to_int(element.get("number"), None, 1, 16)
            if number is None:
                element.attrib.pop("number", None)
            else:
                element.set("number", str(number))
            sign = _find_tag(element, "sign")
            if sign is None:
                sign = ET.Element("sign")
                element.insert(0, sign)
            key = (sign.text or "").strip().lower()
            normalized = CLEF_SIGNS.get(key)
            if normalized is None:
                normalized = key.upper() if key in {"g", "f", "c"} else "G"
            sign.text = normalized
            line = _find_tag(element, "line")
            default_line = {"G": "2", "F": "4", "C": "3"}.get(normalized)
            if normalized in {"G", "F", "C"}:
                value = _to_int(line.text if line is not None else None, int(default_line), 1, 5)
                if line is None:
                    line = ET.Element("line")
                    sign_index = list(element).index(sign)
                    element.insert(sign_index + 1, line)
                line.text = str(value)
            elif line is not None:
                element.remove(line)
            octave = _find_tag(element, "clef-octave-change")
            if octave is not None:
                value = _to_int(octave.text, 0, -3, 3)
                if value == 0:
                    element.remove(octave)
                else:
                    octave.text = str(value)
            order = {"sign": 0, "line": 1, "clef-octave-change": 2}
            _sort_children(element, order)
        elif tag in ("staff-details",):
            for lines in _findall_tag(element, "staff-lines"):
                lines.text = str(_to_int(lines.text, 5, 1, 20))
            for lines in _findall_tag(element, "staff-size"):
                value = _to_float(lines.text)
                if value is None or value <= 0:
                    element.remove(lines)
                else:
                    lines.text = _format_number(value)
    _sort_children(attributes, {name: index for index, name in enumerate(ALTER_ORDER)})


def _clean_direction(direction: ET.Element):
    for group in _findall_tag(direction, "direction-type"):
        for element in list(group):
            if not isinstance(element.tag, str):
                group.remove(element)
                continue
            if element.tag == "metronome":
                minute = _find_tag(element, "per-minute")
                value = _to_float(minute.text if minute is not None else None)
                if value is None or value <= 0:
                    group.remove(element)
                    continue
                if minute is None:
                    minute = ET.SubElement(element, "per-minute")
                minute.text = _format_number(min(value, 1000))
                unit = _find_tag(element, "beat-unit")
                if unit is None:
                    unit = ET.Element("beat-unit")
                    unit.text = "quarter"
                    element.insert(0, unit)
                normalized = TYPE_ALIASES.get((unit.text or "").strip().lower())
                if normalized is None or normalized not in {"whole", "half", "quarter", "eighth", "16th",
                                                            "32nd", "64th", "128th", "256th", "512th",
                                                            "1024th", "breve", "long", "maxima"}:
                    normalized = "quarter"
                unit.text = normalized
                dots = _findall_tag(element, "beat-unit-dot")
                for extra in dots[3:]:
                    element.remove(extra)
            elif element.tag == "words":
                if element.text is not None and not element.text.strip():
                    group.remove(element)
        if not len(group):
            direction.remove(group)
    offset = _find_tag(direction, "offset")
    if offset is not None:
        value = _to_float(offset.text)
        if value is None:
            direction.remove(offset)
        elif _to_int(offset.text, None) is not None:
            offset.text = str(_to_int(offset.text, 0))
        else:
            offset.text = _format_number(value)
    sound = _find_tag(direction, "sound")
    if sound is not None and "tempo" in sound.attrib:
        value = _to_float(sound.get("tempo"))
        if value is None or value <= 0:
            sound.attrib.pop("tempo", None)
        else:
            sound.set("tempo", _format_number(min(value, 1000)))
    if not _findall_tag(direction, "direction-type") and sound is None:
        return False
    _sort_children(direction, {name: index for index, name in enumerate(DIRECTION_ORDER)})
    return True


def _sort_children(element: ET.Element, order: dict[str, int]):
    indexed = list(enumerate(list(element)))
    known = [(order.get(child.tag, 10_000 + position), position, child) for position, child in indexed]
    before = [child.tag if isinstance(child.tag, str) else "" for _, _, child in known]
    known.sort(key=lambda item: (item[0], item[1]))
    after = [child.tag if isinstance(child.tag, str) else "" for _, _, child in known]
    if before == after:
        return
    for child in list(element):
        element.remove(child)
    for _, _, child in known:
        element.append(child)


def _type_for_length(quarter: Fraction):
    best = None
    for name, base in NOTE_TYPES:
        for dots in range(4):
            factor = Fraction(2) - Fraction(1, 2 ** dots)
            length = base * factor
            if length == quarter:
                return name, dots
            if best is None:
                diff = abs(float(length - quarter))
                best = (diff, name, dots)
    if best and best[0] <= 1e-6:
        return best[1], best[2]
    return None, 0


def _note_length(divisions: Fraction, type_name: str, dots: int, actual: int = 1, normal: int = 1):
    base = dict(NOTE_TYPES).get(type_name)
    if base is None:
        return None
    factor = Fraction(2) - Fraction(1, 2 ** dots)
    return base * factor * divisions * Fraction(normal, actual)


def _clean_note(note: ET.Element, divisions: Fraction, previous_leader_ok: bool,
                measure_duration_quarters: Fraction):
    changed_to_rest = False
    if _find_tag(note, "pitch") is not None:
        pitch = _find_tag(note, "pitch")
        step = _find_tag(pitch, "step")
        step_text = (step.text or "").strip().upper() if step is not None else ""
        if step is None or step_text not in STEP_PC:
            note.remove(pitch)
            changed_to_rest = True
        else:
            step.text = step_text
            alter = _find_tag(pitch, "alter")
            if alter is not None:
                value = _to_float(alter.text)
                if value is None:
                    pitch.remove(alter)
                else:
                    alter.text = _format_number(Fraction(str(value)))
            octave = _find_tag(pitch, "octave")
            if octave is None:
                octave = ET.SubElement(pitch, "octave")
            octave.text = str(_to_int(octave.text, 4, -1, 10))
            _sort_children(pitch, {"step": 0, "alter": 1, "octave": 2})
    unpitched = _find_tag(note, "unpitched")
    if unpitched is not None:
        if _find_tag(note, "pitch") is not None:
            note.remove(unpitched)
            unpitched = None
        else:
            display_step = _find_tag(unpitched, "display-step")
            display_octave = _find_tag(unpitched, "display-octave")
            if display_step is None:
                display_step = ET.SubElement(unpitched, "display-step")
            display_step.text = (display_step.text or "E").strip().upper()[:1]
            if display_step.text not in STEP_PC:
                display_step.text = "E"
            if display_octave is None:
                display_octave = ET.SubElement(unpitched, "display-octave")
            display_octave.text = str(_to_int(display_octave.text, 4, 0, 9))
            _sort_children(unpitched, {"display-step": 0, "display-octave": 1})
    rest = _find_tag(note, "rest")
    if rest is not None and (_find_tag(note, "pitch") is not None or unpitched is not None):
        note.remove(rest)
        rest = None
    if _find_tag(note, "pitch") is None and unpitched is None and rest is None:
        rest = ET.Element("rest")
        insert_at = 0
        for index, child in enumerate(list(note)):
            if isinstance(child.tag, str) and child.tag in ("grace", "cue", "chord"):
                insert_at = index + 1
        note.insert(insert_at, rest)
        changed_to_rest = True
    if rest is not None:
        if rest.get("measure") not in (None, "yes"):
            rest.attrib.pop("measure", None)
        rest.text = None
    chord = _find_tag(note, "chord") is not None
    if chord and not previous_leader_ok:
        chord_el = _find_tag(note, "chord")
        if chord_el is not None:
            note.remove(chord_el)
        chord = False
    if chord and rest is not None:
        chord_el = _find_tag(note, "chord")
        if chord_el is not None:
            note.remove(chord_el)
    grace = _find_tag(note, "grace") is not None
    duration_el = _find_tag(note, "duration")
    if grace:
        if duration_el is not None:
            note.remove(duration_el)
    else:
        duration_text = (duration_el.text or "").strip() if duration_el is not None else ""
        value = _to_fraction(duration_text)
        if value is None or value < 0:
            value = None
            if duration_el is not None:
                note.remove(duration_el)
                duration_el = None
            duration_el = ET.SubElement(note, "duration")
            duration_el.text = "0"
            value = Fraction(0)
        else:
            duration_el.text = _format_number(value)
    tm = _find_tag(note, "time-modification")
    actual = normal = None
    if tm is not None:
        actual = _to_int(_text(tm, "actual-notes"), None, 1, 64)
        normal = _to_int(_text(tm, "normal-notes"), None, 1, 64)
        if actual is None or normal is None:
            note.remove(tm)
            tm = None
            actual = normal = None
        else:
            _find_or_create(tm, "actual-notes", 0).text = str(actual)
            _find_or_create(tm, "normal-notes", 1).text = str(normal)
    type_el = _find_tag(note, "type")
    type_name = None
    if type_el is not None:
        type_name = TYPE_ALIASES.get((type_el.text or "").strip().lower())
        if type_name is None:
            note.remove(type_el)
            type_el = None
        else:
            type_el.text = type_name
    dots_elements = _findall_tag(note, "dot")
    for extra in dots_elements[3:]:
        note.remove(extra)
    if not grace and type_el is None:
        duration_value = _to_fraction(duration_el.text if duration_el is not None else None, Fraction(0))
        tm = _find_tag(note, "time-modification")
        actual = _to_int(_text(tm, "actual-notes"), 1, 1, 64) if tm is not None else 1
        normal = _to_int(_text(tm, "normal-notes"), 1, 1, 64) if tm is not None else 1
        if divisions > 0 and duration_value > 0:
            written = duration_value / divisions * Fraction(actual, normal)
            inferred, inferred_dots = _type_for_length(written)
            if inferred is None:
                nearest = min(NOTE_TYPES, key=lambda item: abs(float(item[1] - written)))
                inferred, inferred_dots = nearest[0], 0
            type_el = ET.Element("type")
            type_el.text = inferred
            type_name = inferred
            if inferred_dots:
                existing = _findall_tag(note, "dot")
                for _ in range(max(0, inferred_dots - len(existing))):
                    note.append(ET.Element("dot"))
        else:
            type_name = "quarter"
            type_el = ET.Element("type")
            type_el.text = type_name
    elif grace and type_el is None:
        type_name = "eighth"
        type_el = ET.Element("type")
        type_el.text = type_name
    if type_el is not None and type_el not in list(note):
        note.append(type_el)
    if not grace and type_el is not None:
        duration_el = _find_tag(note, "duration")
        current_duration = _to_fraction(duration_el.text if duration_el is not None else None, Fraction(0))
        if current_duration <= 0 and divisions > 0:
            tm = _find_tag(note, "time-modification")
            actual = _to_int(_text(tm, "actual-notes"), 1, 1, 64) if tm is not None else 1
            normal = _to_int(_text(tm, "normal-notes"), 1, 1, 64) if tm is not None else 1
            computed = _note_length(divisions, type_name or "quarter", min(len(_findall_tag(note, "dot")), 3),
                                    actual, normal)
            if computed and computed > 0:
                if duration_el is None:
                    duration_el = ET.SubElement(note, "duration")
                duration_el.text = _format_number(computed)
    if _find_tag(note, "rest") is not None and _find_tag(note, "rest").get("measure") == "yes":
        if duration_el is not None:
            current_duration = _to_fraction(duration_el.text, Fraction(0))
            full = measure_duration_quarters * divisions
            if current_duration <= 0 and full > 0:
                duration_el.text = _format_number(full)
    voice = _find_tag(note, "voice")
    if voice is None:
        voice = ET.Element("voice")
        voice.text = "1"
        note.append(voice)
    elif not (voice.text or "").strip():
        voice.text = "1"
    else:
        voice.text = (voice.text or "").strip()
    staff = _find_tag(note, "staff")
    if staff is not None:
        staff.text = str(_to_int(staff.text, 1, 1, 16))
    stem = _find_tag(note, "stem")
    if stem is not None:
        value = (stem.text or "").strip().lower()
        if value not in {"up", "down", "none"}:
            note.remove(stem)
        else:
            stem.text = value
    beams = _findall_tag(note, "beam")
    for beam in beams:
        value = " ".join((beam.text or "").lower().split())
        if value == "hook":
            value = "forward hook" if beam.get("number", "1") in {"1"} else value
        if value not in BEAM_VALUES:
            note.remove(beam)
            continue
        beam.text = value
        number = _to_int(beam.get("number"), 1, 1, 8)
        beam.set("number", str(number))
    beams = [beam for beam in _findall_tag(note, "beam") if beam in list(note)]
    beams.sort(key=lambda beam: _to_int(beam.get("number"), 1, 1, 8))
    for beam in beams:
        note.remove(beam)
    accidental = _find_tag(note, "accidental")
    if accidental is not None:
        value = ACCIDENTAL_ALIASES.get((accidental.text or "").strip().lower())
        if value is None:
            note.remove(accidental)
        else:
            accidental.text = value
            for attr in ("cautionary", "editorial", "parentheses"):
                if attr in accidental.attrib and accidental.get(attr) not in ("yes", "no"):
                    accidental.attrib.pop(attr, None)
    for tie in _findall_tag(note, "tie"):
        if tie.get("type") not in ("start", "stop", "continue"):
            note.remove(tie)
    for notations in _findall_tag(note, "notations"):
        for tied in _findall_tag(notations, "tied"):
            if tied.get("type") not in ("start", "stop", "continue"):
                notations.remove(tied)
            else:
                number = _to_int(tied.get("number"), None, 1, 16)
                if number is not None:
                    tied.set("number", str(number))
        for slur in _findall_tag(notations, "slur"):
            if slur.get("type") not in ("start", "stop", "continue"):
                notations.remove(slur)
                continue
            number = _to_int(slur.get("number"), None, 1, 16)
            if number is not None:
                slur.set("number", str(number))
        if not len(notations):
            note.remove(notations)
    for lyric in list(_findall_tag(note, "lyric")):
        number = (lyric.get("number") or "1").strip() or "1"
        lyric.set("number", number)
        texts = _findall_tag(lyric, "text")
        has_content = any((text.text or "").strip() for text in texts)
        extend = _find_tag(lyric, "extend")
        if not has_content and extend is None:
            note.remove(lyric)
            continue
        if extend is not None:
            kind = (extend.get("type") or "").strip()
            if kind and kind not in ("start", "continue", "stop"):
                extend.attrib.pop("type", None)
        for syllabic in _findall_tag(lyric, "syllabic"):
            value = (syllabic.text or "").strip().lower()
            if value not in LYRIC_SYLLABIC:
                lyric.remove(syllabic)
            else:
                syllabic.text = value
        _sort_children(lyric, {"syllabic": 0, "text": 1, "elision": 2, "extend": 3,
                               "footnote": 4, "level": 5, "end-line": 6, "end-paragraph": 7})
    _sort_children(note, {name: index for index, name in enumerate(NOTE_ORDER)})
    return not changed_to_rest


def _find_or_create(parent: ET.Element, tag: str, position: int | None = None):
    child = _find_tag(parent, tag)
    if child is None:
        child = ET.Element(tag)
        if position is not None and 0 <= position <= len(parent):
            parent.insert(position, child)
        else:
            parent.append(child)
    return child


def _measure_quarters(measure: ET.Element, inherited_time: tuple[str, str]):
    beats, beat_type = inherited_time
    total = Fraction(0)
    for part in beats.split("+"):
        try:
            total += Fraction(part.strip() or "4")
        except (ValueError, ZeroDivisionError):
            total += Fraction(4)
    try:
        beat_value = Fraction(beat_type)
    except (ValueError, ZeroDivisionError):
        beat_value = Fraction(4)
    if beat_value <= 0:
        beat_value = Fraction(4)
    return total * Fraction(4) / beat_value


def _read_time_signature(attributes: ET.Element | None, current: tuple[str, str]):
    if attributes is None:
        return current
    time = _find_tag(attributes, "time")
    if time is None or _find_tag(time, "senza-misura") is not None:
        return current
    beats = _text(time, "beats", current[0]).strip() or current[0]
    beat_type = _text(time, "beat-type", current[1]).strip() or current[1]
    return beats, beat_type


def _ensure_part_attributes(part: ET.Element):
    measures = [child for child in part if isinstance(child.tag, str) and child.tag == "measure"]
    if not measures:
        return
    first = measures[0]
    attributes = _first(first, "attributes")
    if attributes is None:
        attributes = ET.Element("attributes")
        insert_at = 0
        while insert_at < len(first) and isinstance(first[insert_at].tag, str) and first[insert_at].tag == "print":
            insert_at += 1
        first.insert(insert_at, attributes)
    else:
        _clean_attributes(attributes)
    if _find_tag(attributes, "divisions") is None:
        divisions = None
        for measure in measures[1:]:
            for candidate in _findall_tag(measure, "attributes"):
                element = _find_tag(candidate, "divisions")
                value = _to_fraction(element.text if element is not None else None)
                if value is not None and value > 0:
                    divisions = value
                    break
            if divisions is not None:
                break
        element = ET.Element("divisions")
        element.text = _format_number(divisions or Fraction(1))
        attributes.insert(0, element)
    if _find_tag(attributes, "key") is None:
        key = ET.Element("key")
        ET.SubElement(key, "fifths").text = "0"
        attributes.append(key)
    if _find_tag(attributes, "time") is None:
        time = ET.Element("time")
        ET.SubElement(time, "beats").text = "4"
        ET.SubElement(time, "beat-type").text = "4"
        attributes.append(time)
    staves_value = _to_int(_text(attributes, "staves"), 1, 1, 16) or 1
    for measure in measures[1:]:
        for candidate in _findall_tag(measure, "attributes"):
            staves_value = max(staves_value, _to_int(_text(candidate, "staves"), 1, 1, 16) or 1)
    for measure in measures:
        for note in _findall_tag(measure, "note"):
            staff = _to_int(_text(note, "staff"), 1, 1, 16) or 1
            staves_value = max(staves_value, staff)
    clefs = _findall_tag(attributes, "clef")
    if not clefs:
        clef = ET.SubElement(attributes, "clef")
        if staves_value > 1:
            clef.set("number", "1")
        ET.SubElement(clef, "sign").text = "G"
        ET.SubElement(clef, "line").text = "2"
        clefs = [clef]
    named_clefs = {_to_int(clef.get("number"), 1, 1, 16) for clef in clefs}
    if staves_value > 1:
        if len(clefs) == 1 and clefs[0].get("number") is None:
            clefs[0].set("number", "1")
            named_clefs = {1}
        for staff_number in range(1, staves_value + 1):
            if staff_number not in named_clefs:
                clef = ET.Element("clef", number=str(staff_number))
                if staff_number == 1:
                    ET.SubElement(clef, "sign").text = "G"
                    ET.SubElement(clef, "line").text = "2"
                elif staff_number == 2:
                    ET.SubElement(clef, "sign").text = "F"
                    ET.SubElement(clef, "line").text = "4"
                else:
                    ET.SubElement(clef, "sign").text = "G"
                    ET.SubElement(clef, "line").text = "2"
                attributes.append(clef)
    _clean_attributes(attributes)
    _sort_children(attributes, {name: index for index, name in enumerate(ALTER_ORDER)})


def _clean_part(part: ET.Element):
    measures = [child for child in part if isinstance(child.tag, str) and child.tag == "measure"]
    _ensure_part_attributes(part)
    divisions = Fraction(1)
    time_signature = ("4", "4")
    for index, measure in enumerate(measures):
        number = (measure.get("number") or "").strip()
        if not number:
            measure.set("number", str(index + 1))
        for candidate in _findall_tag(measure, "attributes"):
            _clean_attributes(candidate)
            division_element = _find_tag(candidate, "divisions")
            value = _to_fraction(division_element.text if division_element is not None else None)
            if value is not None and value > 0:
                divisions = value
            time_signature = _read_time_signature(candidate, time_signature)
        measure_quarters = _measure_quarters(measure, time_signature)
        for candidate in list(_findall_tag(measure, "attributes")):
            if not [child for child in candidate if isinstance(child.tag, str)]:
                measure.remove(candidate)
        previous_leader_ok = False
        for child in list(measure):
            if not isinstance(child.tag, str):
                measure.remove(child)
                continue
            tag = child.tag
            if tag == "backup" or tag == "forward":
                duration = _find_tag(child, "duration")
                value = _to_fraction(duration.text if duration is not None else None, Fraction(0))
                if value is None or value < 0:
                    value = Fraction(0)
                if duration is None:
                    duration = ET.SubElement(child, "duration")
                duration.text = _format_number(value)
                previous_leader_ok = False
            elif tag == "note":
                is_grace = _find_tag(child, "grace") is not None
                is_chord = _find_tag(child, "chord") is not None
                _clean_note(child, divisions, previous_leader_ok, measure_quarters)
                if not is_chord:
                    is_rest = _find_tag(child, "rest") is not None
                    previous_leader_ok = (not is_rest) or is_grace
            elif tag == "direction":
                if not _clean_direction(child):
                    measure.remove(child)
            elif tag == "barline":
                for repeat in _findall_tag(child, "repeat"):
                    direction = (repeat.get("direction") or "").strip().lower()
                    if direction not in ("forward", "backward"):
                        child.remove(repeat)
            elif tag not in ("attributes", "print", "barline", "grouping", "sound", "listening", "harmony",
                             "figured-bass", "link", "bookmark"):
                pass
        if not _findall_tag(measure, "note"):
            full = measure_quarters * divisions
            if full <= 0:
                full = Fraction(4) * divisions
            rest_note = ET.Element("note")
            rest = ET.SubElement(rest_note, "rest")
            rest.set("measure", "yes")
            ET.SubElement(rest_note, "duration").text = _format_number(full)
            ET.SubElement(rest_note, "voice").text = "1"
            ET.SubElement(rest_note, "type").text = "whole"
            insert_at = len(measure)
            for position, child in enumerate(list(measure)):
                if isinstance(child.tag, str) and child.tag in ("barline",):
                    insert_at = position
                    break
            measure.insert(insert_at, rest_note)
        _sort_children(measure, {name: index for index, name in enumerate(MEASURE_ORDER)})


def _normalize_part_list(root: ET.Element, parts: list[ET.Element]):
    part_list = _first(root, "part-list")
    if part_list is None:
        part_list = ET.Element("part-list")
        insert_at = 0
        for index, child in enumerate(list(root)):
            if isinstance(child.tag, str) and child.tag == "part":
                insert_at = index
                break
        else:
            insert_at = len(root)
        root.insert(insert_at, part_list)
    existing = {}
    for descriptor in _findall_tag(part_list, "score-part"):
        identifier = (descriptor.get("id") or "").strip()
        if identifier and identifier not in existing:
            existing[identifier] = descriptor
    needed = [(part.get("id") or "").strip() for part in parts]
    valid_existing = len(existing) == len(_findall_tag(part_list, "score-part")) and \
        all(identifier in existing for identifier in needed) and len(set(needed)) == len(needed)
    rebuilt = []
    for position, identifier in enumerate(needed):
        descriptor = existing.get(identifier)
        if descriptor is None:
            descriptor = ET.Element("score-part", id=identifier)
            ET.SubElement(descriptor, "part-name").text = identifier or f"Part {position + 1}"
        else:
            descriptor = deepcopy(descriptor)
            descriptor.set("id", identifier)
            name = _find_tag(descriptor, "part-name")
            if name is None:
                name = ET.Element("part-name")
                name.text = identifier or f"Part {position + 1}"
                insert_at = 0
                for index, child in enumerate(list(descriptor)):
                    if isinstance(child.tag, str) and child.tag in ("part-link",):
                        insert_at = index + 1
                descriptor.insert(insert_at, name)
        rebuilt.append(descriptor)
    if not valid_existing:
        part_list[:] = rebuilt
    else:
        for descriptor in _findall_tag(part_list, "score-part"):
            name = _find_tag(descriptor, "part-name")
            if name is None:
                name = ET.Element("part-name")
                name.text = descriptor.get("id", "")
                descriptor.insert(0, name)


def _normalize_parts(root: ET.Element):
    parts = [child for child in root if isinstance(child.tag, str) and child.tag == "part"]
    if not parts:
        raise ImportError("乐谱中没有可显示的声部。")
    used = set()
    for index, part in enumerate(parts):
        identifier = (part.get("id") or "").strip()
        if not identifier or identifier in used:
            candidate = f"P{index + 1}"
            while candidate in used:
                candidate += "_"
            identifier = candidate
        used.add(identifier)
        part.set("id", identifier)
    for part in list(parts):
        if not _findall_tag(part, "measure"):
            root.remove(part)
            parts.remove(part)
    if not parts:
        raise ImportError("乐谱中没有可显示的小节。")
    for part in parts:
        _clean_part(part)
    _normalize_part_list(root, parts)
    header_order = ["work", "movement-number", "movement-title", "identification", "defaults",
                    "credit", "part-list", "part"]
    order = {name: index for index, name in enumerate(header_order)}
    known = [child for child in root if isinstance(child.tag, str)]
    header = [child for child in known if child.tag != "part"]
    header.sort(key=lambda child: order.get(child.tag, 6))
    for child in list(root):
        root.remove(child)
    for child in header:
        root.append(child)
    for child in known:
        if child.tag == "part":
            root.append(child)
    return parts


def _catalog_title(root: ET.Element):
    work = _find_tag(root, "work")
    title = _text(work, "work-title", "").strip()
    if title:
        return title
    movement = _text(root, "movement-title", "").strip()
    if movement:
        return movement.splitlines()[0].strip()
    return ""


def _catalog_composer(root: ET.Element):
    identification = _find_tag(root, "identification")
    for creator in _findall_tag(identification, "creator"):
        if (creator.get("type") or "").strip().lower() == "composer":
            return " ".join((creator.text or "").split())
    return ""


def _serialize(root: ET.Element) -> bytes:
    body = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    head = b'<?xml version="1.0" encoding="UTF-8"?>\n'
    result = head + body
    if len(result) > MAX_XML_BYTES:
        raise ImportError("整理后的 MusicXML 过大，无法导入。")
    return result


def normalize_musicxml(data: bytes, filename: str = "") -> ImportedScore:
    if not isinstance(data, (bytes, bytearray)):
        raise ImportError("缺少 MusicXML 数据。")
    raw = bytes(data)
    if not raw.strip():
        raise ImportError("乐谱文件为空。")
    if raw.startswith(b"PK\x03\x04") or raw.startswith(b"PK\x05\x06"):
        raw = _read_archive(raw)
    root = _parse_xml_bytes(raw)
    root = _normalize_root(root)
    _normalize_parts(root)
    title = _catalog_title(root)
    if not title:
        fallback = _filename_title(filename)
        work = _find_tag(root, "work")
        if work is None:
            work = ET.Element("work")
            root.insert(0, work)
        if _find_tag(work, "work-title") is None:
            ET.SubElement(work, "work-title").text = fallback or "导入乐谱"
        title = fallback or "导入乐谱"
    xml = _serialize(root)
    return ImportedScore(xml=xml, title=title, composer=_catalog_composer(root))


def _filename_title(filename: str):
    if not filename:
        return ""
    name = re.split(r"[\\/]", str(filename))[-1]
    name = re.sub(r"(?i)\.(musicxml|mxl|xml)$", "", name)
    name = name.strip(" .\t")
    return name or ""


def safe_song_name(title: str = "", filename: str = "", fallback: str = "导入乐谱"):
    source = (title or "").strip() or _filename_title(filename) or fallback
    source = source.replace("\u3000", " ")
    source = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*]", " ", source)
    source = " ".join(source.split()).strip(" .")
    if not source:
        source = fallback
    if len(source) > 80:
        source = source[:80].rstrip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", source):
        source = "_" + source
    if not source or source.startswith("."):
        source = "_" + source.lstrip(".")
    return source or fallback


def unique_song_name(content_dir, title: str = "", filename: str = "", fallback: str = "导入乐谱"):
    base = safe_song_name(title, filename, fallback)
    candidate = base
    counter = 2
    root = content_dir
    while True:
        path = root / candidate
        if not path.exists() and not path.is_symlink():
            return candidate
        candidate = f"{base} ({counter})"
        counter += 1
        if counter > 9999:
            raise ImportError("无法为导入的乐谱分配曲目名称。")


def requires_normalization(xml: bytes) -> bool:
    if b"xmlns" in xml[:4096]:
        return True
    if b"score-timewise" in xml[:4096]:
        return True
    for marker in (b"<part-list", b"<divisions", b"<clef", b"<time", b"<key"):
        if marker not in xml:
            return True
    return False