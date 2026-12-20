from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction

from app.tools import normalize_layout as nl, score_review as sr
from app.score2audio.musicxml_timing import key_alters, span_start_index, timed_elements


def pitches_and_durs(root):
    out = {}
    for idx, part in enumerate(root.findall("part")):
        div = 4
        ms = {}
        for m in part.findall("measure"):
            d = m.find("attributes/divisions")
            if d is not None:
                div = int(d.text)
            pc, dc = Counter(), Counter()
            for n in m.findall("note"):
                p = n.find("pitch")
                if p is not None:
                    pc[(p.findtext("step"), int(float(p.findtext("alter") or 0)),
                        int(p.findtext("octave")))] += 1
                if n.find("chord") is not None:
                    continue
                dur = int(n.findtext("duration") or 0)
                dc[round(round(dur / div * 96) / 96, 6)] += 1
            ms[m.get("number")] = (pc, dc)
        out[idx] = ms
    return out


def percussion_events(root):
    descriptors = {part.get("id"): part for part in root.findall("part-list/score-part")}
    measures = {}
    for index, part in enumerate(root.findall("part")):
        descriptor = descriptors.get(part.get("id"))
        if descriptor is None:
            continue
        slots = {instrument.get("id"): instrument.findtext("midi-unpitched")
                 for instrument in descriptor.findall("midi-instrument")
                 if instrument.find("midi-unpitched") is not None}
        if not slots:
            continue
        default_slot = next(iter(slots.values())) if len(slots) == 1 else ""
        divisions = Fraction(1)
        for measure in part.findall("measure"):
            hits = Counter()
            for note, onset, divisions in timed_elements(measure, divisions):
                if note.tag != "note" or note.find("unpitched") is None:
                    continue
                names = tuple(sorted(slots.get(i.get("id"), f"unmapped:{i.get('id')}")
                                     for i in note.findall("instrument")))
                duration = Fraction(note.findtext("duration") or 0) / divisions
                hits[(note.findtext("staff") or "1", str(onset), str(duration), names or (default_slot,),
                      note.findtext("notehead") or "normal")] += 1
            if hits:
                measures[index, measure.get("number")] = hits
    return measures


def percussion_roundtrip(source, rendered):
    before, after = percussion_events(source), percussion_events(rendered)
    parts = source.findall("part-list/score-part")
    differences = []
    for index, number in sorted(before.keys() | after.keys()):
        original = before.get((index, number), Counter())
        imported = after.get((index, number), Counter())
        if original == imported:
            continue
        label = parts[index].findtext("part-name") if index < len(parts) else str(index)
        differences.append(dict(part=label, measure=number, kind="percussion",
                                only_in_src=sorted((original - imported).elements()),
                                only_in_rt=sorted((imported - original).elements())))
    return differences


def _meter_length(time):
    if time.find("senza-misura") is not None:
        return None
    return sum((Fraction(sum(map(int, beats.text.split("+"))) * 4, int(unit.text))
                for beats, unit in zip(time.findall("beats"), time.findall("beat-type"))),
               Fraction(0)) or None


NOTE_LENGTHS = {
    name: Fraction(4, 2 ** i)
    for i, name in enumerate(("whole", "half", "quarter", "eighth", "16th", "32nd",
                              "64th", "128th", "256th", "512th", "1024th"))
}
NOTE_LENGTHS.update({"breve": Fraction(8), "long": Fraction(16), "maxima": Fraction(32)})
TIMELINE_ERRORS = {"divisions", "invalid_duration", "before_barline", "measure_duration",
                   "part_bar_misalignment", "part_measure_count", "transpose", "no_parts",
                   "invalid_note_type", "part_list_mismatch", "chord_rest"}
TEXT_ERRORS = {"identification_rights", "identification_source", "identification_miscellaneous",
               "encoding_software", "creator_other", "credit_block", "no_defaults",
               "words_garbled", "words_copyright"}


def measure_cursor(m, div, meter):
    cursor = length = Fraction(0)
    last = ("1", "1")
    end, raw, problems = {}, {}, []
    previous_beams = set()
    staff_handoffs = []
    meters = {Fraction(0): meter}
    note_index = 0
    voice_note_counts = Counter(
        (n.findtext("staff") or "1", n.findtext("voice") or "1")
        for n in m.findall("note")
        if n.find("grace") is None and n.find("chord") is None
    )
    for ch in m:
        tag = ch.tag
        if tag == "attributes":
            nd = ch.findtext("divisions")
            if nd is not None:
                div = Fraction(nd)
            time = ch.find("time")
            if time is not None:
                new_meter = _meter_length(time)
                if cursor == 0 or new_meter != meter:
                    meters[cursor] = meter = new_meter
        elif tag == "note":
            note_index += 1
            if ch.find("chord") is not None and ch.find("rest") is not None:
                problems.append(dict(kind="chord_rest", note=note_index,
                                     hint="这一拍有休止被误识别为和弦成员，请对照原谱。"))
                continue
            if ch.find("grace") is not None:
                continue
            if div <= 0:
                problems.append(dict(kind="divisions", note=note_index))
                continue
            key = (ch.findtext("staff") or "1", ch.findtext("voice") or "1")
            dur = Fraction(ch.findtext("duration") or "0") / div
            if dur <= 0:
                problems.append(dict(kind="invalid_duration", note=note_index))
            note_type = ch.findtext("type")
            if note_type and note_type not in NOTE_LENGTHS:
                problems.append(dict(kind="invalid_note_type", note=note_index, value=note_type,
                                     hint=f"MusicXML 不接受音符类型 {note_type!r}"))
            rest = ch.find("rest")
            whole_measure_rest = rest is not None and (
                rest.get("measure") == "yes"
                or note_type == "whole" and voice_note_counts[key] == 1
            )
            written = NOTE_LENGTHS.get(note_type)
            if written is not None and not whole_measure_rest:
                dots = len(ch.findall("dot"))
                written *= 2 - Fraction(1, 2 ** dots)
                actual = ch.findtext("time-modification/actual-notes")
                normal = ch.findtext("time-modification/normal-notes")
                if actual and normal and int(actual) > 0:
                    written *= Fraction(int(normal), int(actual))
                tolerance = 1 / div if actual and normal else 0
                if abs(dur - written) > tolerance:
                    problems.append(dict(kind="written_duration", note=note_index,
                                         duration_quarters=str(dur), written_quarters=str(written)))
            if ch.find("chord") is not None:
                continue
            if cursor < 0:
                problems.append(dict(kind="before_barline", note=note_index,
                                     onset_quarters=str(cursor)))
            continuing = {b.get("number") or "1" for b in ch.findall("beam")
                          if b.text in ("continue", "end")}
            if key[0] != last[0] and key[1] == last[1] and previous_beams & continuing:
                staff_handoffs.append((last, key, cursor))
            previous_beams = {b.get("number") or "1" for b in ch.findall("beam")
                              if b.text in ("begin", "continue")}
            cursor += dur
            last = key
            end[key] = max(end.get(key, 0), cursor)
            raw[key] = raw.get(key, 0) + dur
            length = max(length, cursor)
        elif tag == "backup" and div > 0:
            cursor -= Fraction(ch.findtext("duration") or "0") / div
            previous_beams.clear()
        elif tag == "forward" and div > 0:
            cursor += Fraction(ch.findtext("duration") or "0") / div
            previous_beams.clear()
            key = (ch.findtext("staff") or last[0], ch.findtext("voice") or last[1])
            end[key] = max(end.get(key, 0), cursor)
            length = max(length, cursor)
    for previous, following, beat in reversed(staff_handoffs):
        if end[previous] == beat:
            end[previous] = end[following]
    expected = sum(meters.values()) if all(v is not None for v in meters.values()) else None
    return end, raw, expected, length, div, meter, problems


