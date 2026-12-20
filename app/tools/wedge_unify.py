import os
import sys
import glob
import json
import argparse
import tempfile
from bisect import bisect_right
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
from xml.etree import ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONTENT = os.path.join(ROOT, "content")

EPS_BEATS = 0.75
GROUP_TOL = 1.0
MAX_BARS = 4


@dataclass(frozen=True)
class HairpinEndpoint:
    staff: int
    measure: int
    position: Fraction
    measure_length: Fraction


@dataclass(frozen=True)
class HairpinSpan:
    start: HairpinEndpoint
    stop: HairpinEndpoint
    kind: str
    placement: str
    color: str | None
    niente: bool


def _part_timeline(part):
    div = Fraction(1)
    for measure in part.findall("measure"):
        cursor = peak = Fraction(0)
        directions = []
        for element in measure:
            if element.tag == "attributes" and element.find("divisions") is not None:
                div = Fraction(element.findtext("divisions"))
            elif element.tag == "direction":
                if element.find("direction-type/wedge") is not None:
                    directions.append((element, cursor, div))
            elif element.tag in ("note", "backup", "forward"):
                duration = Fraction(element.findtext("duration") or 0) / div
                if element.tag == "note":
                    if element.find("grace") is not None or element.find("chord") is not None:
                        continue
                cursor += -duration if element.tag == "backup" else duration
                peak = max(peak, cursor)
        yield measure, peak, directions


def _cursor_direction(measure, direction, delta):
    offset = direction.find("offset")
    if len(direction.findall("direction-type")) != 1 or direction.find("sound") is not None:
        moved = ET.Element("direction", direction.attrib)
        for dt in direction.findall("direction-type"):
            if dt.find("wedge") is None:
                continue
            moved.append(deepcopy(dt))
            direction.remove(dt)
        for tag in ("voice", "staff"):
            child = direction.find(tag)
            if child is not None:
                moved.append(deepcopy(child))
        index = list(measure).index(direction)
        measure.insert(index, moved)
    else:
        moved = direction
        moved.remove(offset)
        index = list(measure).index(moved)
    ticks = offset.text.strip().lstrip("+-")
    before, after = ("forward", "backup") if delta > 0 else ("backup", "forward")
    for at, tag in ((index, before), (index + 2, after)):
        movement = ET.Element(tag)
        ET.SubElement(movement, "duration").text = ticks
        measure.insert(at, movement)


def _remove_wedge(measure, direction, mark):
    for dt in direction.findall("direction-type"):
        if mark in list(dt):
            dt.remove(mark)
            if len(dt) == 0:
                direction.remove(dt)
            break
    if direction.find("direction-type") is None and direction.find("sound") is None:
        measure.remove(direction)


