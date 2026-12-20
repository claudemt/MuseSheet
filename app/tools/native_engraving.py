from __future__ import annotations

from collections import Counter, defaultdict
from fractions import Fraction
import html
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

from app.storage import sha_file

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
MS3 = os.path.join(ROOT, "runtime", "assets", "bin", "MuseScore3_Portable", "bin", "MuseScore3.exe")
MS3_APPDATA = os.path.join(ROOT, "runtime", "assets", "bin", "ms3_appdata")
MS3_STYLE = os.path.join(ROOT, "runtime", "assets", "musescore_style.mss")


def _ms3_unshift_ottava_voices(root, scopes):
    from app.score2audio.musicxml_timing import timed_elements

    by_part = defaultdict(lambda: defaultdict(set))
    for part_id, first_bar, staff, number, voice in scopes:
        by_part[part_id][str(first_bar), str(staff), str(number)].add(str(voice))
    shifted = 0
    for part in root.findall("part"):
        pending = by_part.pop(part.get("id"), {})
        if not pending:
            continue
        active = {}
        divisions = Fraction(1)
        for measure in part.findall("measure"):
            events = []
            for element, at, divisions in timed_elements(measure, divisions):
                staff = element.findtext("staff", "1")
                if element.tag == "direction":
                    at += Fraction(element.findtext("offset") or 0) / divisions
                    for line in element.findall("direction-type/octave-shift"):
                        events.append((at, 0, staff, line))
                elif element.tag == "note" and element.find("pitch/octave") is not None:
                    events.append((at, 1, staff, element))
            for _, _, staff, element in sorted(events, key=lambda item: item[:2]):
                if element.tag == "octave-shift":
                    key = staff, element.get("number", "1")
                    kind = element.get("type")
                    if kind == "stop":
                        active.pop(key, None)
                    elif kind in ("up", "down"):
                        selected = pending.pop((measure.get("number"), *key), None)
                        if selected:
                            octaves = (int(element.get("size", "8")) - 1) // 7
                            active[key] = (selected, octaves if kind == "down" else -octaves)
                    continue
                voice = element.findtext("voice", "1")
                for (line_staff, _), (voices, octaves) in active.items():
                    if staff == line_staff and voice in voices:
                        pitch = element.find("pitch/octave")
                        pitch.text = str(int(pitch.text) + octaves)
                        shifted += 1
        if pending or active:
            raise ValueError(f"{part.get('id')} 的八度线补偿配置找不到完整的起止记号")
    if by_part:
        raise ValueError(f"八度线补偿找不到声部：{sorted(by_part)}")
    return shifted


def _share_chord_articulations(measure):
    marks = set()
    duplicates = 0
    for note in measure.findall("note"):
        if note.find("chord") is None:
            marks.clear()
        if note.get("print-object") == "no":
            continue
        lane = (note.findtext("staff") or "1", note.findtext("voice") or "1")
        for notation in note.findall("notations"):
            if notation.get("print-object") == "no":
                continue
            for articulations in notation.findall("articulations"):
                previous_count = len(articulations)
                for mark in list(articulations):
                    if mark.tag not in ("accent", "staccato"):
                        continue
                    key = (lane, mark.tag, tuple(sorted(mark.attrib.items())))
                    if key in marks:
                        articulations.remove(mark)
                        duplicates += 1
                    else:
                        marks.add(key)
                if previous_count and not len(articulations):
                    notation.remove(articulations)
            if not len(notation):
                note.remove(notation)
    return duplicates