def sanity(root):
    parts = root.findall("part")
    if not parts or not any(part.find("measure") is not None for part in parts):
        return [dict(kind="no_parts", hint="需要含有小节的 score-partwise MusicXML")]
    issues = []
    from app.score2audio.instruments import part_patch
    from app.score2audio.score import handclap_instruments

    descriptors = {p.get("id"): p for p in root.findall("part-list/score-part")}
    listed_ids = [p.get("id") for p in root.findall("part-list/score-part")]
    present_ids = [p.get("id") for p in parts]
    missing = [pid for pid in present_ids if pid not in descriptors]
    extra = [pid for pid in descriptors if pid not in set(present_ids)]
    duplicated = sorted({pid for pid in listed_ids if listed_ids.count(pid) > 1})
    if not descriptors or missing or extra or duplicated:
        bad_partlist = any(ch.tag.lower() == "partlist" for ch in root)
        hint = ("存在非法元素 <partlist>（应为 <part-list>）：MuseScore 3 导入会直接崩溃，"
                "请改正元素名" if bad_partlist else
                "part-list 与 <part> 不一致（缺失/多余/重复的 score-part）："
                "MuseScore 3 导入会直接崩溃（无报错退出），请先修复")
        issues.append(dict(kind="part_list_mismatch", missing=missing, extra=extra,
                           duplicated=duplicated, hint=hint))
    reference = []
    for part_index, part in enumerate(parts):
        pid = part.get("id")
        div = 0
        meter = Fraction(4)
        has_lyric = False
        prev_syl: dict = {}
        open_slurs = {}
        bare: list = []
        measures = part.findall("measure")
        if part_index and len(measures) != len(reference):
            issues.append(dict(part=pid, kind="part_measure_count", actual=len(measures),
                               expected=len(reference)))
        for index, m in enumerate(measures):
            if at_find_transpose(m):
                issues.append(dict(part=pid, measure=m.get("number"), kind="transpose",
                                   hint="硬规则：男高 8vb 用 clef-octave-change，不用 transpose"))
            end_map, raw_map, expected, length, div, meter, problems = measure_cursor(m, div, meter)
            issues.extend(dict(part=pid, measure=m.get("number"), **problem) for problem in problems)
            if not part_index:
                reference.append(length)
            elif index < len(reference) and length != reference[index]:
                issues.append(dict(part=pid, measure=m.get("number"), kind="part_bar_misalignment",
                                   actual_quarters=str(length), expected_quarters=str(reference[index])))
            staff_end: dict = {}
            for (st, _v), e in end_map.items():
                staff_end[st] = max(staff_end.get(st, 0), e)
            for n in m.findall("note"):
                acc = n.findtext("accidental")
                p = n.find("pitch")
                if acc and p is not None:
                    mapped = {"flat": -1, "sharp": 1, "natural": 0,
                              "double-sharp": 2, "flat-flat": -2}.get(acc)
                    if mapped is not None and mapped != Fraction(p.findtext("alter") or "0"):
                        issues.append(dict(part=pid, measure=m.get("number"),
                                           kind="accidental_mismatch"))
                if n.find("chord") is not None:
                    continue
                key = (n.findtext("staff") or "1", n.findtext("voice") or "1")
                if n.find("lyric") is not None:
                    has_lyric = True
                if n.find("rest") is not None:
                    prev_syl[key] = None
                    open_slurs.pop(key, None)
                    continue
                if n.find("grace") is not None:
                    continue
                active = open_slurs.setdefault(key, set())
                under_slur = bool(active and prev_syl.get(key))
                for slur in n.findall("notations/slur"):
                    number = slur.get("number", "1")
                    if slur.get("type") == "stop":
                        active.discard(number)
                    elif slur.get("type") == "start":
                        active.add(number)
                lyr = n.find("lyric")
                if lyr is not None:
                    extension = lyr.find("extend")
                    prev_syl[key] = ("extend" if extension is not None and extension.get("type") != "stop"
                                     else lyr.findtext("syllabic") or "single")
                    continue
                held = (n.find("tie[@type='stop']") is not None
                        or n.find("notations/tied[@type='stop']") is not None
                        or n.find("notations/slur[@type='stop']") is not None)
                if not held and not under_slur and prev_syl.get(key) not in ("begin", "extend"):
                    bare.append(m.get("number"))
            if m.get("implicit") == "yes" or not expected:
                continue
            for key, e in sorted((end_map or {("1", "1"): length}).items()):
                if e == expected:
                    continue
                if e > expected:
                    kind = "measure_duration"
                    hint = ("游标越过小节线 %s/%s：引擎会把该小节之后的整条时间线推后"
                            % (e, expected))
                    if not m.findall("backup") and len(end_map) > 1:
                        hint += ("；本小节没有任何 <backup> 却有 %s 个声部，"
                                 "后写的声部被排在时间线后面 —— 若本应同时发声，"
                                 "缺的是 <backup> 而不是休止" % len(end_map))
                elif staff_end.get(key[0]) != expected:
                    kind = "measure_duration"
                    hint = "整条谱表只走到 %s/%s" % (staff_end.get(key[0]), expected)
                else:
                    kind = "voice_not_padded"
                    hint = ("小节时间线完整（同谱表其它声部走到 %s），本声部缺到小节线的"
                            "休止 —— 纯记谱形式，不影响播放" % staff_end.get(key[0]))
                issues.append(dict(part=pid, measure=m.get("number"),
                                   kind=kind, staff_voice=list(key),
                                   end=str(e), sum=str(raw_map.get(key, 0)), expected=str(expected),
                                   hint=hint))
        if div <= 0:
            issues.append(dict(part=pid, kind="divisions", hint="divisions 缺失/<=0"))
        playback = part_patch(descriptors[pid], lyrics=has_lyric) if pid in descriptors else None
        if not has_lyric and not isinstance(playback, int) and not handclap_instruments(descriptors.get(pid)):
            issues.append(dict(part=pid, kind="no_lyric", hint="人声声部缺歌词"))
        if bare and has_lyric and not isinstance(playback, int):
            issues.append(dict(part=pid, kind="lyric_gap", count=len(bare),
                               measures=bare[:20],
                               hint="这些音既无 lyric 也无 tie/slur/begin 承接，会被引擎并进前一个音节"
                                    "当 melisma（听感＝滑音/少字）。真一字多音请在首音写 "
                                    "<syllabic>begin</syllabic> 或 <extend/>"))
    return issues