def encode_hairpin_cursors(root, *, display=False, native=False):
    if root.find(".//direction-type/wedge") is None:
        return 0, []
    parts = root.findall("part")
    timelines = [list(_part_timeline(part)) for part in parts]
    lengths = defaultdict(Fraction)
    for timeline in timelines:
        for index, (_, length, _) in enumerate(timeline):
            lengths[index] = max(lengths[index], length)
    starts = [Fraction(0)]
    for i in range(len(lengths)):
        starts.append(starts[-1] + lengths[i])

    encoded = 0
    pending = []
    staff_base = 0
    for part, timeline in zip(parts, timelines):
        active = {}
        directions = []

        def event_time(entry):
            direction, cursor, div = entry
            offset = direction.find("offset")
            return cursor + (Fraction(offset.text or 0) / div if offset is not None else Fraction(0))

        for index, (measure, length, entries) in enumerate(timeline):
            for direction, cursor, div in sorted(entries, key=event_time):
                if direction.find("sound") is not None and len(direction.findall("direction-type")) == 1:
                    continue
                offset = direction.find("offset")
                delta = Fraction(offset.text or 0) / div if offset is not None else Fraction(0)
                native_time = starts[index] + cursor + delta
                staff = staff_base + int(direction.findtext("staff") or 1) - 1
                marks = direction.findall("direction-type/wedge")
                directions.append((measure, direction, offset, cursor, div, delta, length))
                if not native or len(marks) != 1 or not 0 <= native_time <= starts[-1]:
                    continue
                bar = min(bisect_right(starts, native_time) - 1, len(lengths) - 1)
                time = native_time - starts[bar]
                endpoint = HairpinEndpoint(staff, bar, time, lengths[bar])
                mark = marks[0]
                kind = mark.get("type")
                key = (staff, mark.get("number") or "1")
                if kind in ("crescendo", "diminuendo"):
                    active[key] = (measure, direction, mark, endpoint, native_time)
                elif kind == "stop" and key in active:
                    a_measure, a_dir, a_mark, begin, begin_time = active.pop(key)
                    if native_time <= begin_time:
                        continue
                    pending.append(HairpinSpan(begin, endpoint, a_mark.get("type"),
                                               a_dir.get("placement") or "below", a_mark.get("color"),
                                               a_mark.get("niente") == "yes" or mark.get("niente") == "yes"))
                    _remove_wedge(a_measure, a_dir, a_mark)
                    _remove_wedge(measure, direction, mark)
        for measure, direction, offset, cursor, div, delta, length in directions:
            if (delta and offset is not None and (display or offset.get("sound") != "no")
                    and 0 <= cursor + delta <= length
                    and direction in list(measure) and direction.find("direction-type/wedge") is not None):
                _cursor_direction(measure, direction, delta * div)
                encoded += 1
        declared = max((int(el.text) for el in part.iter("staves")), default=1)
        used = max((int(note.findtext("staff") or 1) for note in part.iter("note")), default=1)
        staff_base += max(declared, used)
    return encoded, pending


def _native_location(spanner, tag, a, b, voices):
    location = ET.SubElement(ET.SubElement(spanner, tag), "location")
    measure_delta = b.measure - a.measure
    fraction_delta = (b.position - a.position) / 4
    track_delta = voices[b.staff, b.measure] - voices[a.staff, a.measure]
    for key, value in (("voices", track_delta), ("measures", measure_delta),
                       ("fractions", fraction_delta)):
        if value:
            ET.SubElement(location, key).text = (f"{value.numerator}/{value.denominator}"
                                                  if key == "fractions" else str(value))


def insert_native_hairpins(path, spans, staff_count):
    tree = ET.parse(path)
    staves = tree.getroot().findall("Score/Staff")
    if len(staves) != staff_count:
        return False
    measure_lists = [staff.findall("Measure") for staff in staves]
    slots = defaultdict(dict)
    voices = {}
    for span in spans:
        for endpoint in (span.start, span.stop):
            staff, index = endpoint.staff, endpoint.measure
            if staff >= len(measure_lists) or index >= len(measure_lists[staff]):
                return False
            measure = measure_lists[staff][index]
            voice_index = len(measure.findall("voice"))
            measure_length = (Fraction(measure.get("len")) * 4 if measure.get("len") is not None
                              else endpoint.measure_length)
            if voice_index >= 4 or not 0 <= endpoint.position <= measure_length:
                return False
            voices[staff, index] = voice_index
            slots[staff, index].setdefault(endpoint.position, [])
            slots[staff, index].setdefault(measure_length, [])

    for span in spans:
        start, stop = span.start, span.stop
        for tag, a, b in (("next", start, stop), ("prev", stop, start)):
            mark = ET.Element("Spanner", {"type": "HairPin"})
            if tag == "next":
                hairpin = ET.SubElement(mark, "HairPin")
                ET.SubElement(hairpin, "subtype").text = "0" if span.kind == "crescendo" else "1"
                ET.SubElement(hairpin, "placement").text = span.placement
                if span.niente:
                    ET.SubElement(hairpin, "hairpinCircledTip").text = "1"
                if span.color and len(span.color) == 7 and span.color.startswith("#"):
                    rgb = [str(int(span.color[i:i + 2], 16)) for i in (1, 3, 5)]
                    ET.SubElement(hairpin, "lineColor", dict(zip("rgba", [*rgb, "255"])))
            _native_location(mark, tag, a, b, voices)
            slots[a.staff, a.measure][a.position].append(mark)

    for (staff, index), anchors in slots.items():
        measure = measure_lists[staff][index]
        voice = ET.SubElement(measure, "voice")
        position = Fraction(0)
        for at, marks in sorted(anchors.items()):
            if at > position:
                rest = ET.SubElement(voice, "Rest")
                ET.SubElement(rest, "visible").text = "0"
                ET.SubElement(rest, "durationType").text = "quarter"
                duration = (at - position) / 4
                ET.SubElement(rest, "duration").text = f"{duration.numerator}/{duration.denominator}"
            voice.extend(marks)
            position = at
    tree.write(path, encoding="UTF-8", xml_declaration=True)
    return True