def _ms3_display_copy(xml_path, tmp_path, ottava_unshifted_voices=()):
    from app.tools.normalize_layout import apply_layout
    from app.score2audio.musicxml_timing import clef_at, clef_octave, clef_schedule, inherit_clefs, timed_elements

    tree = ET.parse(xml_path)
    root = tree.getroot()
    _, _, compact = apply_layout(root)
    if ottava_unshifted_voices:
        num_adjusted = _ms3_unshift_ottava_voices(root, ottava_unshifted_voices)
        print(f"  八度线外声部显示补偿：{num_adjusted} 个音")
    for direction in root.iter("direction"):
        for group in direction.findall("direction-type"):
            dynamics = group.find("dynamics")
            sff = dynamics.find("sff") if dynamics is not None else None
            if sff is None:
                continue
            words = ET.Element("words", dynamics.attrib, **{"font-weight": "bold", "font-style": "italic"})
            words.text = "sff"
            dynamics.remove(sff)
            if not len(dynamics):
                group.remove(dynamics)
                group.append(words)
            else:
                text_group = ET.Element("direction-type")
                text_group.append(words)
                direction.insert(list(direction).index(group) + 1, text_group)
    shifted = 0
    shared_lyrics = 0
    shared_articulations = 0
    descriptors = {part.get("id"): part for part in root.findall("part-list/score-part")}
    for part in root.findall("part"):
        clefs = {}
        one_line_staves = set()
        descriptor = descriptors.get(part.get("id"))
        kit = (descriptor is not None and descriptor.find("midi-instrument/midi-unpitched") is not None)
        divisions = Fraction(1)
        for m in part.findall("measure"):
            shared_articulations += _share_chord_articulations(m)
            timing = list(timed_elements(m, divisions))
            changes = clef_schedule(timing)
            printed_lyrics = set()
            for n, at, divisions in timing:
                if n.tag == "attributes":
                    for detail in n.findall("staff-details"):
                        lines = detail.findtext("staff-lines")
                        staff = int(detail.get("number") or 1)
                        if lines == "1":
                            one_line_staves.add(staff)
                        elif lines is not None:
                            one_line_staves.discard(staff)
                if n.tag != "note":
                    continue
                staff = int(n.findtext("staff") or 1)
                unpitched = n.find("unpitched")
                if staff in one_line_staves and unpitched is not None and not len(unpitched):
                    ET.SubElement(unpitched, "display-step").text = "E" if kit else "F"
                    ET.SubElement(unpitched, "display-octave").text = "4" if kit else "5"
                for lyric in n.findall("lyric"):
                    if lyric.get("print-object") == "no":
                        endpoint = lyric.find("extend[@type='stop']")
                        if endpoint is None:
                            n.remove(lyric)
                        else:
                            for element in list(lyric):
                                if element is not endpoint:
                                    lyric.remove(element)
                if n.find("grace") is None and n.get("print-object") != "no":
                    for lyric in n.findall("lyric"):
                        if lyric.find("text") is None:
                            continue
                        lane = (at, n.findtext("staff") or "1", lyric.get("number") or "1", lyric.get("placement"))
                        words = tuple((item.tag, item.text, tuple(item.attrib.items())) for item in lyric)
                        key = (lane, words)
                        if key in printed_lyrics:
                            n.remove(lyric)
                            shared_lyrics += 1
                        else:
                            printed_lyrics.add(key)
                p = n.find("pitch")
                if p is None:
                    continue
                c = clef_octave(clef_at(clefs, changes, staff, at))
                if c:
                    o = p.find("octave")
                    o.text = str(int(o.text) + c)
                    shifted += 1
            inherit_clefs(clefs, changes)
    tree.write(tmp_path, encoding="UTF-8", xml_declaration=True)
    if shared_lyrics:
        print(f"  合用同拍歌词行：{shared_lyrics} 处")
    if shared_articulations:
        print(f"  合用和弦上的跳音与重音：{shared_articulations} 处")
    return shifted, compact


_NATIVE_LYRIC_MARKER = re.compile(r"\[\[MUSESHEET-LYRIC-\d+\]\]")


def _mark_native_lyrics(root):
    from app.score2audio.musicxml_timing import timed_elements

    if (root.find(".//lyric[@placement='above']") is None
            and root.find(".//lyric/extend[@type='stop']") is None):
        return {}

    lyrics = {}
    for part in root.findall("part"):
        pending = {}
        divisions = Fraction(1)
        measure_start = Fraction()
        for measure in part.findall("measure"):
            measure_length = Fraction()
            for node, at, divisions in timed_elements(measure, divisions):
                if node.tag == "forward" or (node.tag == "note" and node.find("chord") is None
                                             and node.find("grace") is None):
                    measure_length = max(measure_length, at + Fraction(node.findtext("duration") or 0) / divisions)
                if node.tag != "note" or node.get("print-object") == "no":
                    continue
                staff_voice = (node.findtext("staff") or "1", node.findtext("voice") or "1")
                for lyric in node.findall("lyric"):
                    lane = (*staff_voice, lyric.get("number") or "1")
                    extend = lyric.find("extend")
                    edge = extend.get("type", "start") if extend is not None else None
                    when = measure_start + at
                    if edge == "stop" and lane in pending:
                        first, start = pending.pop(lane)
                        if when > start:
                            lyrics[first] = (when - start) / 4
                    if (lyric.get("print-object") != "no"
                            and any((word.text or "").strip() for word in lyric.findall("text"))):
                        pending.pop(lane, None)
                        if lyric.get("placement") == "above":
                            lyrics.setdefault(lyric, None)
                        if edge == "start":
                            pending[lane] = (lyric, when)
            measure_start += measure_length

    used = {marker for text in root.iter("text") for marker in _NATIVE_LYRIC_MARKER.findall(text.text or "")}
    available = (f"[[MUSESHEET-LYRIC-{number}]]" for number in range(len(used) + len(lyrics)))
    tokens = (marker for marker in available if marker not in used)
    markers = {}
    for lyric, ticks in lyrics.items():
        token = next(tokens)
        markers[token] = (lyric.get("placement") == "above", ticks)
        text = next(word for word in lyric.findall("text") if (word.text or "").strip())
        text.text += token
    return markers


