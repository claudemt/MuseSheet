from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, replace
from fractions import Fraction
from xml.etree import ElementTree as ET

from . import core
from ..score2audio.musicxml_timing import clef_at, clef_octave, span_start_index


@dataclass
class Edge:
    bar: core.Measure
    owner: ET.Element
    parent: ET.Element
    marker: ET.Element
    at: Fraction
    staff: int
    voice: str
    note: core.Note | None = None


def _edges(bar):
    for direction, at in core._direction_events(bar):
        for group in direction.findall("direction-type"):
            for marker in group:
                if marker.tag == "wedge":
                    yield Edge(bar, direction, group, marker, at,
                               int(direction.findtext("staff", "1")), direction.findtext("voice", ""))
    for note in bar.notes:
        for parent, marker in core._detachable_spans(note):
            if marker.tag in ("slur", "glissando", "slide", "tremolo"):
                yield Edge(bar, note.element, parent, marker, note.onset, note.staff, note.voice, note)


def _pairs(bars):
    pending = defaultdict(list)
    for bar in bars:
        for edge in sorted(_edges(bar), key=lambda item: (item.at, not (item.note and item.note.grace))):
            marker = edge.marker
            kind = marker.get("type")
            key = marker.tag, marker.get("number", "1")
            if kind in ("start", "crescendo", "diminuendo"):
                pending[key].append(edge)
            elif kind == "stop":
                candidates = pending[key]
                match = span_start_index([(item.bar.index, item.staff, item.voice) for item in candidates],
                                         marker.tag, (bar.index, edge.staff, edge.voice))
                if match is not None:
                    yield candidates.pop(match), edge


def _edge_id(edge):
    children = list(edge.bar.element)
    parent_index = list(edge.owner).index(edge.parent)
    return f"{edge.bar.part}:{edge.bar.index}:{children.index(edge.owner)}:{parent_index}:{list(edge.parent).index(edge.marker)}"


def span_index(xml, start, count):
    document = core.Document(xml, editable=False)

    def endpoint(edge):
        return {"bar": edge.bar.index, "at": str(edge.at), "staff": edge.staff,
                "voice": edge.voice, "note": edge.note.id if edge.note else None}
    result = []
    for part, (_, bars) in enumerate(document.parts):
        for a, b in _pairs(bars):
            if not (a.bar.index < start + count and b.bar.index >= start) or a.marker.tag not in ("slur", "wedge"):
                continue
            result.append({"id": _edge_id(a), "part": part, "kind": a.marker.tag,
                           "mark": a.marker.get("type"), "number": a.marker.get("number", "1"),
                           "placement": a.marker.get("placement") or {"over": "above", "under": "below"}.get(a.marker.get("orientation")),
                           "start": endpoint(a), "end": endpoint(b)})
    return {"spans": result}


def _remove_edge(document, edge):
    document.edit(edge.bar)
    edge.parent.remove(edge.marker)
    if edge.note:
        core._trim_notations(edge.owner)
    else:
        if not len(edge.parent):
            edge.owner.remove(edge.parent)
        if edge.marker.tag == "dynamics" and edge.owner.find("direction-type/dynamics") is None:
            sound = edge.owner.find("sound")
            if sound is not None:
                sound.attrib.pop("dynamics", None)
                if not sound.attrib and not len(sound):
                    edge.owner.remove(sound)
        if core._direction_empty(edge.owner):
            edge.bar.element.remove(edge.owner)


def _time_child(tag, duration, divisions):
    node = ET.Element(tag)
    ET.SubElement(node, "duration").text = str(duration * divisions)
    return node


def _cursor_end(bar):
    position = Fraction()
    divisions = bar.input_divisions
    for child in bar.element:
        if child.tag == "attributes":
            divisions = Fraction(child.findtext("divisions", str(divisions)))
        elif child.tag in ("backup", "forward"):
            position += (-1 if child.tag == "backup" else 1) * Fraction(child.findtext("duration")) / divisions
        elif child.tag == "note" and child.find("chord") is None and child.find("grace") is None:
            position += Fraction(child.findtext("duration", "0")) / divisions
    return position


