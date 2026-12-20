from __future__ import annotations

import json
import re
from typing import Any


MAX_SELECTED_DETAILS = 300
MAX_GROUPS = 64
MAX_PASSAGE_STAVES = 64
MAX_FOCUS_MEASURE_NOTES = 120
MAX_CONTEXT_SELECTED = 10000


def _measure_number(index: dict, measure_index: int) -> str:
    parts = index.get("parts") or []
    if parts:
        measures = parts[0].get("measures") or []
        if 0 <= measure_index < len(measures):
            return str(measures[measure_index].get("number", measure_index + 1))
    return str(measure_index + 1)


def _compact_note(note: dict) -> dict:
    result: dict[str, Any] = {"id": note["id"]}
    for key in ("staff", "voice", "onset", "duration", "step", "alter", "octave",
                "type", "dots", "clefOctave", "accidental", "stem", "lyric"):
        value = note.get(key)
        if value in (None, "", 0, False) or (key == "alter" and value == 0):
            continue
        result[key] = value
    for key in ("rest", "chord", "grace", "unpitched", "cue"):
        if note.get(key):
            result[key] = True
    if note.get("visible") is False:
        result["visible"] = False
    if note.get("accidentalCautionary"):
        result["accidentalCautionary"] = True
    if note.get("accidentalParentheses"):
        result["accidentalParentheses"] = True
    lyrics = note.get("lyrics") or []
    if len(lyrics) > 1 or (lyrics and (lyrics[0].get("verse") or "1") != "1"):
        result["lyrics"] = [
            {key: value for key, value in lyric.items() if value not in (None, "", False)}
            for lyric in lyrics
        ]
    if note.get("marks"):
        result["marks"] = list(note["marks"])
    if note.get("tremoloStrokes"):
        result["tremoloStrokes"] = note["tremoloStrokes"]
    return result


def _iter_notes(index: dict):
    for part_index, part in enumerate(index.get("parts") or []):
        for measure in part.get("measures") or []:
            for note in measure.get("notes") or []:
                yield part_index, part, measure, note


def _notes_lookup(index: dict) -> dict[str, tuple[int, dict, dict, dict]]:
    lookup: dict[str, tuple[int, dict, dict, dict]] = {}
    for part_index, part, measure, note in _iter_notes(index):
        lookup[note["id"]] = (part_index, part, measure, note)
    return lookup


def _clean_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,7}", value.strip()):
        return int(value.strip())
    return None