def _restore_native_lyrics(score, markers):
    matches = {}
    for lyric in score.iter("Lyrics"):
        text = lyric.find("text")
        if text is None:
            continue
        for node in text.iter():
            for attr in ("text", "tail"):
                value = getattr(node, attr) or ""
                for marker in _NATIVE_LYRIC_MARKER.findall(value):
                    if marker not in markers:
                        continue
                    if marker in matches:
                        raise ValueError("原生谱歌词定位重复")
                    matches[marker] = (lyric, node, attr, value)
    if matches.keys() != markers.keys():
        raise ValueError("原生谱歌词无法完整定位")
    for marker, (lyric, node, attr_name, value) in matches.items():
        above, ticks = markers[marker]
        setattr(node, attr_name, value.replace(marker, "", 1))
        if above:
            _set_child(lyric, "placement", "above", before=("text",))
        if ticks is not None:
            _set_child(lyric, "ticks", int(ticks * 1920), before=("ticks_f", "text"))
            _set_child(lyric, "ticks_f", f"{ticks.numerator}/{ticks.denominator}", before=("text",))


_VOICE_LABELS = (
    (("女高", "soprano"), "S"),
    (("女低", "alto"), "A"),
    (("男高", "tenor"), "T"),
    (("男中", "baritone"), "Bar"),
    (("男低", "低音", "bass"), "B"),
)
def _set_child(parent, tag, text, before=()):
    el = parent.find(tag)
    if el is None:
        el = ET.Element(tag)
        idx = len(parent)
        for i, ch in enumerate(parent):
            if ch.tag in before:
                idx = i
                break
        parent.insert(idx, el)
    el.text = str(text)
    return el


def _piano_part_name(part):
    inst = part.find("Instrument")
    for src in (inst.findtext("longName") if inst is not None else None,
                inst.findtext("trackName") if inst is not None else None,
                part.findtext("trackName")):
        if src and src.strip():
            return src.strip()
    return ""


def _offset_native_directions(score, written, direction_offsets):
    order = {}
    next_staff = 0
    for part in written.findall("part"):
        order[part.get("id")] = next_staff
        next_staff += max([1, *[int(s.text) for s in part.findall("measure/attributes/staves")],
                           *[int(s.text) for s in part.findall("measure/note/staff")]])
    staves = score.findall("Staff")
    if len(staves) != next_staff:
        raise ValueError("原生谱表数与印刷方向定位不一致")
    for part, bar, tag, label, dx, dy in direction_offsets:
        measure = staves[order[part]].findall("Measure")[bar - 1]
        field = "subtype" if tag == "Dynamic" else "text"
        matches = [mark for mark in measure.iter(tag)
                   if (content := mark.find(field)) is not None and "".join(content.itertext()) == label]
        if len(matches) != 1:
            raise ValueError(f"原生谱方向无法精确定位 {part} 第 {bar} 小节 {label}")
        mark = matches[0]
        offset = mark.find("offset")
        if offset is None:
            offset = ET.SubElement(mark, "offset")
        offset.set("x", str(float(offset.get("x", "0")) + dx))
        offset.set("y", str(float(offset.get("y", "0")) + dy))


