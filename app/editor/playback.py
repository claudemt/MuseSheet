from __future__ import annotations

import base64
from pathlib import Path
from tempfile import TemporaryDirectory


def make_preview(xml: bytes, song: str, work_dir: Path, config_path: Path) -> dict:
    from dataclasses import replace
    from ..score2audio import audio_selection
    from ..score2audio.cli import _cfg, load_performance, split_parts
    from ..score2audio.instruments import SAMPLE_PROGRAMS, midi_program
    from ..score2audio.midi import PPQ, score_midi_data

    if not song or Path(song).name != song or song in (".", ".."):
        raise ValueError("无效的曲目名称。")
    config = _cfg(config_path)
    work_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="preview-", dir=work_dir) as directory:
        score_path = Path(directory) / (song + ".musicxml")
        score_path.write_bytes(xml)
        score = load_performance(str(score_path), config)
        probe = replace(score, parts=dict(score.parts))
        vocals, _, piano = split_parts(probe)
        catalog = audio_selection.lanes(probe, vocals, piano)
        saved_mixer = ((config.get("performances") or {}).get(song) or {}).get("editor_mixer")
        roles = {}
        track_lanes = {}
        midi = score_midi_data(score, title=song, programs=config.get("midi_programs"),
                               track_roles=roles, track_lanes=track_lanes)
        known_lanes = {lane.id for lane in catalog}
        track_lanes = {track: [lane for lane in lane_ids if lane in known_lanes]
                       for track, lane_ids in track_lanes.items()}
        bars = [
            {
                "measure": measure,
                "tick": round(start * PPQ),
                "endTick": round((start + score.bar_len[measure]) * PPQ),
            }
            for measure, start in zip(score.order, score.play_bars, strict=True)
        ]
        sample_programs = {
            program for part in score.parts.values() for note in part.notes if not note.rest
            if (program := midi_program(note.staff_program if note.staff_program is not None else part.program))
            in SAMPLE_PROGRAMS
        }
        return {
            "midi": base64.b64encode(midi).decode("ascii"),
            "bars": bars,
            "ppq": PPQ,
            "samplePrograms": sorted(sample_programs),
            "trackRoles": roles,
            "trackLanes": track_lanes,
            "mix": audio_selection.view(saved_mixer, catalog),
            "sectionGains": ((config.get("mix") or {}).get("choir") or {}).get("section_gain") or {},
        }


def score_lanes(path: Path, cfg):
    from ..score2audio.audio_selection import lanes
    from ..score2audio.cli import load_performance, split_parts

    score = load_performance(str(path), cfg)
    vocals, _, piano = split_parts(score)
    return lanes(score, vocals, piano)


def draft_lanes(xml: bytes, name: str, directory: Path, config: Path):
    from ..score2audio.cli import _cfg

    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="lanes-", dir=directory) as work:
        path = Path(work) / (name + ".musicxml")
        path.write_bytes(xml)
        return score_lanes(path, _cfg(config))