def _clean_passage(raw: Any, index: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    parts = index.get("parts") or []
    max_measures = max((len(part.get("measures") or []) for part in parts), default=0)
    start = _clean_int(raw.get("start"))
    end = _clean_int(raw.get("end"))
    if start is None or end is None or not parts:
        return None
    start, end = sorted((start, end))
    if start < 0 or end >= max_measures or end - start > 10000:
        return None
    staves: list[list[int]] = []
    seen: set[tuple[int, int]] = set()
    for entry in (raw.get("staves") or [])[:MAX_PASSAGE_STAVES]:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            part_index, staff = entry
        elif isinstance(entry, dict):
            part_index, staff = entry.get("part"), entry.get("staff")
        else:
            continue
        if not isinstance(part_index, int) or isinstance(part_index, bool):
            continue
        if not isinstance(staff, int) or isinstance(staff, bool):
            continue
        if not 0 <= part_index < len(parts) or not 1 <= staff <= int(parts[part_index].get("staves") or 1):
            continue
        pair = (part_index, staff)
        if pair not in seen:
            seen.add(pair)
            staves.append([part_index, staff])
    if not staves:
        return None
    return {"start": start, "end": end, "staves": staves}


def _measure_label(index: dict, start: int, end: int) -> str:
    first = _measure_number(index, start)
    if start == end:
        return f"第 {first} 小节（索引 {start}）"
    last = _measure_number(index, end)
    return f"第 {first}–{last} 小节（索引 {start}–{end}）"


def build_context(index: dict, raw_context: Any) -> tuple[dict, str]:
    parts = index.get("parts") or []
    max_measures = max((len(part.get("measures") or []) for part in parts), default=0)
    lookup = _notes_lookup(index)
    raw = raw_context if isinstance(raw_context, dict) else {}

    selected_input = raw.get("selected")
    if not isinstance(selected_input, list):
        selected_input = []
    invalid_ids: list[str] = []
    requested: set[str] = set()
    for value in selected_input[:MAX_CONTEXT_SELECTED]:
        if not isinstance(value, str):
            continue
        if value in lookup:
            requested.add(value)
        else:
            invalid_ids.append(value[:64])

    passage = _clean_passage(raw.get("passage"), index)
    passage_notes: list[dict] = []
    if passage is not None:
        allowed = {(item[0], item[1]) for item in passage["staves"]}
        passage_notes = [
            _compact_note(note)
            for part_index, part, measure, note in _iter_notes(index)
            if part_index in {p for p, _ in allowed} and (part_index, note["staff"]) in allowed
            and passage["start"] <= measure["index"] <= passage["end"]
        ]

    ordered_selected: list[dict] = []
    for part_index, part, measure, note in _iter_notes(index):
        if note["id"] in requested:
            enriched = _compact_note(note)
            enriched["partIndex"] = part_index
            enriched["part"] = part.get("id")
            enriched["partName"] = part.get("name")
            enriched["measure"] = measure["index"]
            enriched["number"] = measure.get("number")
            ordered_selected.append(enriched)

    focus_id = raw.get("focusId") if isinstance(raw.get("focusId"), str) else None
    if focus_id not in lookup:
        focus_id = ordered_selected[0]["id"] if ordered_selected else None
    focus_detail = None
    focus_measure = None
    if focus_id is not None:
        part_index, part, measure, note = lookup[focus_id]
        focus_detail = {**_compact_note(note), "partIndex": part_index, "part": part.get("id"),
                        "partName": part.get("name"), "measure": measure["index"],
                        "number": measure.get("number")}
        focus_measure = {
            "partIndex": part_index, "part": part.get("id"), "partName": part.get("name"),
            "index": measure["index"], "number": measure.get("number"),
            "duration": measure.get("duration"), "meter": measure.get("meter"),
            "clefs": measure.get("clefs"), "clefEvents": measure.get("clefEvents"),
            "directions": measure.get("directions") or [],
            "notes": [_compact_note(item) for item in (measure.get("notes") or [])[:MAX_FOCUS_MEASURE_NOTES]],
            "notes_total": len(measure.get("notes") or []),
        }

    groups: dict[tuple[int, int, str], dict[str, Any]] = {}
    for part_index, part, measure, note in _iter_notes(index):
        if note["id"] not in requested:
            continue
        key = (part_index, note["staff"], str(note["voice"]))
        entry = groups.get(key)
        if entry is None:
            if len(groups) >= MAX_GROUPS:
                continue
            entry = groups[key] = {
                "partIndex": part_index, "part": part.get("id"), "partName": part.get("name"),
                "staff": note["staff"], "voice": str(note["voice"]),
                "measures": set(), "count": 0,
            }
        entry["measures"].add(measure["index"])
        entry["count"] += 1
    selection_groups = []
    for entry in groups.values():
        measures = sorted(entry["measures"])
        selection_groups.append({
            "partIndex": entry["partIndex"], "part": entry["part"],
            "partName": entry["partName"], "staff": entry["staff"], "voice": entry["voice"],
            "measureStart": measures[0], "measureEnd": measures[-1],
            "measureNumbers": [_measure_number(index, value) for value in measures[:24]],
            "count": entry["count"],
        })

    touched_measures = sorted({
        *(note["measure"] for note in ordered_selected),
        *(
            range(passage["start"], min(passage["end"], passage["start"] + 511) + 1)
            if passage is not None else []
        ),
    })
    measure_start = touched_measures[0] if touched_measures else None
    measure_end = sorted({note["measure"] for note in ordered_selected})[-1] if ordered_selected else (
        passage["end"] if passage is not None else None
    )

    staves_label: list[str] = []
    if passage is not None:
        allowed = {(item[0], item[1]) for item in passage["staves"]}
        for part_index, part in enumerate(parts):
            staff_numbers = sorted(staff for p, staff in allowed if p == part_index)
            if staff_numbers:
                name = part.get("name") or part.get("id") or f"声部 {part_index + 1}"
                if len(staff_numbers) == 1:
                    staves_label.append(f"{name} 谱表 {staff_numbers[0]}")
                else:
                    staves_label.append(f"{name} 谱表 {staff_numbers[0]}–{staff_numbers[-1]}")
    else:
        for part_index, part in enumerate(parts):
            staff_numbers = sorted(entry["staff"] for entry in groups.values() if entry["partIndex"] == part_index)
            if staff_numbers:
                name = part.get("name") or part.get("id") or f"声部 {part_index + 1}"
                unique = sorted(set(staff_numbers))
                if len(unique) == 1:
                    staves_label.append(f"{name} 谱表 {unique[0]}")
                else:
                    staves_label.append(f"{name} 谱表 {unique[0]}–{unique[-1]}")

    parts_label = "、".join(staves_label[:8])
    if len(staves_label) > 8:
        parts_label += f" 等 {len(staves_label)} 个谱表"
    notes_count = len(ordered_selected) if ordered_selected else len(passage_notes)
    if passage is not None:
        summary = _measure_label(index, passage["start"], passage["end"])
        if parts_label:
            summary += f" · {parts_label}"
        if notes_count:
            summary += f" · {notes_count} 个音符"
    elif ordered_selected:
        measures_only = sorted({note["measure"] for note in ordered_selected})
        summary = f"已选 {len(ordered_selected)} 个音符"
        if measures_only:
            summary += " · " + _measure_label(index, measures_only[0], measures_only[-1])
        if parts_label:
            summary += f" · {parts_label}"
    else:
        summary = "未选择音符或小节"

    surface = {
        "summary": summary,
        "selectedCount": len(ordered_selected),
        "passage": passage,
        "focusId": focus_id,
        "invalidIds": invalid_ids[:40],
    }
    snapshot = {
        "selection": surface,
        "selectionGroups": selection_groups,
        "selectedNotes": ordered_selected[:MAX_SELECTED_DETAILS],
        "selectedNotesTruncated": max(0, len(ordered_selected) - MAX_SELECTED_DETAILS),
        "passageNotes": passage_notes[:MAX_SELECTED_DETAILS] if passage is not None else [],
        "passageNotesTruncated": max(0, len(passage_notes) - MAX_SELECTED_DETAILS) if passage is not None else 0,
        "focus": focus_detail,
        "focusMeasure": focus_measure,
        "touchedMeasures": {
            "start": measure_start, "end": measure_end,
            "firstNumber": _measure_number(index, measure_start) if measure_start is not None else None,
            "lastNumber": _measure_number(index, measure_end) if measure_end is not None else None,
            "count": len(touched_measures),
        },
        "index": {
            "parts": [
                {"partIndex": part_index, "id": part.get("id"), "name": part.get("name"),
                 "staves": part.get("staves"), "measures": len(part.get("measures") or [])}
                for part_index, part in enumerate(parts)
            ],
            "measureCount": max_measures,
        },
        "noteIdFormat": "partIndex:measureIndex:ordinal（均为 0 起始；ordinal 为该小节 notes 数组序号）",
    }
    return snapshot, summary


def _note_line(note: dict) -> str:
    fields = [f"id={note['id']}"]
    for key in ("staff", "voice", "onset", "duration", "type"):
        value = note.get(key)
        if value not in (None, ""):
            fields.append(f"{key}={value}")
    if note.get("dots"):
        fields.append(f"dots={note['dots']}")
    if note.get("rest"):
        fields.append("rest=yes")
    elif note.get("unpitched"):
        fields.append("unpitched=yes")
    elif note.get("step"):
        pitch = f"{note['step']}{note.get('octave', '')}"
        alter = note.get("alter") or 0
        if alter:
            pitch += f"({alter:+g})"
        if note.get("clefOctave"):
            pitch += f"/clef8va{note['clefOctave']:+d}"
        fields.append(f"pitch={pitch}")
    if note.get("accidental"):
        fields.append(f"accidental={note['accidental']}")
    if note.get("chord"):
        fields.append("chord=yes")
    if note.get("grace"):
        fields.append("grace=yes")
    if note.get("cue"):
        fields.append("cue=yes")
    if note.get("visible") is False:
        fields.append("visible=no")
    if note.get("stem"):
        fields.append(f"stem={note['stem']}")
    if note.get("lyric"):
        fields.append("lyric=" + json.dumps(note["lyric"], ensure_ascii=False))
    for lyric in note.get("lyrics") or []:
        if (lyric.get("verse") or "1") != "1":
            fields.append(
                f"lyric{lyric.get('verse')}=" + json.dumps(lyric.get("text", ""), ensure_ascii=False)
            )
    if note.get("marks"):
        fields.append("marks=" + ",".join(note["marks"]))
    if note.get("tremoloStrokes"):
        fields.append(f"tremolo={note['tremoloStrokes']}")
    if note.get("accidentalCautionary"):
        fields.append("cautionary=yes")
    if note.get("accidentalParentheses"):
        fields.append("parentheses=yes")
    return "- " + " ".join(fields)


def build_outline(index: dict, context_summary: str = "") -> str:
    lines: list[str] = ["# MuseSheet 乐谱大纲", ""]
    lines.append("小节索引 index 从 0 开始；音符 id 为 partIndex:measureIndex:ordinal（均从 0 开始）。")
    lines.append("本文件是只读参考；要修改乐谱，请通过 MCP 工具 score.propose_commands 提交乐谱命令（不要直接写文件）。")
    if context_summary:
        lines.extend(["", f"当前选区：{context_summary}"])
    header = index.get("header") or {}
    lines.extend(["", "## 曲目信息", f"- title: {header.get('title', '')}",
                  f"- composer: {header.get('composer', '')}"])
    if header.get("subtitle"):
        lines.append(f"- subtitle: {header['subtitle']}")
    if header.get("credits"):
        lines.append(f"- credits: {header['credits']}")
    if header.get("openingWords"):
        lines.append(f"- openingWords: {header['openingWords']}")
    if header.get("openingBpm"):
        lines.append(f"- openingBpm: {header['openingBpm']}")
    tempos = index.get("tempos") or []
    if tempos:
        lines.append("")
        lines.append("## 速度标记")
        for tempo in tempos:
            lines.append(
                f"- 小节 index={tempo.get('measure')} at={tempo.get('at')} bpm={tempo.get('bpm')} "
                f"perMinute={tempo.get('perMinute', '')} beatUnit={tempo.get('beatUnit', 'quarter')} "
                f"dots={tempo.get('dots', 0)}"
            )
    parts = index.get("parts") or []
    lines.extend(["", "## 声部与谱表"])
    for part_index, part in enumerate(parts):
        lines.append(
            f"- partIndex={part_index} id={part.get('id')} name={part.get('name')} "
            f"staves={part.get('staves')} measures={len(part.get('measures') or [])} "
            f"program={part.get('program')}"
        )
    for part_index, part in enumerate(parts):
        lines.extend(["", f"## Part {part_index}: {part.get('name')} (id={part.get('id')}, staves={part.get('staves')})"])
        for measure in part.get("measures") or []:
            meter = measure.get("meter") or {}
            clefs = measure.get("clefs") or {}
            clef_text = ",".join(
                f"s{staff}:{clef.get('sign')}{clef.get('line', '')}"
                + (f"{int(clef.get('octave') or 0):+d}" if int(clef.get('octave') or 0) else "")
                for staff, clef in clefs.items()
            )
            meter_text = f"{meter.get('beats')}/{meter.get('beatType')}" if meter else "-"
            lines.append("")
            lines.append(
                f"### 小节 index={measure.get('index')} number={measure.get('number')} "
                f"duration={measure.get('duration')} meter={meter_text} clefs={clef_text or '-'}"
            )
            directions = measure.get("directions") or []
            for direction in directions:
                lines.append(
                    f"- 方向 type={direction.get('type')} label={json.dumps(direction.get('label', ''), ensure_ascii=False)} "
                    f"at={direction.get('at')} staff={direction.get('staff')}"
                    + (f" voice={direction.get('voice')}" if direction.get("voice") else "")
                )
            for note in measure.get("notes") or []:
                lines.append(_note_line(note))
    return "\n".join(lines) + "\n"


def build_info(index: dict, state: dict, context_summary: str) -> dict:
    parts = index.get("parts") or []
    header = index.get("header") or {}
    return {
        "song": state.get("song"),
        "session": state.get("session"),
        "version": state.get("version"),
        "revision": state.get("revision"),
        "sourceHash": state.get("source_hash"),
        "dirty": state.get("dirty"),
        "title": header.get("title", ""),
        "composer": header.get("composer", ""),
        "parts": [
            {"partIndex": part_index, "id": part.get("id"), "name": part.get("name"),
             "staves": part.get("staves"), "measures": len(part.get("measures") or [])}
            for part_index, part in enumerate(parts)
        ],
        "measureCount": max((len(part.get("measures") or []) for part in parts), default=0),
        "tempos": index.get("tempos") or [],
        "context": context_summary,
    }


def build_score_index(index: dict) -> dict:
    parts = []
    for part_index, part in enumerate(index.get("parts") or []):
        measures = []
        for measure in part.get("measures") or []:
            notes = measure.get("notes") or []
            entry: dict[str, Any] = {
                "index": measure.get("index"),
                "number": measure.get("number"),
                "duration": measure.get("duration"),
                "start": measure.get("start"),
            }
            for key in ("meter", "clefs", "clefEvents", "directions"):
                if measure.get(key):
                    entry[key] = measure[key]
            for note in notes:
                if note.get("fifths") is not None:
                    entry["fifths"] = note["fifths"]
                    break
            entry["notes"] = [_compact_note(note) for note in notes]
            measures.append(entry)
        parts.append({
            "partIndex": part_index,
            "id": part.get("id"),
            "name": part.get("name"),
            "program": part.get("program"),
            "staves": part.get("staves"),
            "measures": measures,
        })
    return {
        "header": index.get("header") or {},
        "tempos": index.get("tempos") or [],
        "parts": parts,
        "noteIdFormat": "partIndex:measureIndex:ordinal（均为 0 起始；ordinal 为该小节 notes 数组序号）",
    }