def native_hairpin_stats(path_or_root):
    root = path_or_root if isinstance(path_or_root, ET.Element) else ET.parse(path_or_root).getroot()
    counts = dict(total=0, positive=0, collapsed=0, backwards=0, unpaired=0)
    for spanner in root.findall(".//Spanner[@type='HairPin']"):
        if spanner.find("HairPin") is None:
            continue
        counts["total"] += 1
        location = spanner.find("next/location")
        if location is None:
            counts["unpaired"] += 1
            continue
        delta = (int(location.findtext("measures") or 0),
                 Fraction(location.findtext("fractions") or 0))
        key = "positive" if delta > (0, 0) else "backwards" if delta < (0, 0) else "collapsed"
        counts[key] += 1
    return counts


def planned_hairpin_spans(spans):
    return Counter((span.start.staff, span.start.measure, span.start.position / 4,
                    span.stop.staff, span.stop.measure, span.stop.position / 4,
                    "0" if span.kind == "crescendo" else "1") for span in spans)


_NATIVE_REST_LENGTH = {
    name: Fraction(1, 2 ** index)
    for index, name in enumerate(("whole", "half", "quarter", "eighth", "16th", "32nd",
                                  "64th", "128th", "256th", "512th", "1024th"))
}


def native_hairpin_spans(root):
    spans = Counter()
    for staff, staff_node in enumerate(root.findall("Score/Staff")):
        for bar, measure in enumerate(staff_node.findall("Measure")):
            for voice in measure.findall("voice"):
                cursor = Fraction(0)
                for element in voice:
                    if element.tag == "location":
                        if any(int(element.findtext(tag) or 0) for tag in ("staves", "voices", "measures")):
                            break
                        cursor += Fraction(element.findtext("fractions") or 0)
                    elif element.tag == "Rest" and element.findtext("visible") == "0":
                        duration = element.findtext("duration")
                        if duration:
                            cursor += Fraction(duration)
                        else:
                            value = _NATIVE_REST_LENGTH.get(element.findtext("durationType"))
                            if value is None:
                                break
                            dots = int(element.findtext("dots") or 0)
                            cursor += value * (2 - Fraction(1, 2 ** dots))
                    elif element.tag in ("Chord", "Rest", "MeasureRepeat", "Tuplet", "endTuplet"):
                        break
                    elif element.tag == "Spanner" and element.get("type") == "HairPin":
                        shape = element.find("HairPin")
                        location = element.find("next/location")
                        if shape is not None and location is not None:
                            end_staff = staff + int(location.findtext("staves") or 0)
                            end_bar = bar + int(location.findtext("measures") or 0)
                            end_cursor = cursor + Fraction(location.findtext("fractions") or 0)
                            spans[(staff, bar, cursor, end_staff, end_bar, end_cursor,
                                   shape.findtext("subtype") or "0")] += 1
    return spans


