from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from xml.etree import ElementTree as ET

from . import core
from .passages import _append_at
from ..score2audio.musicxml_timing import clef_octave, timed_elements


def change_clef(document, note, command, clef):
    bar = note.measure
    at = core._number(command.get('at', '0'), '谱号拍位')
    if not 0 <= at < bar.length:
        raise ValueError('请在小节内的音符或休止处放置谱号')
    changes = bar.clef_changes.get(note.staff, ())
    existing = next((old for position, old in changes if position == at), None)
    items = list(timed_elements(bar.element, bar.input_divisions))
    document.edit(bar)

    if existing is not None:
        parent = next(node for node, _, _ in items if node.tag == 'attributes' and existing in node)
        index = list(parent).index(existing)
        clef.attrib.update(existing.attrib)
        parent.remove(existing)
        parent.insert(index, clef)
    elif not at:
        core._replace_attribute(bar, clef)
    else:
        anchor = next((item.element for item in bar.notes if item.leader is None
                       and item.staff == note.staff and item.onset == at), None)
        if anchor is None:
            raise ValueError('小节中途的谱号须落在此谱表的音符或休止处')
        attributes = ET.Element('attributes')
        attributes.append(clef)
        bar.element.insert(list(bar.element).index(anchor), attributes)

    if not command.get('preservePitch'):
        return
    octave = clef_octave(clef)
    for following in document.parts[bar.part][1][bar.index:]:
        start = at if following is bar else Fraction()
        stop = next((position for position, _ in following.clef_changes.get(note.staff, ())
                     if following is not bar or position > at), None)
        for item in following.notes:
            if item.staff != note.staff or item.onset < start or stop is not None and item.onset >= stop:
                continue
            pitch = core._pitch(item.element)
            if pitch and item.clef_octave != octave:
                value = core._integer(pitch[2] + item.clef_octave - octave, '记谱八度', 0, 9)
                document.edit(following)
                item.element.find('pitch/octave').text = str(value)
        if stop is not None:
            break


def change_meter(document, note, command, time, length):
    first = note.measure.index
    last = core._integer(command.get('endMeasure', first), '结束小节', first, first + 127)
    for _, bars in document.parts:
        if last >= len(bars):
            raise ValueError('拍号选区超出某个声部的小节范围')
        next_bar = bars[last + 1] if last + 1 < len(bars) else None
        if next_bar and next_bar.element.find('attributes/time') is None:
            restored = core._current_time(bars[:last + 2])
            if restored is None:
                restored, _ = core._time_node({'beats': 4, 'beatType': 4})
            if ET.tostring(restored) != ET.tostring(time):
                document.edit(next_bar)
                core._replace_attribute(next_bar, deepcopy(restored))
        for bar in bars[first:last + 1]:
            _resize(document, bar, length, note)
            if bar.index != first:
                for attributes in bar.element.findall('attributes'):
                    core._remove(attributes, 'time')
        document.edit(bars[first])
        core._replace_attribute(bars[first], deepcopy(time))


def _resize(document, bar, length, fallback):
    document.edit(bar)
    if bar.length == length:
        return
    number = bar.element.get('number', str(bar.index + 1))
    if bar.length > length:
        if any(note.element.find('rest') is None and note.onset + note.duration > length for note in bar.notes):
            raise ValueError(f'第 {number} 小节有音符越过新小节线，请先调整节奏或分小节')
        if any(at > length for _, at in core._direction_events(bar)):
            raise ValueError(f'第 {number} 小节有记号越过新小节线，请先移动记号')
    divisions = core._grid(document, replace(fallback, measure=bar, divisions=bar.output_divisions), [length])
    if divisions != bar.output_divisions:
        bar.input_divisions *= divisions / bar.output_divisions
        bar.output_divisions = divisions

    if len(bar.notes) == 1 and not bar.element.findall('backup') and not bar.element.findall('forward'):
        only = bar.notes[0].element
        rest = only.find('rest')
        if rest is not None and rest.get('measure') == 'yes':
            only.find('duration').text = str(length * divisions)
            return

    if bar.length > length:
        _shorten(bar, length)
    else:
        staff_numbers = {note.staff for note in bar.notes} or {1}
        for staff in sorted(staff_numbers):
            notes = [note for note in bar.notes if note.staff == staff and not note.grace]
            for note in notes:
                rest = note.element.find('rest')
                if rest is not None and rest.get('measure') == 'yes':
                    core._set_length(note.element, note.duration, divisions)
            end = max((note.onset + note.duration for note in notes), default=Fraction())
            voice = min(notes, key=lambda note: (note.onset, note.voice)).voice if notes else '1'
            anchor = replace(fallback, staff=staff, voice=voice, measure=bar)
            nodes = [core._rest(anchor, value, divisions) for value in core._partition(length - end)]
            _append_at(bar, end, nodes, divisions)