def _append_at(bar, position, nodes, divisions):
    cursor = _cursor_end(bar)
    offset = next((i for i, node in enumerate(bar.element) if node.tag == "barline"
                   and node.get("location", "right") == "right"), len(bar.element))
    if cursor != position:
        bar.element.insert(offset, _time_child("backup" if cursor > position else "forward",
                                              abs(cursor - position), divisions))
        offset += 1
    for node in nodes:
        bar.element.insert(offset, node)
        offset += 1


def move_span(document, command):
    target = document.note(command.get("id"))
    bars = document.parts[target.measure.part][1]
    pair = next(((a, b) for a, b in _pairs(bars) if _edge_id(a) == command.get("span")), None)
    if not pair:
        raise ValueError("找不到当前版本的连线")
    start, end = pair
    side = command.get("side")
    if side not in ("start", "end"):
        raise ValueError("连线端点无效")
    moving, other = (start, end) if side == "start" else (end, start)
    if target.staff != moving.staff or moving.voice and target.voice != moving.voice:
        raise ValueError("端点须落在原谱表及声部")
    if (side == "start" and target.position >= other.bar.start + other.at or
            side == "end" and target.position <= other.bar.start + other.at):
        raise ValueError("终点须在起点之后")
    if target.measure is moving.bar and target.onset == moving.at and (
        moving.note is None or target.id == moving.note.id
    ):
        return
    marker = deepcopy(moving.marker)
    if moving.note:
        if core._pitch(target.element) is None:
            raise ValueError("圆滑线须落在有音高的符头")
        _remove_edge(document, moving)
        document.edit(target.measure)
        core._child(target.element, "notations", core.NOTE_ORDER).append(marker)
    else:
        _remove_edge(document, moving)
        document.edit(target.measure)
        installed, _ = core._direction(target, "wedge", node=marker)
        installed.attrib.update({key: value for key, value in moving.owner.attrib.items() if key != "id"})
        for tag in ("voice", "staff"):
            core._remove(installed, tag)
            child = moving.owner.find(tag)
            if child is not None:
                installed.append(deepcopy(child))


def _staves(document):
    return [(part, staff) for part, (element, bars) in enumerate(document.parts)
            for staff in range(1, max([1, *(int(item.text or "1") for item in element.findall("measure/attributes/staves")),
                                      *(note.staff for bar in bars for note in bar.notes)]) + 1)]


def _rect(document, patch):
    if not isinstance(patch, dict):
        raise ValueError("段落选区无效")
    first = core._integer(patch.get("start"), "起始小节", 0, 100000)
    last = core._integer(patch.get("end"), "结束小节", first, first + 127)
    raw = patch.get("staves")
    if not isinstance(raw, list) or not raw:
        raise ValueError("请选择谱表")
    staves = _staves(document)
    if any(not isinstance(item, list) or len(item) != 2 or tuple(item) not in staves for item in raw):
        raise ValueError("选区包含无效谱表")
    chosen = [item for item in staves if list(item) in raw]
    if any(last >= len(document.parts[part][1]) for part, _ in chosen):
        raise ValueError("选区超出曲谱")
    return first, last, chosen


def _selected_groups(bar, staves):
    selected = []
    for note in bar.notes:
        if note.leader is not None:
            continue
        cluster = [note, *note.members]
        included = [item.staff in staves for item in cluster]
        if any(included) and not all(included):
            raise ValueError("跨谱表和弦须连同两个谱表一起编辑")
        if all(included):
            selected.append(note)
    return selected


def _clip_scope(document, first, last, chosen):
    bars = {(part, index): _selected_groups(document.parts[part][1][index], {staff for p, staff in chosen if p == part})
            for part in sorted({part for part, _ in chosen}) for index in range(first, last + 1)}
    return bars, {member.element for groups in bars.values() for base in groups for member in (base, *base.members)}


def _mark_scope(document, first, last, staves, selected):
    def contains(edge):
        return (edge.owner in selected if edge.note else
                (edge.bar.part, edge.staff) in staves and first <= edge.bar.index <= last)
    return contains, [pair for part in sorted({part for part, _ in staves})
                      for pair in _pairs(document.parts[part][1])]


def _drop_ties_at_boundary(document, selected, groups):
    for base in groups:
        for note in (base, *base.members):
            for neighbor, edge in core._tie_neighbors(document, note) if core._tie_types(note) else ():
                if neighbor.element not in selected:
                    document.edit(neighbor.measure)
                    core._remove_tie(neighbor.element, edge)