def _finish_native_title(score):
    frame = score.find("Staff/VBox")
    if frame is None:
        return
    meta = {tag.get("name"): tag.text for tag in score.findall("metaTag")}
    title = frame.find("Text[style='Title']/text")
    name, _, subtitle = (meta.get("movementTitle") or "").partition("\n")
    height = float(frame.findtext("height") or 10)
    if (title is not None and subtitle.strip() and name.strip() == meta.get("workTitle")
            and title.text and title.text.split() == (name + " " + subtitle).split()):
        title.text = name
        line = ET.Element("Text")
        ET.SubElement(line, "style").text = "Subtitle"
        ET.SubElement(line, "text").text = subtitle.strip()
        frame.insert(list(frame).index(frame.find("Text[style='Title']")) + 1, line)
        height += 2
    composer = frame.find("Text[style='Composer']/text")
    _set_child(frame, "height", height, before=("Text",))
    if composer is None or not composer.text:
        return
    lyricist = frame.find("Text[style='Lyricist']")
    if lyricist is not None and (lyricist.findtext("text") or "").strip() == composer.text.strip():
        frame.remove(lyricist)


def _apply_native_engraving(mscx_path, written, direction_offsets=(), keep_short_names=False,
                            system_starts=(), page_starts=(), lyric_markers=None):
    tree = ET.parse(mscx_path)
    root = tree.getroot()
    score = root.find("Score")
    if score is None:
        return 0
    if lyric_markers:
        _restore_native_lyrics(score, lyric_markers)
    _finish_native_title(score)
    if direction_offsets:
        _offset_native_directions(score, written, direction_offsets)
    breaks = {number: "line" for number in system_starts}
    breaks.update((number, "page") for number in page_starts)
    if breaks:
        measures = score.findall("Staff[1]/Measure")
        for number, kind in sorted(breaks.items()):
            if not 2 <= number <= len(measures):
                raise ValueError(f"排版起始小节超出范围：{number}")
            previous = measures[number - 2]
            existing = previous.findall("LayoutBreak/subtype")
            if kind == "page" and not any(mark.text == "page" for mark in existing):
                line = next((mark for mark in existing if mark.text == "line"), None)
                if line is not None:
                    line.text = kind
                else:
                    ET.SubElement(ET.SubElement(previous, "LayoutBreak"), "subtype").text = kind
            elif not any(mark.text in ("line", "page", "section") for mark in existing):
                ET.SubElement(ET.SubElement(previous, "LayoutBreak"), "subtype").text = kind
    merged = 0
    i = 0
    while True:
        parts = [p for p in score.findall("Part")]
        if i >= len(parts) - 1:
            break
        a, b = parts[i], parts[i + 1]
        na, nb = _piano_part_name(a), _piano_part_name(b)
        sa, sb = a.find("Staff"), b.find("Staff")
        if (len(a.findall("Staff")) == len(b.findall("Staff")) == 1
                and any(k in na.lower() for k in ("钢琴", "piano", "pno"))
                and any(k in nb.lower() for k in ("钢琴", "piano", "pno"))):
            for host in (sa, sb):
                for tag in ("bracket", "barLineSpan", "barLineFrom", "barLineTo"):
                    el = host.find(tag)
                    if el is not None:
                        host.remove(el)
            idx = list(a).index(sa) + 1
            a.insert(idx, sb)
            ET.SubElement(sa, "barLineSpan").text = "1"
            score.remove(b)
            merged += 1
            continue
        i += 1
    for part in score.findall("Part"):
        if any(k in _piano_part_name(part).casefold() for k in ("钢琴", "piano", "pno")):
            piano_staves = part.findall("Staff")
            if len(piano_staves) == 2:
                brackets = piano_staves[0].findall("bracket")
                if not any(item.get("type") == "1" and item.get("span") == "2" for item in brackets):
                    column = max((int(item.get("col", "0")) for item in brackets), default=-1) + 1
                    ET.SubElement(piano_staves[0], "bracket", type="1", span="2", col=str(column))
                for staff in piano_staves:
                    hide = staff.find("hideWhenEmpty")
                    if hide is None:
                        hide = ET.SubElement(staff, "hideWhenEmpty")
                    hide.text = "3"
            for instrument in part.findall("Instrument"):
                for label in instrument.findall("longName"):
                    instrument.remove(label)
                instrument.insert(0, ET.Element("longName"))
                instrument[0].text = "Pno."
        for owner in [part, *part.iter("Instrument")]:
            if keep_short_names:
                continue
            for label in owner.findall("shortName"):
                owner.remove(label)
    for layout_break in score.iter("LayoutBreak"):
        if layout_break.findtext("subtype") != "section":
            continue
        names = layout_break.find("startWithLongNames")
        if names is None:
            names = ET.SubElement(layout_break, "startWithLongNames")
        names.text = "0"
    if len(score.findall("Part")) >= 20 and score.findtext("Style/hideEmptyStaves") == "1":
        names = list(dict.fromkeys(_piano_part_name(part) for part in score.findall("Part")))
        names = [name for name in names if name and name != "Pno."]
        staff = score.find("Staff")
        if staff is not None and len(staff) and staff[0].tag == "VBox" and names:
            frame = ET.Element("VBox")
            staff.insert(1, frame)
            rows = [" · ".join(names[start:start + 10]) for start in range(0, len(names), 10)]
            ET.SubElement(frame, "height").text = str(4 * len(rows))
            label = ET.SubElement(frame, "Text")
            ET.SubElement(label, "style").text = "Frame"
            ET.SubElement(label, "size").text = "9.5"
            ET.SubElement(label, "align").text = "center,top"
            ET.SubElement(label, "text").text = "\n".join(rows)
    tree.write(mscx_path, encoding="UTF-8", xml_declaration=True)
    return merged