def measure_map(part):
    out, t, base = [], 0, None
    for m in part.findall("measure"):
        d = m.findtext("attributes/divisions")
        if d:
            base = int(d)
        num = int(m.get("number"))
        start = t
        for ch in m:
            if ch.tag == "note" and ch.find("chord") is None:
                t += int(ch.findtext("duration") or 0)
            elif ch.tag == "backup":
                t -= int(ch.findtext("duration") or 0)
            elif ch.tag == "forward":
                t += int(ch.findtext("duration") or 0)
        out.append((num, start, t - start, base))
    return out


def scan_part(part):
    mm = measure_map(part)
    beats = [(L / d) if d else 0.0 for _, _, L, d in mm]
    wedges, dyns = [], []
    active = [False] * len(mm)
    opened = {}
    for mi, m in enumerate(part.findall("measure")):
        num = mm[mi][0]
        t = 0
        for ch in m:
            if ch.tag == "direction":
                off = int(ch.findtext("offset") or 0)
                pos = (mi, t + off)
                wt = ch.find("direction-type/wedge")
                dy = ch.find("direction-type/dynamics")
                if dy is not None:
                    nm = (dy.find("dynamics").tag
                          if dy.find("dynamics") is not None else "?")
                    dyns.append(dict(pos=pos, measure=num, name=nm))
                if wt is None:
                    continue
                typ = wt.get("type")
                key = wt.get("number") or "0"
                if typ in ("crescendo", "diminuendo"):
                    opened[key] = dict(kind=typ, s=pos, measure=num, el=ch,
                                       placement=ch.get("placement"))
                elif typ == "stop":
                    o = opened.pop(key, None)
                    if o is None:
                        wedges.append(dict(kind="orphan", s=pos, e=pos,
                                           measure=num, el=ch))
                    else:
                        o = dict(o)
                        o.update(e=pos, stop_el=ch)
                        wedges.append(o)
            elif ch.tag == "note" and ch.find("chord") is None:
                if ch.find("pitch") is not None:
                    active[mi] = True
                t += int(ch.findtext("duration") or 0)
            elif ch.tag == "backup":
                t -= int(ch.findtext("duration") or 0)
            elif ch.tag == "forward":
                t += int(ch.findtext("duration") or 0)
    for o in opened.values():
        o = dict(o)
        o.update(e=None, stop_el=None)
        wedges.append(o)
    return dict(measures=mm, beats=beats, wedges=wedges, dyns=dyns,
                active=active)


def P(pos, div):
    mi, off = pos
    return mi * 1000.0 + (off / float(div)) * 10.0


def wedge_beats(s, e, beats, div):
    (mi_s, off_s), (mi_e, off_e) = s, e
    if mi_e < mi_s:
        return 0.0
    if mi_s == mi_e:
        return (off_e - off_s) / float(div)
    total = beats[mi_s] - off_s / float(div)
    for k in range(mi_s + 1, mi_e):
        total += beats[k]
    total += off_e / float(div)
    return total


def load(path):
    tree = ET.parse(path)
    root = tree.getroot()
    parts = root.findall("part")
    div0 = None
    for m in parts[0].findall("measure"):
        d = m.findtext("attributes/divisions")
        if d:
            div0 = int(d)
            break
    scans = [scan_part(p) for p in parts]
    names = [p.findtext("part-name") or p.get("id") or "P%d" % (i + 1)
             for i, p in enumerate(parts)]
    divs = set()
    for s in scans:
        divs |= {d for _, _, _, d in s["measures"] if d}
    return dict(tree=tree, root=root, parts=parts, scans=scans,
                names=names, div=div0 or 256, mixed=len(divs) > 1)


def _cluster(evs, q):
    groups, cur = [], []
    for e in evs:
        if cur and e[0] - cur[0][0] > GROUP_TOL * q:
            groups.append(cur)
            cur = []
        cur.append(e)
    if cur:
        groups.append(cur)
    return groups