def _offset_directions(bar, staves):
    for direction, at in core._direction_events(bar):
        if int(direction.findtext("staff", "1")) not in staves:
            continue
        for group in direction.findall("direction-type"):
            for marker in group:
                if marker.tag in ("dynamics", "wedge"):
                    yield Edge(bar, direction, group, marker, at,
                               int(direction.findtext("staff", "1")), direction.findtext("voice", ""))


def _erase_passage(document, first, last, chosen, bars, selected):
    contains, pairs = _mark_scope(document, first, last, chosen, selected)
    for a, b in pairs:
        if contains(a) or contains(b):
            _remove_edge(document, a)
            _remove_edge(document, b)
    for (part, index), groups in bars.items():
        bar = document.parts[part][1][index]
        _drop_ties_at_boundary(document, selected, groups)
        staves = {staff for p, staff in chosen if p == part}
        for edge in list(_offset_directions(bar, staves)):
            _remove_edge(document, edge)
        document.edit(bar)
        for base in groups:
            nodes = [base.element, *(member.element for member in base.members)]
            position = list(bar.element).index(base.element)
            for node in nodes:
                bar.element.remove(node)
            if not base.grace:
                bar.element.insert(position, _time_child("forward", base.duration, base.divisions))


def _copy_passage(document, source, first, last, chosen, bars, selected, destinations, dst_start):
    contains, pairs = _mark_scope(source, first, last, chosen, selected)
    kept = {edge.marker for a, b in pairs if contains(a) and contains(b) for edge in (a, b)}
    numbers = {}
    occupancy = {}
    for a, b in pairs:
        if a.marker in kept:
            dst_part = destinations[(a.bar.part, a.staff)][0]
            if dst_part != destinations[(b.bar.part, b.staff)][0]:
                raise ValueError("不能把同一条连线的端点分配给不同乐器")
            key = dst_part, a.marker.tag
            destination_bars = document.parts[dst_part][1]
            if key not in occupancy:
                occupancy[key] = [(edge.bar.start + edge.at, edge.marker.get("number", "1"), edge.marker.get("type"))
                                  for bar in destination_bars for edge in _edges(bar) if edge.marker.tag == a.marker.tag]
            begin = destination_bars[dst_start + a.bar.index - first].start + a.at
            finish = destination_bars[dst_start + b.bar.index - first].start + b.at
            number = core._span_number(occupancy[key], begin, finish)
            occupancy[key].extend(((begin, number, "start"), (finish, number, "stop")))
            numbers[a.marker] = numbers[b.marker] = number
    chunks = defaultdict(list)
    for (part, index), groups in bars.items():
        src_bar = source.parts[part][1][index]
        for base in groups:
            mapped = [destinations[(part, item.staff)] for item in (base, *base.members)]
            if len({new_part for new_part, _ in mapped}) != 1:
                raise ValueError("不能把跨谱表和弦分配给不同乐器")
            nodes = []
            for member, (dst_part, staff) in zip((base, *base.members), mapped):
                node = deepcopy(member.element)
                for attribute in ("id", "default-x", "default-y", "relative-x", "relative-y"):
                    node.attrib.pop(attribute, None)
                node.tail = None
                core._child(node, "staff", core.NOTE_ORDER).text = str(staff)
                pitch = core._pitch(node)
                target_bar = document.parts[dst_part][1][dst_start + index - first]
                clef = clef_octave(clef_at(target_bar.clefs_before, target_bar.clef_changes, staff, member.onset))
                if pitch and member.clef_octave != clef:
                    octave = core._integer(pitch[2] + member.clef_octave - clef, "八度", 0, 9)
                    node.find("pitch/octave").text = str(octave)
                for neighbor, edge in core._tie_neighbors(source, member) if core._tie_types(member) else ():
                    if neighbor.element not in selected:
                        core._remove_tie(node, "stop" if edge == "start" else "start")
                for (_, old), (parent, marker) in zip(core._detachable_spans(member), core._detachable_spans(replace(member, element=node))):
                    if old not in kept:
                        parent.remove(marker)
                    else:
                        marker.set("number", numbers[old])
                core._trim_notations(node)
                nodes.append((node, member.duration))
            chunks[(mapped[0][0], index - first)].append((base.onset, nodes))
        for edge in _offset_directions(src_bar, {staff for p, staff in chosen if p == part}):
            if edge.marker.tag == "wedge" and edge.marker not in kept:
                continue
            dst_part, dst_staff = destinations[(part, edge.staff)]
            new = ET.Element("direction", {key: value for key, value in edge.owner.attrib.items() if key != "id"})
            marker = deepcopy(edge.marker)
            if edge.marker in numbers:
                marker.set("number", numbers[edge.marker])
            ET.SubElement(new, "direction-type", edge.parent.attrib).append(marker)
            if edge.voice:
                ET.SubElement(new, "voice").text = edge.voice
            ET.SubElement(new, "staff").text = str(dst_staff)
            sound = edge.owner.find("sound")
            if edge.marker.tag == "dynamics" and sound is not None and "dynamics" in sound.attrib:
                ET.SubElement(new, "sound", {"dynamics": sound.attrib["dynamics"]})
            chunks[(dst_part, index - first)].append((edge.at, [(new, None)]))
    return chunks