_COMPACT_ENGRAVING = {
    "compact-seven": (7, {"Spatium": "1.36", "staffDistance": "2.65", "minSystemDistance": "3.5"}),
    "compact-eight": (8, {"Spatium": "1.34", "staffDistance": "2.6", "minSystemDistance": "3.5"}),
}

_PAGE_PRESETS = {
    "A4": {"pageWidth": "8.267717", "pageHeight": "11.692913", "pagePrintableWidth": "7.086614"},
    "A3": {"pageWidth": "11.692913", "pageHeight": "16.535433", "pagePrintableWidth": "10.511811"},
    "A4L": {"pageWidth": "11.692913", "pageHeight": "8.267717", "pagePrintableWidth": "10.511811"},
    "Letter": {"pageWidth": "8.5", "pageHeight": "11", "pagePrintableWidth": "7.716535"},
}
_ENGRAVING_KEYS = {
    "spatium": "Spatium",
    "staff_distance": "staffDistance",
    "min_system_distance": "minSystemDistance",
    "max_system_distance": "maxSystemDistance",
    "measure_spacing": "measureSpacing",
    "lyric_spacing": "lyricsMinDistance",
    "last_system_fill_limit": "lastSystemFillLimit",
    "vertical_spread": "enableVerticalSpread",
    "max_staff_spread": "maxSpreadSpread",
    "max_system_spread": "maxSystemSpread",
    "page_fill_spread": "maxPageFillSpread",
    "keep_opening_staves": "dontHidStavesInFirstSystm",
}


def _inject_style(mscx_path, values, font_family=None, hide_empty=False):
    tree = ET.parse(mscx_path)
    root = tree.getroot()
    score = root.find("Score")
    if score is None:
        return 0
    style = score.find("Style")
    if style is None:
        style = ET.Element("Style")
        score.insert(0, style)
    current = {ch.tag: ch for ch in style}
    written = 0
    for tag, value in values.items():
        el = current.get(tag)
        if el is None:
            el = ET.SubElement(style, tag)
            current[tag] = el
        el.text = str(value)
        written += 1
    if font_family and font_family != "SimSun":
        for el in list(style):
            if el.tag.endswith("FontFace") and el.text == "SimSun":
                el.text = font_family
    if hide_empty:
        for stale in style.findall("dontHideStavesInFirstSystem"):
            style.remove(stale)
        opening = "dontHidStavesInFirstSystm"
        for tag, value in (("hideEmptyStaves", "1"),
                           (opening, values.get(opening, "0"))):
            el = style.find(tag)
            if el is None:
                el = ET.SubElement(style, tag)
            el.text = value
    for vbox in score.iter("VBox"):
        height = vbox.find("height")
        if height is not None and height.text:
            try:
                if float(height.text) > 15:
                    height.text = "15"
            except ValueError:
                pass
    tree.write(mscx_path, encoding="UTF-8", xml_declaration=True)
    return written


