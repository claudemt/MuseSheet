from collections import defaultdict
from fractions import Fraction


def _fraction(value, default=Fraction(0)):
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        result = Fraction(text)
    except (ValueError, ZeroDivisionError):
        return default
    return result


def _integer(value, default=0):
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return default


def timed_elements(measure, divisions):
    cursor = onset = grace_onset = Fraction()
    for child in measure:
        at = cursor
        if child.tag == 'attributes':
            value = _fraction(child.findtext('divisions'), None)
            if value is not None and value > 0:
                divisions = value
        elif child.tag in ('forward', 'backup'):
            length = max(Fraction(0), _fraction(child.findtext('duration'))) / divisions
            cursor += length if child.tag == 'forward' else -length
            onset = grace_onset = cursor
        elif child.tag == 'note':
            grace = child.find('grace') is not None
            if child.find('chord') is not None:
                at = grace_onset if grace else onset
            elif grace:
                grace_onset = cursor
            else:
                onset = cursor
                cursor += max(Fraction(0), _fraction(child.findtext('duration'))) / divisions
        yield child, at, divisions


def span_start_index(starts, kind, ending):
    bar, staff, voice = ending
    for index in range(len(starts) - 1, -1, -1):
        if starts[index][1:] == (staff, voice):
            return index
    same_staff = [index for index, (_, row, lane) in enumerate(starts)
                  if row == staff and (not lane or not voice)]
    same_voice = [index for index, (_, _, lane) in enumerate(starts)
                  if kind != 'wedge' and lane == voice]
    compatible = same_staff or same_voice
    if compatible:
        return compatible[0] if len(compatible) == 1 else None
    if kind == 'slur' and len(starts) == 1 and bar - starts[0][0] <= 1:
        return 0
    return None


def clef_schedule(elements):
    events = defaultdict(dict)
    for node, at, _ in elements:
        if node.tag == 'attributes':
            for clef in node.findall('clef'):
                if clef.get('additional') != 'yes':
                    number = _integer(clef.get('number'), 1)
                    if number < 1:
                        number = 1
                    events[number][at] = clef
    return {staff: sorted(changes.items()) for staff, changes in events.items()}


def clef_at(inherited, events, staff, at):
    return next((clef for beat, clef in reversed(events.get(staff, ())) if beat <= at), inherited.get(staff))


def clef_octave(clef):
    return _integer(clef.findtext('clef-octave-change'), 0) if clef is not None else 0


def inherit_clefs(inherited, events):
    inherited.update({staff: changes[-1][1] for staff, changes in events.items()})

_STEPS = ('C', 'D', 'E', 'F', 'G', 'A', 'B')
_SHARP_ORDER = ('F', 'C', 'G', 'D', 'A', 'E', 'B')
_FLAT_ORDER = ('B', 'E', 'A', 'D', 'G', 'C', 'F')


def key_alters(fifths: int) -> dict[str, int]:
    alters = {step: 0 for step in _STEPS}
    if fifths > 0:
        for step in _SHARP_ORDER[:fifths]:
            alters[step] = 1
    elif fifths < 0:
        for step in _FLAT_ORDER[:-fifths]:
            alters[step] = -1
    return alters