def change_passage(document, command, clipboard=None):
    if command["type"] == "clear-passage":
        first, last, chosen = _rect(document, command.get("range"))
        bars, selected = _clip_scope(document, first, last, chosen)
        replacement = {}
        for (part, index), groups in bars.items():
            bar = document.parts[part][1][index]
            staves = {staff for p, staff in chosen if p == part}
            replacement[part, index] = (bar, staves, groups)
        _erase_passage(document, first, last, chosen, bars, selected)
        for bar, staves, groups in replacement.values():
            for staff in sorted(staves):
                voice = next((note.voice for note in groups if note.staff == staff), "1")
                rest = ET.Element("note")
                ET.SubElement(rest, "rest", {"measure": "yes"})
                ET.SubElement(rest, "duration").text = str(bar.length * bar.output_divisions)
                ET.SubElement(rest, "voice").text = voice
                ET.SubElement(rest, "staff").text = str(staff)
                _append_at(bar, Fraction(), [rest], bar.output_divisions)
        return
    source = clipboard or core.Document(document.xml, editable=False)
    first, last, chosen = _rect(source, command.get("range"))
    target = document.note(command.get("id"))
    start = target.measure.index
    end = start + last - first
    all_staves = _staves(document)
    source_staves = _staves(source)
    dst_begin = all_staves.index((target.measure.part, target.staff))
    src_begin = source_staves.index(chosen[0])
    try:
        mapping = {staff: all_staves[dst_begin + source_staves.index(staff) - src_begin] for staff in chosen}
    except IndexError as error:
        raise ValueError("目标下方的谱表数量不足") from error
    dest = list(mapping.values())
    for src_part, src_staff in chosen:
        dst_part, _ = mapping[src_part, src_staff]
        src_bars, dst_bars = source.parts[src_part][1], document.parts[dst_part][1]
        if end >= len(dst_bars):
            raise ValueError("目标谱段超出最后一个小节")
        if any(src_bars[first + i].length != dst_bars[start + i].length for i in range(last - first + 1)):
            raise ValueError("源与目标小节长度不一致")
    bars, selected = _clip_scope(source, first, last, chosen)
    chunks = _copy_passage(document, source, first, last, chosen, bars, selected, mapping, start)
    old, old_selected = _clip_scope(document, start, end, dest)
    _erase_passage(document, start, end, dest, old, old_selected)
    for (part, offset), items in chunks.items():
        bar = document.parts[part][1][start + offset]
        lengths = [amount for at, nodes in items for amount in (at, *(d for _, d in nodes if d is not None))]
        anchor = replace(target, measure=bar, divisions=bar.output_divisions)
        divisions = core._grid(document, anchor, lengths)
        if divisions != bar.output_divisions:
            bar.input_divisions *= divisions / bar.output_divisions
            bar.output_divisions = divisions
        for at, nodes in sorted(items, key=lambda item: item[0]):
            for node, duration in nodes:
                if duration is not None and node.find("grace") is None:
                    node.find("duration").text = str(duration * divisions)
            _append_at(bar, at, [node for node, _ in nodes], divisions)