def _kill_ms3_tree(pid):
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _clean_crash_reporters():
    if os.name != "nt":
        return
    for _ in range(4):
        try:
            subprocess.run(["taskkill", "/F", "/IM", "MuseScore3-crash-reporter.exe"],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return
        time.sleep(0.15)


def _run_ms3(cmd, env, timeout):
    fd, log_path = tempfile.mkstemp(prefix="ms3-", suffix=".log")
    handle = os.fdopen(fd, "wb")
    try:
        proc = subprocess.Popen(cmd, env=env, cwd=os.path.dirname(MS3),
                                stdout=handle, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_ms3_tree(proc.pid)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
            code = 124
        handle.close()
        if code:
            _clean_crash_reporters()
        try:
            text = Path(log_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
    finally:
        try:
            if not handle.closed:
                handle.close()
        finally:
            try:
                Path(log_path).unlink()
            except OSError:
                pass
    return subprocess.CompletedProcess(cmd, code, stdout=text, stderr="")


def _align_opening_expression(path, label, bpm, composer=""):
    import pymupdf

    temp = path + '.opening'
    with pymupdf.open(path) as document:
        page = document[0]
        lines = [line['spans'] for block in page.get_text('dict')['blocks'] for line in block.get('lines', [])]
        horizontal = [(item[1].y, max(item[1].x, item[2].x))
                      for draw in page.get_drawings() for item in draw['items']
                      if item[0] == 'l' and abs(item[1].y - item[2].y) < 0.03
                      and abs(item[1].x - item[2].x) >= 72]
        first_staff = min((y for y, _ in horizontal), default=float('inf'))
        numeric_bpm = re.fullmatch(r'\d+(?:\.\d+)?', str(bpm).strip())
        tempos = []
        for line in lines:
            for span in line:
                match = re.search(r'=\s*(\d+(?:\.\d+)?)\s*$', span['text'])
                if (match and numeric_bpm and float(match[1]) == float(numeric_bpm[0])
                        and span['origin'][1] <= first_staff + 2):
                    tempos.append(span)
        tempo = min(tempos, key=lambda span: (span['origin'][1], span['origin'][0]), default=None)
        if tempo is None:
            if label:
                raise ValueError('谱首演奏提示或速度标记未能从 PDF 定位')
            return None

        def matches(value):
            target = ''.join(value.split())
            for line in lines:
                if len(line) > 1 and ''.join(''.join(s['text'].split()) for s in line) == target:
                    yield line
                for span in line:
                    if ''.join(span['text'].split()) == target:
                        yield [span]

        baseline = tempo['origin'][1]
        word = min(matches(label), key=lambda group: abs(group[0]['origin'][1] - baseline),
                   default=None) if label else None
        if label and word is None:
            raise ValueError('谱首演奏提示或速度标记未能从 PDF 定位')
        author = max((group for group in matches(composer)
                      if group[0]['origin'][1] <= baseline + 2
                      and all(span is not tempo and span not in (word or ()) for span in group)),
                     key=lambda group: group[-1]['bbox'][2], default=None) if composer else None
        if composer and not author and not label:
            return None

        ends = [x for y, x in horizontal if baseline + 2 < y < baseline + 64]
        right = max(ends, default=page.rect.width - 15 / 25.4 * 72)
        gap = 6
        left = tempo['bbox'][2] + gap
        latin = pymupdf.Font('tiro')
        cjk = pymupdf.Font('china-s')
        expression_font = latin if all(latin.has_glyph(ord(char)) for char in label) else cjk
        composer_font = latin if all(latin.has_glyph(ord(char)) for char in composer) else cjk
        word_size = word[0]['size'] if word else 0
        author_size = author[0]['size'] if author else tempo['size']
        expression_right = left + expression_font.text_length(label, fontsize=word_size)
        author_x = right - composer_font.text_length(composer, fontsize=author_size)
        if expression_right + gap > author_x:
            if label:
                raise ValueError('谱首一行放不下演奏提示和作曲者，请缩短文字')
            return None

        removed = [span for group in (word, author) if group for span in group]
        for span in removed:
            page.add_redact_annot(span['bbox'], fill=False)
        if removed:
            page.apply_redactions(images=0, graphics=0, text=0)
        if label:
            page.insert_text((left, baseline), label,
                             fontname='tiro' if expression_font is latin else 'china-s', fontsize=word_size)
        if composer:
            page.insert_text((author_x, baseline), composer,
                             fontname='tiro' if composer_font is latin else 'china-s', fontsize=author_size)
        document.save(temp, garbage=3, deflate=True)
    os.replace(temp, path)
    return dict(baseline=baseline, tempo_right=tempo['bbox'][2],
                expression_left=left if label else None, composer_right=right if composer else None)

_DYNAMIC_TEXT = re.compile(r"(?:p{1,6}|f{1,6}|m[pf]|fp|pf|s(?:f(?:fz?|z|p{1,2})?|z)|rfz?|fz|n)")
_DYNAMIC_WORDS = re.compile(r"(?:pianissimo|mezzo[ -](?:piano|forte)|fortissimo|forzando|sforzando)")
_DYNAMIC_SYMBOLS = {
    "dynamicPiano": "p", "dynamicForte": "f", "dynamicMezzo": "m",
    "dynamicSforzando": "s", "dynamicRinforzando": "r", "dynamicZ": "z", "dynamicNiente": "n",
}


def _dynamic_text_value(el):
    text = html.unescape("".join(el.itertext()))
    text = re.sub(r"<sym>([^<]+)</sym>", lambda match: _DYNAMIC_SYMBOLS.get(match[1], match[0]), text)
    return re.sub(r"<[^>]*>", "", text).strip().lower()


def _is_dynamic_text(token):
    return bool(_DYNAMIC_TEXT.fullmatch(token) or _DYNAMIC_WORDS.fullmatch(token))

def _pdf_proof(xml_path, source_hash, pdf_path, native_path, spans, *, hairpin_readback):
    import pymupdf
    from app.tools.wedge_unify import native_hairpin_spans, native_hairpin_stats, planned_hairpin_spans

    source = ET.parse(xml_path).getroot()
    source_wedge_count = sum(1 for _ in source.iter("wedge"))
    groups = source.findall(".//direction-type/dynamics") + source.findall(".//notations/dynamics")
    markings = [mark for group in groups for mark in group]
    source_dynamics = Counter(mark.tag for mark in markings if mark.tag != "other-dynamics")
    source_other = [_dynamic_text_value(mark) for mark in markings if mark.tag == "other-dynamics"]
    source_words = [_dynamic_text_value(word) for word in source.findall(".//direction-type/words")]
    source_text = Counter(token for token in source_other + source_words if _is_dynamic_text(token))
    native_dynamics, native_text = Counter(), Counter()
    native = ET.parse(native_path).getroot() if native_path is not None else None
    styled = native is not None and native.find("Score/Style") is not None
    native_stats = None
    exact_hairpins = 0
    equivalent = False
    if styled:
        for mark in native.findall(".//Dynamic"):
            subtype = mark.findtext("subtype")
            if subtype and _DYNAMIC_TEXT.fullmatch(subtype):
                native_dynamics[subtype] += 1
                continue
            text = mark.find("text")
            token = _dynamic_text_value(text) if text is not None else ""
            if _is_dynamic_text(token):
                native_text[token] += 1
        for tag in ("StaffText", "SystemText", "Expression", "TempoText"):
            for text in native.findall(f".//{tag}/text"):
                token = _dynamic_text_value(text)
                if _is_dynamic_text(token):
                    native_text[token] += 1
        native_stats = native_hairpin_stats(native)
        planned = planned_hairpin_spans(spans)
        actual = native_hairpin_spans(native) if hairpin_readback else Counter()
        exact_hairpins = sum((planned & actual).values())
        equivalent = ((not source_wedge_count or hairpin_readback)
                      and source_wedge_count == 2 * len(spans)
                      and native_stats["total"] == native_stats["positive"] == len(spans)
                      and actual == planned)
    expected, imported = source_dynamics + source_text, native_dynamics + native_text
    with pymupdf.open(pdf_path) as pdf:
        pages = len(pdf)
    return dict(src_sha256=source_hash, src_unchanged=source_hash == sha_file(xml_path),
                pdf_sha256=sha_file(pdf_path), pages=pages,
                native_style_imported=styled, dynamics_checked=styled,
                source_wedge_endpoints=source_wedge_count, planned_native_hairpins=len(spans),
                native_hairpins=native_stats, hairpin_readback=styled and hairpin_readback,
                hairpin_endpoints_equivalent=equivalent, exact_native_hairpins=exact_hairpins,
                source_dynamics=dict(source_dynamics), source_text_dynamics=dict(source_text),
                native_dynamics=dict(native_dynamics), native_text_dynamics=dict(native_text),
                missing_dynamics=dict(expected - imported) if styled else None,
                extra_dynamics=dict(imported - expected) if styled else None,
                unsupported_source_dynamics=sorted({t for t in source_other
                                                    if not _is_dynamic_text(t)}))