def audit(path):
    doc = load(path)
    div = doc["div"]
    issues = Counter()
    rows = []
    total = 0
    for pi, scan in enumerate(doc["scans"]):
        beats = scan["beats"]
        for w in scan["wedges"]:
            total += 1
            nm = doc["names"][pi]
            if w["kind"] == "orphan":
                issues["孤立stop"] += 1
                rows.append(dict(part=nm, kind="stop", measure=w["measure"],
                                 tag="孤立stop"))
                continue
            if w.get("e") is None:
                issues["未闭合"] += 1
                rows.append(dict(part=nm, kind=w["kind"], measure=w["measure"],
                                 tag="未闭合"))
                continue
            nb = wedge_beats(w["s"], w["e"], beats, div)
            if w["e"] == w["s"] or nb <= 0:
                issues["零长"] += 1
                rows.append(dict(part=nm, kind=w["kind"], measure=w["measure"],
                                 tag="零长"))
            elif nb < EPS_BEATS:
                issues["亚拍"] += 1
                rows.append(dict(part=nm, kind=w["kind"], measure=w["measure"],
                                 tag="亚拍", beats=round(nb, 2)))
            elif nb > MAX_BARS * 4:
                issues["超长"] += 1
                rows.append(dict(part=nm, kind=w["kind"], measure=w["measure"],
                                 tag="超长", beats=round(nb, 1)))
            elif abs(nb - round(nb)) > 0.02:
                issues["非整拍"] += 1
                rows.append(dict(part=nm, kind=w["kind"], measure=w["measure"],
                                 tag="非整拍", beats=round(nb, 2)))

    evs = []
    for pi, scan in enumerate(doc["scans"]):
        for w in scan["wedges"]:
            if w["kind"] in ("crescendo", "diminuendo") and w.get("e") is not None:
                evs.append((P(w["s"], div), pi, w))
    evs.sort(key=lambda x: x[0])
    groups = _cluster(evs, 10.0)
    unsync = 0
    for g in groups:
        if len(g) < 2:
            continue
        lens = {round(wedge_beats(w["s"], w["e"],
                                 doc["scans"][pi]["beats"], div), 2)
                for _, pi, w in g}
        if len(lens) > 1:
            unsync += 1
    return dict(song=os.path.basename(os.path.dirname(path)),
                measures=len(doc["parts"][0].findall("measure")),
                parts=len(doc["parts"]), total=total,
                issues=dict(issues), unsync=unsync, mixed=doc["mixed"],
                rows=rows, groups=len(groups))


def _save(path, tree):
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".wedge-")
    try:
        with os.fdopen(fd, "wb") as stage:
            tree.write(stage, encoding="UTF-8", xml_declaration=True)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--song")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--json")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    files = []
    if args.song:
        files = [p for p in glob.glob(os.path.join(CONTENT, args.song, "*.musicxml"))
                 if "-orig" not in p]
    else:
        for d in sorted(glob.glob(os.path.join(CONTENT, "*"))):
            files += [p for p in glob.glob(os.path.join(d, "*.musicxml"))
                      if "-orig" not in p]

    results = []
    for f in files:
        r = audit(f)
        results.append(r)
        i = r["issues"]
        print(f"{r['song']:22s} 小节{r['measures']:4d} part{r['parts']:3d} "
              f"wedge{r['total']:4d}  亚拍{i.get('亚拍',0):3d} 零长{i.get('零长',0):3d} "
              f"超长{i.get('超长',0):3d} 未闭合{i.get('未闭合',0):3d} "
              f"孤立{i.get('孤立stop',0):3d} 非整拍{i.get('非整拍',0):3d}  "
              f"跨声部不一致{r['unsync']:3d}/{r['groups']:3d}"
              f"{'  [divisions不一致]' if r['mixed'] else ''}")
        if args.detail:
            for row in r["rows"][:40]:
                print("     ", row)
        if args.apply:
            tree = ET.parse(f)
            encoded, _ = encode_hairpin_cursors(tree.getroot())
            if encoded:
                _save(f, tree)
            print(f"      → 已按原时点重编码 {encoded} 个端点")
    if args.json:
        json.dump(results, open(args.json, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