STEP_SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
VOCAL_BAND = {"soprano": (57, 79), "alto": (53, 74), "tenor": (48, 70),
              "baritone": (45, 67), "bass": (40, 64)}
MISSING_8VB = {"tenor": 66, "baritone": 62, "bass": 60}
ROLE_KEYS = [("soprano", ("soprano", "女高", "sop")),
             ("alto", ("alto", "女低", "女中")),
             ("tenor", ("tenor", "男高")),
             ("baritone", ("baritone", "男中", "bary")),
             ("bass", ("bass", "男低"))]
ROLE_ABBR = {"soprano": re.compile(r"(?<![a-z])s\."), "alto": re.compile(r"(?<![a-z])a\.")}


def _sounding(pitch, oct_change):
    return (STEP_SEMI[pitch.findtext("step")] + int(float(pitch.findtext("alter") or 0))
            + (int(pitch.findtext("octave")) + 1) * 12 + 12 * (oct_change or 0))


def part_sounding(root, part):
    names = {p.get("id"): (p.findtext("part-name") or p.findtext("part-abbreviation") or "")
             for p in root.findall("part-list/score-part")}
    from app.score2audio.musicxml_timing import clef_at, clef_octave, clef_schedule, inherit_clefs, timed_elements

    clefs, divisions, out = {}, Fraction(1), []
    for m in part.findall("measure"):
        timing = list(timed_elements(m, divisions))
        changes = clef_schedule(timing)
        for n, at, divisions in timing:
            if n.tag != "note" or n.find("rest") is not None or n.find("grace") is not None:
                continue
            p = n.find("pitch")
            if p is not None:
                clef = clef_at(clefs, changes, int(n.findtext("staff") or 1), at)
                sign = clef.findtext("sign") if clef is not None else None
                oct_change = clef_octave(clef)
                out.append((m.get("number"), _sounding(p, oct_change), sign, oct_change))
        inherit_clefs(clefs, changes)
    return names.get(part.get("id"), ""), out


def role_of(name):
    lower = name.lower()
    def matches(role):
        keys = next(keys for r, keys in ROLE_KEYS if r == role)
        return any(k in lower for k in keys) or (role in ROLE_ABBR and bool(ROLE_ABBR[role].search(lower)))
    return next((r for r, _ in ROLE_KEYS if matches(r)), None)