def _shorten(bar, limit):
    cursor, divisions = Fraction(), bar.input_divisions
    for node in list(bar.element):
        tag = node.tag
        if tag == 'attributes':
            divisions = Fraction(node.findtext('divisions', str(divisions)))
        elif tag in ('backup', 'forward'):
            amount = Fraction(node.findtext('duration')) / divisions
            new_cursor = cursor + (amount if tag == 'forward' else -amount)
            clipped = abs(min(new_cursor, limit) - min(cursor, limit))
            if clipped:
                node.find('duration').text = str(clipped * divisions)
            else:
                bar.element.remove(node)
            cursor = new_cursor
        elif tag == 'note' and node.find('grace') is None and node.find('chord') is None:
            duration = Fraction(node.findtext('duration', '0')) / divisions
            kept = max(Fraction(), min(duration, limit - cursor))
            cursor += duration
            if kept == duration:
                continue
            if node.find('notations') is not None or node.find('time-modification') is not None:
                raise ValueError('尾部休止含有关联记号，请先调整相关休止')
            if not kept:
                bar.element.remove(node)
            elif node.find('rest').get('measure') == 'yes':
                node.find('duration').text = str(kept * divisions)
            else:
                location = list(bar.element).index(node)
                bar.element.remove(node)
                for i, value in enumerate(core._partition(kept)):
                    piece = deepcopy(node)
                    core._set_length(piece, value, divisions)
                    bar.element.insert(location + i, piece)
        elif tag == 'direction' and cursor > limit:
            offset = core._child(node, 'offset', ('direction-type', 'offset', 'footnote', 'level', 'voice', 'staff', 'sound'))
            offset.text = str(Fraction(offset.text or 0) + (cursor - limit) * divisions)


JUMPS = {
    'segno': ('segno', 'segno', 'segno'),
    'coda': ('coda', 'coda', 'coda'),
    'fine': ('Fine', 'fine', 'yes'),
    'to-coda': ('To Coda', 'tocoda', 'coda'),
    'dc-fine': ('D.C. al Fine', 'dacapo', 'yes'),
    'ds-fine': ('D.S. al Fine', 'dalsegno', 'segno'),
    'dc-coda': ('D.C. al Coda', 'dacapo', 'yes'),
    'ds-coda': ('D.S. al Coda', 'dalsegno', 'segno'),
}
NAVIGATION = {item[1] for item in JUMPS.values()}


def _add_navigation(document, bar, mark):
    label, attribute, value = JUMPS[mark]
    for existing in bar.element.findall('direction'):
        sound = existing.find('sound')
        if sound is not None and sound.get(attribute) == value:
            raise ValueError('此小节已有同类跳转记号')
    document.edit(bar)
    direction = ET.Element('direction', placement='above')
    group = ET.SubElement(direction, 'direction-type')
    if mark in ('coda', 'segno'):
        ET.SubElement(group, label)
    else:
        ET.SubElement(group, 'words').text = label
    ET.SubElement(direction, 'sound', {attribute: value})
    if mark in ('coda', 'segno'):
        index = next((i for i, node in enumerate(bar.element) if node.tag == 'note'), len(bar.element))
    else:
        index = next((i for i, node in enumerate(bar.element) if node.tag == 'barline'
                      and node.get('location', 'right') == 'right'), len(bar.element))
    bar.element.insert(index, direction)


def _clear_structure(document, bar):
    for line in bar.element.findall('barline'):
        if line.find('repeat') is None and line.find('ending') is None:
            continue
        for tag in ('repeat', 'ending'):
            if line.find(tag) is not None:
                document.edit(bar)
                core._remove(line, tag)
        if not len(line):
            document.edit(bar)
            bar.element.remove(line)
    for direction in bar.element.findall('direction'):
        sound = direction.find('sound')
        if sound is None or not NAVIGATION.intersection(sound.attrib):
            continue
        document.edit(bar)
        for attr in NAVIGATION:
            sound.attrib.pop(attr, None)
        for group in direction.findall('direction-type'):
            for node in list(group):
                if node.tag in ('segno', 'coda') or node.tag == 'words' and node.text in {item[0] for item in JUMPS.values()}:
                    group.remove(node)
            if not len(group):
                direction.remove(group)
        if not sound.attrib and not len(sound):
            direction.remove(sound)
        if core._direction_empty(direction):
            bar.element.remove(direction)


def apply_structure(document, command):
    first_notes = document.parts[0][1]
    first = core._integer(command.get('start'), '起始小节', 0, len(first_notes) - 1)
    last = core._integer(command.get('end', first), '结束小节', first, len(first_notes) - 1)
    mark = command.get('mark')
    if mark in JUMPS:
        _add_navigation(document, first_notes[first if mark in ('segno', 'coda') else last], mark)
        return
    if mark == 'clear':
        for _, bars in document.parts:
            for bar in bars[first:last + 1]:
                _clear_structure(document, bar)
        return
    if mark == 'repeat':
        edges = [(first, 'repeat-start'), (last, 'repeat-end')]
    elif mark in ('ending-1', 'ending-2'):
        edges = [(first, 'ending-start'), (last, 'ending-stop')]
    elif mark in ('double', 'final'):
        edges = [(last, mark)]
    else:
        raise ValueError('未知的乐段结构')
    for index, kind in edges:
        note = next((bar[index].notes[0] for _, bar in document.parts if index < len(bar) and bar[index].notes), None)
        if note is None:
            raise ValueError('小节中没有可用的编辑位置')
        core._barline(document, note, {'mark': kind, 'number': mark[-1]})