def range_audit(root):
    issues = []
    for part in root.findall("part"):
        pid = part.get("id")
        name, seq = part_sounding(root, part)
        name = name.lower()
        role = role_of(name)
        if role is None or "piano" in name:
            continue
        band = VOCAL_BAND[role]
        midi = [x[1] for x in seq]
        if len(midi) < 8:
            continue
        ms = sorted(midi)
        med = ms[len(ms) // 2]
        seen_oc = {x[3] for x in seq}
        seen_sign = {x[2] for x in seq}
        no8 = role in MISSING_8VB and 0 in seen_oc and not any(v for v in seen_oc if v) \
            and "G" in seen_sign and med > MISSING_8VB[role]
        if no8:
            issues.append(dict(part=pid, kind="missing_8vb_suspect", role=role,
                               median_midi=med, clef="".join(sorted(str(s) for s in seen_sign)),
                               hint=f"{role} 用高音谱号但无 clef-octave-change，发声中位 {med} 已在女高区："
                                    "看裁切图确认后在 MusicXML 为 G 谱号设置 clef-octave-change=-1，不要动 <pitch>"))
        if not (band[0] - 2 <= med <= band[1] + 2) and not no8:
            issues.append(dict(part=pid, kind="part_octave_suspect", role=role,
                               median_midi=med, band=list(band),
                               clef="".join(f"{s}" for s in {x[2] for x in seq}),
                               clef_oct_change=sorted({x[3] for x in seq}),
                               hint=f"{role} 发声中位 MIDI={med} 越出常用域 {band}：多半是整声部"
                                    "八度写错（记谱照原件符头位置，八度交给 clef-octave-change），"
                                    "必须回原件 PDF 看裁切图确认"))
        iso = [i for i in range(1, len(midi) - 1)
               if abs(midi[i] - midi[i - 1]) >= 11 and abs(midi[i] - midi[i + 1]) >= 11
               and abs(midi[i] - med) >= 10]
        if iso:
            issues.append(dict(part=pid, kind="isolated_octave", count=len(iso),
                               notes=[seq[i][0] for i in iso][:20], median_midi=med,
                               hint="与前后音均相差≈八度且离本声中位≥10 半音，疑似转写八度错"
                                    "（先出裁切图人工确认，不要批量改）"))
    return issues


SUDDEN_DYNAMIC_PREFIX = re.compile(r"(?:\([pfmszrf]+\)\s*)?sub(?:ito)?\.?", re.IGNORECASE)
LYRIC_VERSE_ALIAS = re.compile(r"part\d+verse(\d+)", re.IGNORECASE)


def text_audit(root):
    issues = []
    if root.find("credit") is not None:
        issues.append(dict(kind="credit_block",
                           hint="<credit> 会在谱面另排字块（常与标题叠字），删除"))
    ident = root.find("identification")
    if ident is not None:
        for tag in ("rights", "source", "miscellaneous"):
            if ident.find(tag) is not None:
                issues.append(dict(kind="identification_" + tag,
                                   hint=f"<{tag}> 属版权/来源信息，谱面只留歌名与作者"))
        enc = ident.find("encoding")
        if enc is not None and any(enc.find(tag) is not None
                                   for tag in ("software", "encoding-description", "encoder")):
            issues.append(dict(kind="encoding_software", hint="制谱软件/转写工具署名，删除"))
        for cr in ident.findall("creator"):
            if (cr.get("type") or "composer") not in ("composer", "lyricist"):
                issues.append(dict(kind="creator_other", ctype=cr.get("type"),
                                   text=(cr.text or "").strip()[:40],
                                   hint="只保留作曲/作词署名（arranger/制谱/录音等去掉）"))
    for w in root.iter("words"):
        t = (w.text or "").strip()
        if nl._garbled(t):
            issues.append(dict(kind="words_garbled", text=t[:24],
                               hint="编码事故/空文字，normalize_layout 会删"))
        elif nl.META_PAT.search(t):
            issues.append(dict(kind="words_copyright", text=t[:24],
                               hint="版权/制谱/编配类署名（含中文「谱吧制谱」「郑健编配」这种），"
                                    "谱面只留歌名与作者 → normalize_layout --apply 会删"))
        elif not nl.MUSICAL.match(t) and not nl.CJK_OR_CYR.search(t) and not SUDDEN_DYNAMIC_PREFIX.fullmatch(t):
            issues.append(dict(kind="words_unknown", text=t[:24],
                               hint="不在速度/力度词表里的非歌词文字：看原件复核后再决定保留或改写，"
                                    "不自动删"))
    if root.find("defaults") is None:
        issues.append(dict(kind="no_defaults",
                           hint="缺统一版式：跑 python -m app.tools.normalize_layout <xml> --apply"))
    return issues


def at_find_transpose(m):
    return m.find("attributes/transpose") is not None


def wedge_and_tuplet_audit(part, vocal_wedges=None):
    issues = []
    pid = part.get("id")
    divisions = Fraction(1)
    beginning = Fraction(0)
    open_wedges = {}
    open_tuplets = {}
    open_slurs = defaultdict(list)
    closed_wedges = defaultdict(list)
    for index, measure in enumerate(part.findall("measure")):
        number = measure.get("number")
        try:
            timeline = list(timed_elements(measure, divisions))
        except (ValueError, ZeroDivisionError):
            break
        if timeline:
            divisions = timeline[-1][2]
        length = Fraction(0)
        wedges = []
        slurs = []
        words_seen = set()
        signs = defaultdict(set)
        prefixes = []
        for node, at, units in timeline:
            if node.tag in ("forward", "note"):
                length = max(length, at + Fraction(node.findtext("duration") or 0) / units)
            if node.tag == "direction":
                try:
                    offset = Fraction(node.findtext("offset") or 0) / units
                except (ValueError, ZeroDivisionError):
                    if node.find("direction-type/wedge") is not None:
                        issues.append(dict(part=pid, measure=number, kind="wedge_anchor_review", hint="力度线的 offset 无效"))
                    continue
                staff = node.findtext("staff", "1")
                at_mark = at + offset
                voice = node.findtext("voice", "")
                side = node.get("placement")
                for group in node.findall("direction-type/dynamics"):
                    if group.get("print-object") != "no":
                        signs[staff, voice, side, at_mark].update(sign.tag for sign in group if sign.tag != "other-dynamics")
                for marker in node.findall("direction-type/wedge"):
                    wedges.append((at_mark, staff, voice, side, marker))
                for word in node.findall("direction-type/words"):
                    text = " ".join("".join(word.itertext()).split())
                    key = (at + offset, staff, text.casefold())
                    if not text or word.get("print-object") == "no":
                        continue
                    if SUDDEN_DYNAMIC_PREFIX.fullmatch(text):
                        prefixes.append((staff, voice, side, at_mark, text))
                    if key in words_seen:
                        issues.append(dict(part=pid, measure=number, kind="duplicate_score_words", staff=staff,
                                           start_quarter=str(at + offset), hint=f"同一谱表和拍点重复出现「{text}」"))
                    words_seen.add(key)
            if node.tag != "note":
                continue
            lane = (node.findtext("staff", "1"), node.findtext("voice", "1"))
            for marker in node.findall("notations/slur"):
                slurs.append((at, node.find("grace") is None, lane, marker))
            if node.find("chord") is not None or node.find("grace") is not None:
                continue
            if node.find("time-modification") is None:
                for key, state in open_tuplets.items():
                    if key[:2] == lane:
                        state[1] = True
            for marker in node.findall("notations/tuplet"):
                key = (*lane, marker.get("number", "1"))
                if marker.get("type") == "start":
                    open_tuplets[key] = [number, node.find("time-modification") is None]
                elif marker.get("type") == "stop" and key in open_tuplets:
                    start, ordinary = open_tuplets.pop(key)
                    if ordinary or start != number:
                        issues.append(dict(part=pid, measure=start, end_measure=number, kind="tuplet_span_review",
                                           hint="连音组跨小节或包含常规时值，请核对原谱括号、符梁及组内时值"))
        for (staff, voice, side, at), kinds in signs.items():
            if len(kinds) > 1:
                issues.append(dict(part=pid, measure=number, kind="conflicting_dynamics", staff=staff, voice=voice,
                                   start_quarter=str(at), hint=f"同一谱表、声部和拍点有 {', '.join(sorted(kinds))}，请核对原谱"))
        for staff, voice, side, at, text in prefixes:
            if not any(kinds and lane == staff and (not lane_voice or not voice or lane_voice == voice) and
                       (not placement or not side or placement == side) and abs(tick - at) <= 1
                       for (lane, lane_voice, placement, tick), kinds in signs.items()):
                issues.append(dict(part=pid, measure=number, kind="unpaired_dynamic_text", staff=staff, voice=voice,
                                   start_quarter=str(at), hint=f"「{text}」附近没有力度记号，请核对原谱是否漏录"))
        for at, _, (staff, voice), marker in sorted(slurs, key=lambda entry: entry[:2]):
            edge = marker.get("type")
            candidates = open_slurs[marker.get("number", "1")]
            if edge == "start":
                candidates.append(((index, staff, voice), number, beginning + at, at))
            elif edge == "stop":
                match = span_start_index([anchor for anchor, *_ in candidates], "slur", (index, staff, voice))
                if match is None:
                    continue
                (start_index, start_staff, start_voice), start, time, start_at = candidates.pop(match)
                duration = beginning + at - time
                if index - start_index >= 4 and duration >= 12:
                    issues.append(dict(part=pid, measure=start, end_measure=number, kind="slur_span_review",
                                       staff=start_staff, voice=start_voice, start_quarter=str(start_at), end_quarter=str(at),
                                       hint=f"圆滑线跨度为 {duration} 四分拍，请在原谱核对是否延续同一乐句"))
        for at, staff, voice, placement, marker in sorted(wedges, key=lambda entry: entry[0]):
            key = (staff, marker.get("number", "1"))
            edge = marker.get("type")
            time = beginning + at
            if at < 0 or at > length:
                issues.append(dict(part=pid, measure=number, kind="wedge_anchor_review",
                                   hint=f"力度线端点落在小节之外（{at} / {length} 四分拍）"))
            if edge in ("crescendo", "diminuendo"):
                if key in open_wedges:
                    old_number, *_ = open_wedges[key]
                    issues.append(dict(part=pid, measure=old_number, end_measure=number, kind="wedge_endpoint_review",
                                       hint="同编号力度线尚未闭合就重新开始"))
                open_wedges[key] = (number, index, time, at, edge, voice, placement)
            elif edge == "stop":
                previous = open_wedges.pop(key, None)
                if previous is None:
                    issues.append(dict(part=pid, measure=number, kind="wedge_endpoint_review", hint="力度线终点缺少对应的起点"))
                    continue
                start, start_index, start_time, start_at, mark, voice, placement = previous
                duration = time - start_time
                details = dict(staff=staff, start_quarter=str(start_at), end_quarter=str(at),
                               duration_quarters=str(duration), mark=mark)
                if duration <= 0 or (index - start_index >= 3 and duration >= 8):
                    issues.append(dict(part=pid, measure=start, end_measure=number, kind="wedge_span_review",
                                       hint=f"力度线跨度为 {duration} 四分拍，请核对原谱收束位置", **details))
                elif duration <= Fraction(1, 2):
                    issues.append(dict(part=pid, measure=start, end_measure=number, kind="wedge_short_review",
                                       hint=f"力度线仅 {duration} 四分拍，请分辨原谱短力度线与重音符号", **details))
                if vocal_wedges is not None and duration > 0:
                    vocal_wedges[start_index].append((pid, start, number, start_at, duration, mark, staff))
                if duration > 0:
                    closed_wedges[staff].append((start_time, time, start, number, start_at, mark, voice, placement))
        beginning += length
    for number, *_ in open_wedges.values():
        issues.append(dict(part=pid, measure=number, kind="wedge_endpoint_review", hint="力度线起点缺少对应的终点"))
    for staff, spans in closed_wedges.items():
        active = []
        for span in sorted(spans, key=lambda item: item[0]):
            start, _, bar, stop, at, mark, voice, placement = span
            active = [other for other in active if other[1] > start]
            if any((not voice or not other[6] or voice == other[6]) and
                   (not placement or not other[7] or placement == other[7]) for other in active):
                issues.append(dict(part=pid, measure=bar, end_measure=stop, staff=staff, kind="wedge_overlap_review",
                                   start_quarter=str(at), mark=mark, hint="同一谱表的力度线在拍点上重叠，请核对是否重复识别"))
            active.append(span)
    return issues


def _lyric_entry_key(lyric):
    text = "".join((node.text or "").strip() for node in lyric.findall("text"))
    extend = lyric.find("extend")
    return text, (extend.get("type", "") if extend is not None else ""), (lyric.findtext("syllabic") or "").strip()


def _consecutive_runs(items):
    runs = []
    for item in sorted(items):
        if runs and item[0] == runs[-1][-1][0] + 1:
            runs[-1].append(item)
        else:
            runs.append([item])
    return runs


def _part_lyric_row_duplicates(part):
    pid = part.get("id")
    divisions = Fraction(1)
    buckets = defaultdict(list)
    for index, measure in enumerate(part.findall("measure")):
        number = measure.get("number")
        try:
            timeline = list(timed_elements(measure, divisions))
        except (ValueError, ZeroDivisionError):
            break
        if timeline:
            divisions = timeline[-1][2]
        lanes = defaultdict(list)
        for node, at, _ in timeline:
            if node.tag != "note":
                continue
            staff = node.findtext("staff") or "1"
            voice = node.findtext("voice") or "1"
            for lyric in node.findall("lyric"):
                text, extension, syllabic = _lyric_entry_key(lyric)
                if not text:
                    continue
                placement = lyric.get("placement") or ""
                verse = lyric.get("number") or "1"
                lanes[(staff, placement, voice, verse)].append((at, (text, extension, syllabic)))
        groups = defaultdict(list)
        for (staff, placement, voice, verse), entries in lanes.items():
            if not entries:
                continue
            groups[(staff, placement, tuple(entries))].append((voice, verse))
        for (staff, placement, entries), names in groups.items():
            if len(names) < 2:
                continue
            lanes_label = ", ".join(f"v{voice}/verse{verse}" for voice, verse in sorted(names))
            buckets[(staff, placement, lanes_label)].append((index, number))
    issues = []
    for (staff, placement, lanes_label), places in buckets.items():
        for run in _consecutive_runs(places):
            first, last = run[0], run[-1]
            item = dict(part=pid, measure=first[1], kind="duplicate_lyric_row", staff=staff,
                        placement=placement, lanes=lanes_label,
                        hint=f"谱表 {staff} 的 {lanes_label} 唱词逐拍相同，排谱会叠成多行")
            if last[0] != first[0]:
                item["end_measure"] = last[1]
            issues.append(item)
    return issues


def _staff_count(part):
    counts = [int(staves.text) for staves in part.iter("staves") if (staves.text or "").strip().isdigit()]
    return max([1, *counts])


def _timed_lyric_set(part, measure, divisions):
    result = set()
    timeline = list(timed_elements(measure, divisions))
    for node, at, _ in timeline:
        if node.tag != "note":
            continue
        for lyric in node.findall("lyric"):
            text, extension, syllabic = _lyric_entry_key(lyric)
            if text:
                result.add((at, lyric.get("placement") or "", text, extension, syllabic))
    return result, (timeline[-1][2] if timeline else divisions)


def _cross_part_lyric_row_duplicates(root):
    parts = [part for part in root.findall("part") if part.find(".//lyric") is not None]
    if len(parts) != 2 or any(_staff_count(part) != 1 for part in parts):
        return []
    divisions = [Fraction(1), Fraction(1)]
    places = []
    measures = [part.findall("measure") for part in parts]
    for index, (upper, lower) in enumerate(zip(*measures)):
        try:
            upper_set, divisions[0] = _timed_lyric_set(parts[0], upper, divisions[0])
            lower_set, divisions[1] = _timed_lyric_set(parts[1], lower, divisions[1])
        except (ValueError, ZeroDivisionError):
            break
        if upper_set & lower_set:
            places.append((index, upper.get("number")))
    issues = []
    for run in _consecutive_runs(places):
        first, last = run[0], run[-1]
        item = dict(kind="duplicate_lyric_row", scope="across_parts", measure=first[1],
                    parts=[part.get("id") for part in parts],
                    hint=f"{parts[0].get('id')} 与 {parts[1].get('id')} 单谱表唱词逐拍相同，压缩双谱表排谱会重复印出歌词行")
        if last[0] != first[0]:
            item["end_measure"] = last[1]
        issues.append(item)
    return issues


def _tempo_direction_duplicates(root):
    marks = defaultdict(lambda: defaultdict(set))
    for part in root.findall("part"):
        pid = part.get("id")
        divisions = Fraction(1)
        for index, measure in enumerate(part.findall("measure")):
            try:
                timeline = list(timed_elements(measure, divisions))
            except (ValueError, ZeroDivisionError):
                break
            if timeline:
                divisions = timeline[-1][2]
            for node, at, units in timeline:
                if node.tag != "direction" or node.get("print-object") == "no":
                    continue
                metro = node.find("direction-type/metronome")
                sound = node.find("sound")
                if metro is None and not (sound is not None and sound.get("tempo")):
                    continue
                try:
                    offset = Fraction(node.findtext("offset") or 0) / units
                except (ValueError, ZeroDivisionError):
                    offset = Fraction(0)
                tempo_value = node.findtext("direction-type/metronome/per-minute") if metro is not None else None
                if not tempo_value and sound is not None:
                    tempo_value = sound.get("tempo")
                label = " / ".join(
                    " ".join("".join(word.itertext()).split())
                    for word in node.findall("direction-type/words")
                    if "".join(word.itertext()).strip()
                ) or f"tempo={tempo_value}"
                marks[(index, at + offset, label)][pid].add(measure.get("number"))
    issues = []
    for (index, at, label), parts in sorted(marks.items(), key=lambda item: (item[0][0], item[0][1], item[0][2])):
        if len(parts) < 2:
            continue
        numbers = sorted({number for values in parts.values() for number in values}, key=str)
        issues.append(dict(kind="duplicate_tempo_across_parts", measure=numbers[0],
                           start_quarter=str(at), text=label, parts=sorted(parts),
                           hint=f"第 {index + 1} 小节同一拍点多个声部重复速度方向「{label}」（{', '.join(sorted(parts))}），渲染前应去重"))
    return issues


def notation_audit(root):
    issues = []
    vocal_wedges = defaultdict(list)
    used_bars = set()
    total_bars = 0
    for part in root.findall("part"):
        pid = part.get("id")
        issues.extend(wedge_and_tuplet_audit(part, vocal_wedges if part.find(".//lyric") is not None else None))
        issues.extend(_part_lyric_row_duplicates(part))
        verse_spellings = defaultdict(dict)
        endpoints = {}
        measures = part.findall("measure")
        total_bars = max(total_bars, len(measures))
        has_notes = False
        for index, m in enumerate(measures):
            number = m.get("number")
            for n in m.findall("note"):
                if n.find("pitch") is not None or n.find("unpitched") is not None:
                    used_bars.add(index)
                    has_notes = True
                voice = n.findtext("voice") or "1"
                staff = n.findtext("staff") or "1"
                seen_verses = set()
                for lyric in n.findall("lyric"):
                    verse = lyric.get("number") or "1"
                    match = LYRIC_VERSE_ALIAS.fullmatch(verse)
                    canonical = match[1] if match else verse
                    side = lyric.get("placement", "")
                    key = (staff, voice, side, canonical)
                    verse_spellings[key].setdefault(verse, number)
                    if key in seen_verses:
                        issues.append(dict(part=pid, measure=number, kind="duplicate_lyric_on_note", staff=staff,
                                           voice=voice, hint=f"同一音符有两个第 {canonical} 段唱词，请核对原谱"))
                    seen_verses.add(key)
                    if n.find("rest") is not None and any((text.text or "").strip() for text in lyric.findall("text")):
                        issues.append(dict(part=pid, measure=number, kind="lyric_on_rest", staff=staff, voice=voice,
                                           hint="唱词挂在休止符上，请回看原件音符和唱词位置"))
                for tag in ("slur", "tuplet", "ornaments/wavy-line"):
                    for mark in n.findall(f"notations/{tag}"):
                        key = (tag, mark.get("number") or "1")
                        endpoints.setdefault(key, {"start": [], "stop": []})
                        if mark.get("type") in endpoints[key]:
                            endpoints[key][mark.get("type")].append(number)
                for mark in n.findall("beam"):
                    edge = {"begin": "start", "end": "stop"}.get(mark.text)
                    if edge:
                        key = ("beam", voice, mark.get("number") or "1")
                        endpoints.setdefault(key, {"start": [], "stop": []})[edge].append(number)
            for direction in m.findall("direction"):
                for mark in direction.findall("direction-type/pedal"):
                    edge = {"start": "start", "sostenuto": "start", "resume": "start", "stop": "stop",
                            "discontinue": "stop"}.get(mark.get("type"))
                    if edge:
                        key = ("pedal", direction.findtext("staff") or "1", mark.get("number") or "1")
                        endpoints.setdefault(key, {"start": [], "stop": []})[edge].append(number)
            for path, kinds, label in (
                ("direction/direction-type/octave-shift", {"up", "down"}, "octave-shift"),
                ("note/notations/ornaments/tremolo", {"start"}, "双音震音"),
                ("note/notations/ornaments/wavy-line", {"start"}, "延伸颤音线"),
                ("note/notations/glissando", {"start"}, "glissando"),
                ("note/notations/slide", {"start"}, "slide"),
            ):
                if any(mark.get("type") in kinds for mark in m.findall(path)):
                    issues.append(dict(part=pid, measure=number, kind="playback_symbol_review",
                                       symbol=label, hint="核对原件与 MIDI/音频的实际处理"))
        if len(measures) >= 20 and not has_notes:
            issues.append(dict(part=pid, kind="empty_part_source_review", total_bars=len(measures),
                               hint="全声部没有音符，核对原件是整段休止还是未识别"))
        for (staff, voice, _, verse), spellings in verse_spellings.items():
            if len(spellings) > 1:
                where = list(spellings.values())
                issues.append(dict(part=pid, measure=where[0], end_measure=where[-1], kind="split_lyric_verse_alias",
                                   staff=staff, voice=voice, hint=f"第 {verse} 段混用 {', '.join(spellings)}，可能被排成两行"))
        for key, edges in endpoints.items():
            if len(edges["start"]) != len(edges["stop"]):
                starts, stops = Counter(edges["start"]), Counter(edges["stop"])
                issues.append(dict(part=pid, kind="notation_endpoints", symbol=key[0],
                                   starts=list((starts - stops).elements()),
                                   stops=list((stops - starts).elements()),
                                   hint="起止数量不同，核对相应记号的起点和终点"))
    for row in vocal_wedges.values():
        for pid, start, stop, at, length, mark, staff in row:
            peers = [entry for entry in row if entry[0] != pid and abs(entry[3] - at) <= Fraction(1, 4)]
            if len({entry[0] for entry in peers}) < 2:
                continue
            consensus = Counter((entry[4], entry[5]) for entry in peers).most_common(1)[0]
            (expected_length, expected_mark), count = consensus
            if count != len(peers) or (mark == expected_mark and abs(expected_length - length) < Fraction(1, 2)):
                continue
            issues.append(dict(part=pid, measure=start, end_measure=stop, kind="wedge_voice_review", staff=staff,
                               start_quarter=str(at), duration_quarters=str(length), mark=mark,
                               peers=sorted({entry[0] for entry in peers}),
                               hint=f"相邻声部在同一拍点为 {expected_mark}（{expected_length} 四分拍），请按原谱分别查看"))
    if total_bars >= 20 and len(used_bars) * 5 < total_bars:
        issues.append(dict(kind="sparse_score_source_review", sounding_bars=len(used_bars), total_bars=total_bars,
                           hint=f"{len(used_bars)}/{total_bars} 小节有音符，请核对是否仍是转录占位稿"))
    issues.extend(_cross_part_lyric_row_duplicates(root))
    issues.extend(_tempo_direction_duplicates(root))
    return issues


ANALYSIS_RANGES = {"soprano": (60, 81), "alto": (55, 76), "tenor": (48, 69),
                   "baritone": (43, 64), "bass": (40, 62), "piano": (21, 108)}


def analysis_role_of(name):
    n = (name or "").lower()
    for k in ANALYSIS_RANGES:
        if k in n:
            return k
    for k, kw in (("soprano", ("女高", "sop")), ("alto", ("女中",)), ("tenor", ("男高",)),
                  ("baritone", ("男中",)), ("bass", ("男低",)), ("piano", ("钢琴", "piano"))):
        if any(w in n for w in kw):
            return k
    return "unknown"


def analyze(xml_path):
    root = ET.parse(xml_path).getroot()
    from app.score2audio.score import load
    sc = load(xml_path, unfold=False)
    structure = defaultdict(list)
    for finding in sanity(root):
        if finding["kind"] in TIMELINE_ERRORS:
            structure[finding.get("part")].append(finding)
    names = {p.get("id"): (p.findtext("part-name") or "")
             for p in root.findall("part-list/score-part")}
    report = {}
    prev_vert = {}
    for part in root.findall("part"):
        pid = part.get("id")
        role = analysis_role_of(names.get(pid, pid))
        flags = structure[pid].copy()
        fifths = 0
        last = None
        parsed = iter(sc.parts[pid].notes)
        ties = {}
        for bar, m in enumerate(part.findall("measure")):
            mno = m.get("number")
            for at in m.findall("attributes"):
                if at.find("key/fifths") is not None:
                    fifths = int(at.findtext("key/fifths"))
            ka = key_alters(fifths)
            acc_state = {}
            onsets = {}
            for n in m.findall("note"):
                played = next(parsed)
                p = n.find("pitch")
                if p is None:
                    continue
                step = p.findtext("step")
                octv = int(p.findtext("octave"))
                alter = int(float(p.findtext("alter") or 0))
                staff = played.staff
                key = (staff, step, octv)
                if n.find("accidental") is not None:
                    acc_state[key] = alter
                exp = acc_state.get(key, ka[step])
                acc_el = n.findtext("accidental")
                tie_key = (staff, played.voice, played.midi)
                continuation = (played.tie_stop
                                and abs(ties.pop(tie_key, float('inf')) - played.on) < 1e-6)
                if played.tie_start:
                    ties[tie_key] = played.on + played.dur
                if acc_el:
                    mapped = {"flat": -1, "sharp": 1, "natural": 0,
                              "double-sharp": 2, "flat-flat": -2}.get(acc_el)
                    if mapped is not None and mapped != alter:
                        flags.append(dict(measure=mno, kind="accidental_mismatch",
                                          note="%s%d" % (step, octv), alter=alter,
                                          accidental=acc_el,
                                          hint="显式记号与音高 alter 不符（编码错误）"))
                elif alter != exp and not continuation:
                    flags.append(dict(measure=mno, kind="accidental_expected_on_page",
                                      note="%s%s%d" % (step, "#" * alter or "b" * -alter, octv),
                                      expected_alter=exp,
                                      hint="相对调号/小节状态需临时记号：读扫描件时此处应能看到升降/还原号（视觉佐证）"))
                md = played.midi
                lo, hi = ANALYSIS_RANGES.get(role, (21, 108))
                if not lo <= md <= hi:
                    flags.append(dict(measure=mno, kind="range", note="%s%d" % (step, octv),
                                      midi=md, role=role))
                if played.grace or n.find("chord") is not None:
                    continue
                if role != "piano" and last is not None and last[0] == staff and abs(md - last[1]) > 12:
                    flags.append(dict(measure=mno, kind="leap", semitones=md - last[1],
                                      note="%s%d" % (step, octv)))
                last = (staff, md)
                if bar < len(sc.bars):
                    onsets.setdefault(round(played.on - sc.bars[bar], 6), md)
            prev_vert[(pid, mno)] = onsets
        report[pid] = dict(role=role, name=names.get(pid, ""), flags=flags)
    par = []
    pids = [p for p in report if report[p]["role"] != "piano"]
    for i in range(len(pids) - 1):
        a, b = pids[i], pids[i + 1]
        ma = {m: v for (pp, m), v in prev_vert.items() if pp == a}
        mb = {m: v for (pp, m), v in prev_vert.items() if pp == b}
        for m in sorted(set(ma) & set(mb)):
            common = sorted(set(ma[m]) & set(mb[m]))
            for k in range(len(common) - 1):
                o1, o2 = common[k], common[k + 1]
                i1 = (ma[m][o1] - mb[m][o1]) % 12
                i2 = (ma[m][o2] - mb[m][o2]) % 12
                if i1 in (0, 7) and i2 == i1 and ma[m][o1] != ma[m][o2]:
                    par.append(dict(measure=m, parts=[a, b], interval=i1,
                                    hint="平行五度/八度：和声走向疑误，复核读法"))
    return dict(parts=report, parallels=par)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("xml")
    ap.add_argument("-o", "--out", default=None)
    ap.add_argument("--analysis-out", default=None)
    ap.add_argument("--static", action="store_true",
                    help="只跑静态自检（文本最小化/版式/音域/时值），不启动 MuseScore 往返")
    ap.add_argument("--publish", action="store_true", help="检查发布所需的时间线完整性")
    a = ap.parse_args()
    xml = os.path.abspath(a.xml)
    if a.analysis_out:
        rep = analyze(xml)
        target = os.path.abspath(a.analysis_out)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=1)
        n = sum(len(v["flags"]) for v in rep["parts"].values()) + len(rep["parallels"])
        for pid, v in rep["parts"].items():
            print("%-10s %-9s flags=%d" % (pid, v["role"], len(v["flags"])))
        print("parallels:", len(rep["parallels"]), " 总可疑:", n)
        print("已写:", target)
        return 0
    out = os.path.abspath(a.out or os.path.join(sr.ROOT, "runtime", "editor", "wash",
                                                os.path.splitext(os.path.basename(xml))[0],
                                                "compat"))
    os.makedirs(out, exist_ok=True)
    root = ET.parse(xml).getroot()
    issues = sanity(root) + notation_audit(root) + text_audit(root) + range_audit(root)
    if a.static or a.publish:
        hard = TIMELINE_ERRORS | TEXT_ERRORS
        rep = dict(xml=xml, issues=issues, diffs=[], static=True,
                   hard=[i for i in issues if i.get("kind") in hard])
        with open(os.path.join(out, "compat.json"), "w", encoding="utf-8") as fh:
            json.dump(rep, fh, ensure_ascii=False, indent=1)
        print("自检分类:", dict(Counter(i["kind"] for i in issues)))
        for i in rep["hard"][:24]:
            detail = i.get("hint", "")
            if i["kind"] == "part_bar_misalignment":
                detail = f"声部 {i['actual_quarters']} 拍，第一声部 {i['expected_quarters']} 拍"
            print("  [硬]", i.get("part", ""), i.get("measure", ""), i["kind"], detail)
        for i in [x for x in issues if x["kind"] == "measure_duration"][:12]:
            print("  [小节节拍]", i.get("part"), "m%s" % i.get("measure"),
                  i.get("staff_voice"), "游标=%s duration和=%s 期望=%s"
                  % (i.get("end"), i.get("sum"), i.get("expected")))
        for i in [x for x in issues if x["kind"] == "voice_not_padded"][:6]:
            print("  [声部未补满(劝告)]", i.get("part"), "m%s" % i.get("measure"),
                  i.get("staff_voice"), "游标=%s 期望=%s" % (i.get("end"), i.get("expected")))
        for i in [x for x in issues if x["kind"] == "isolated_octave"]:
            print("  [孤立八度线索]", i.get("part"), "count=%s med=%s 小节=%s"
                  % (i.get("count"), i.get("median_midi"), i.get("notes")))
        print("静态自检:", "OK" if not rep["hard"] else f'{len(rep["hard"])} 处硬问题',
              "->", os.path.join(out, "compat.json"))
        return 1 if rep["hard"] else 0
    if any(i.get("kind") == "part_list_mismatch" for i in issues):
        diffs = [dict(kind="roundtrip_skipped",
                      detail="part-list 与 part 不一致，MuseScore 导入会崩溃，已跳过往返")]
        rep = dict(xml=xml, sanity=issues, roundtrip_diffs=diffs)
        json.dump(rep, open(os.path.join(out, "compat.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        print("part-list 与 <part> 不一致：已跳过 MuseScore 往返（导入会崩溃）。"
              "请先补齐或删除 score-part，或将 <partlist> 改为 <part-list>。")
        print("已写:", os.path.join(out, "compat.json"))
        return 1
    rt = os.path.join(out, "roundtrip.musicxml")
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "windows"
    env["APPDATA"] = sr.MS3_APPDATA
    env["LOCALAPPDATA"] = sr.MS3_APPDATA
    env["QT_PLUGIN_PATH"] = os.path.dirname(sr.MS3)
    cmd = [sr.MS3, "-S", sr.MS3_STYLE, "-o", rt, xml]
    r = sr._run_ms3(cmd, env, 240)
    diffs = []
    if not os.path.exists(rt):
        diffs.append(dict(kind="roundtrip_failed", detail=(r.stdout + r.stderr)[:400]))
    else:
        rendered = ET.parse(rt).getroot()
        a_ms, b_ms = pitches_and_durs(root), pitches_and_durs(rendered)
        diffs.extend(percussion_roundtrip(root, rendered))
        names = [p.findtext("part-name") or p.get("id")
                 for p in root.findall("part-list/score-part")]
        if len(a_ms) != len(b_ms):
            diffs.append(dict(kind="part_count", a=len(a_ms), b=len(b_ms)))
        for idx in sorted(set(a_ms) & set(b_ms)):
            label = names[idx] if idx < len(names) else str(idx)
            ma, mb = a_ms[idx], b_ms[idx]
            if set(ma) != set(mb):
                diffs.append(dict(part=label, kind="measure_set"))
            for mno in sorted(set(ma) & set(mb)):
                pa, da = ma[mno]
                pb, db = mb[mno]
                if pa != pb:
                    diffs.append(dict(part=label, measure=mno, kind="pitch",
                                      only_in_src=sorted((pa - pb).elements()),
                                      only_in_rt=sorted((pb - pa).elements())))
                if da != db:
                    diffs.append(dict(part=label, measure=mno, kind="duration",
                                      src=sorted(da.elements()), rt=sorted(db.elements())))
    rep = dict(xml=xml, sanity=issues, roundtrip_diffs=diffs)
    json.dump(rep, open(os.path.join(out, "compat.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    pitch_diffs = [d for d in diffs if d.get("kind") in ("pitch", "part_count", "roundtrip_failed")]
    dur_diffs = [d for d in diffs if d.get("kind") in ("duration", "measure_set")]
    percussion_diffs = [d for d in diffs if d.get("kind") == "percussion"]
    print("往返音高差异:", len(pitch_diffs), " 往返时值差异(劝告):", len(dur_diffs),
          " 往返打击乐差异:", len(percussion_diffs), " 自检劝告:", len(issues))
    for d in pitch_diffs[:10]:
        print("  [音高]", d)
    for d in dur_diffs[:5]:
        print("  [时值劝告]", d)
    for d in percussion_diffs[:5]:
        print("  [打击乐]", d)
    kinds = {}
    for i in issues:
        kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
    print("  自检分类:", kinds)
    print("已写:", os.path.join(out, "compat.json"))
    return 1 if pitch_diffs or percussion_diffs else 0


if __name__ == "__main__":
    sys.exit(main())
