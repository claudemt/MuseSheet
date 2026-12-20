from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from xml.etree import ElementTree as ET
import os
import struct
import subprocess

from . import render


PATCHES = {
    0: ('钢琴', 'keyboard.piano.grand', ('piano', '钢琴')),
    6: ('羽管键琴', 'keyboard.harpsichord', ('harpsichord', '羽管键琴')),
    24: ('古典吉他', 'pluck.guitar.nylon-string', ('guitar', '吉他')),
    40: ('小提琴', 'strings.violin', ('violin', '小提琴')),
    41: ('中提琴', 'strings.viola', ('viola', '中提琴')),
    42: ('大提琴', 'strings.cello', ('cello', '大提琴')),
    43: ('低音提琴', 'strings.contrabass', ('contrabass', 'double bass', '低音提琴')),
    46: ('竖琴', 'pluck.harp', ('harp', '竖琴')),
    47: ('定音鼓', 'drum.timpani', ('timpani', '定音鼓')),
    48: ('弦乐合奏', 'strings', ('string ensemble', '弦乐合奏')),
    56: ('小号', 'brass.trumpet', ('trumpet', '小号')),
    57: ('长号', 'brass.trombone', ('trombone', '长号')),
    58: ('大号', 'brass.tuba', ('tuba', '大号')),
    60: ('圆号', 'brass.french-horn', ('french horn', 'horn in', '圆号')),
    68: ('双簧管', 'wind.reed.oboe', ('oboe', '双簧管')),
    69: ('英国管', 'wind.reed.english-horn', ('english horn', '英国管')),
    70: ('巴松', 'wind.reed.bassoon', ('bassoon', '巴松')),
    71: ('单簧管', 'wind.reed.clarinet', ('clarinet', '单簧管')),
    72: ('短笛', 'wind.flutes.piccolo', ('piccolo', '短笛')),
    73: ('长笛', 'wind.flutes.flute', ('flute', '长笛')),
}
VOICE = 'voice'
VOICE_PATCHES = {
    'voice-female': ('女声', 'voice.female', 52),
    'voice-male': ('男声', 'voice.male', 53),
}
VOICE_PROGRAMS = {patch: data[2] for patch, data in VOICE_PATCHES.items()}
SAMPLE_PROGRAMS = (PATCHES.keys() - {0}) | set(VOICE_PROGRAMS.values())
LOCK = Lock()
FLUID = Path(os.environ.get('SCORE2AUDIO_FLUIDSYNTH', Path(render.ASSETS, 'fluidsynth/bin/fluidsynth.exe')))
BANK = Path(os.environ.get('SCORE2AUDIO_SOUNDFONT', Path(render.ASSETS, 'bin/MuseScore3_Portable/sound/MuseScore_General.sf3')))
SAMPLE_ROOTS = (36, 48, 60, 72, 84, 96)
SAMPLE_RATE = 22050


def _identifier(part, staff):
    identifier = f'{part.get("id")}-MuseSheet'
    return identifier if staff is None else f'{identifier}-s{staff}'


def assigned_patch(part: ET.Element, staff: int | None = None):
    identifier = _identifier(part, staff)
    explicit = next((node for node in part.findall('score-instrument') if node.get('id') == identifier), None)
    if explicit is not None:
        sound = explicit.findtext('instrument-sound')
        if sound == VOICE:
            return VOICE
        voice = next((patch for patch, info in VOICE_PATCHES.items() if info[1] == sound), None)
        if voice:
            return voice
        midi = next((node for node in part.findall('midi-instrument') if node.get('id') == identifier), None)
        if midi is not None:
            value = midi.findtext('midi-program', '0')
            number = int(value) - 1 if value.isdecimal() else -1
            if number in PATCHES:
                return number
    return None


def staff_patches(part: ET.Element) -> dict:
    prefix = _identifier(part, '')
    assignments = {}
    for descriptor in part.findall('score-instrument'):
        identifier = descriptor.get('id', '')
        suffix = identifier[len(prefix):] if identifier.startswith(prefix) else ''
        if suffix.isascii() and suffix.isdigit():
            staff = int(suffix)
            patch = assigned_patch(part, staff)
            if patch is not None and staff >= 1:
                assignments[staff] = patch
    return assignments


def part_patch(part: ET.Element, *, lyrics: bool = False):
    assigned = assigned_patch(part)
    if assigned is not None:
        return assigned
    if lyrics:
        return None
    name = part.findtext('part-name', '').casefold()
    prefix = _identifier(part, '')
    sounds = {node.findtext('instrument-sound') for node in part.findall('score-instrument')
              if not node.get('id', '').startswith(prefix)}
    return next((number for number, (_, sound, aliases) in PATCHES.items()
                 if sound in sounds or any(alias in name for alias in aliases)), None)


def assign(part: ET.Element, patch, staff: int | None = None):
    if staff is not None and (type(staff) is not int or not 1 <= staff <= 128):
        raise ValueError('无效的谱表序号')
    if not (patch is None or patch == VOICE or
            type(patch) is str and patch in VOICE_PATCHES or
            type(patch) is int and patch in PATCHES):
        raise ValueError('无效的播放乐器')
    identifier = _identifier(part, staff)
    for node in list(part):
        if node.get('id') == identifier and node.tag in ('score-instrument', 'midi-instrument'):
            part.remove(node)
    if patch is None:
        return
    if patch == VOICE:
        name, sound = '人声', VOICE
    elif isinstance(patch, str):
        name, sound, _ = VOICE_PATCHES[patch]
    else:
        name, sound = PATCHES[patch][:2]
    order = ('midi-device', 'midi-instrument')
    index = next((i for i, node in enumerate(part) if node.tag in order), len(part))
    instrument = ET.Element('score-instrument', id=identifier)
    ET.SubElement(instrument, 'instrument-name').text = name
    ET.SubElement(instrument, 'instrument-sound').text = sound
    part.insert(index, instrument)
    program = midi_program(patch)
    if program is not None:
        midi = ET.SubElement(part, 'midi-instrument', id=identifier)
        ET.SubElement(midi, 'midi-program').text = str(program + 1)


def is_voice(patch):
    return isinstance(patch, str) and (patch == VOICE or patch in VOICE_PATCHES)


def midi_program(patch):
    return patch if type(patch) is int else VOICE_PROGRAMS.get(patch)


def voice_role(patch, inferred):
    if patch == 'voice-male':
        return inferred if inferred in ('tenor', 'baritone', 'bass') else 'tenor'
    if patch == 'voice-female':
        return inferred if inferred in ('soprano', 'alto') else 'soprano'
    return inferred


def orchestral(part):
    if type(part.program) is int:
        return part.program > 0
    return part.program in VOICE_PATCHES and not any(
        note.lyric.strip() or note.rhythmic_lyric or note.alternate_lyrics
        for note in part.notes
    )


def split_staff_patches(score):
    parts = {}
    reserved = set(score.parts)
    for pid, part in score.parts.items():
        if not any(note.staff_program is not None for note in part.notes):
            parts[pid] = part
            continue
        default = part.program, part.program_explicit
        groups = {}
        for note in part.notes:
            key = default if note.staff_program is None else (note.staff_program, True)
            groups.setdefault(key, []).append(note)
        if len(groups) == 1:
            (program, explicit), notes = next(iter(groups.items()))
            parts[pid] = replace(part, notes=notes, program=program, program_explicit=explicit)
            continue
        audible = {key: notes for key, notes in groups.items()
                   if any(not note.rest or note.unpitched for note in notes)}
        groups = audible or groups
        primary = default if default in groups else next(iter(groups))
        for key, notes in groups.items():
            staff_ids = {staff: index for index, staff in enumerate(sorted({note.staff for note in notes}), 1)}
            label = '/'.join(map(str, staff_ids))
            if key == primary:
                lane = pid
            else:
                basename = f'{pid}-staff-{min(staff_ids)}'
                lane = basename
                suffix = 2
                while lane in reserved:
                    lane = f'{basename}-{suffix}'
                    suffix += 1
                reserved.add(lane)
            program, explicit = key
            dynamics = [replace(mark, staff=staff_ids.get(mark.staff))
                        for mark in part.dynamics if mark.staff is None or mark.staff in staff_ids]
            parts[lane] = replace(
                part, pid=lane, name=f'{part.name or pid} · 谱表 {label}',
                notes=[replace(note, staff=staff_ids[note.staff], staff_program=None) for note in notes],
                staves=len(staff_ids), dynamics=dynamics,
                program=program, program_explicit=explicit,
                source_pid=part.source_pid or pid,
            )
    score.parts = parts


def stem_name(pid):
    return 'instrument-' + sha256(pid.encode('utf-8')).hexdigest()[:16]


def part_midi(score, part):
    from .midi import score_midi_data

    return score_midi_data(replace(score, parts={part.pid: part}), part.name)


def current(project, wave):
    return (project.is_file() and wave.is_file() and BANK.is_file() and FLUID.is_file()
            and wave.stat().st_mtime_ns >= max(path.stat().st_mtime_ns for path in (project, BANK, FLUID)))


def render_midi(midi, wav, rate=44100):
    if not FLUID.is_file() or not BANK.is_file():
        raise ValueError('缺少 FluidSynth 或 MuseScore General 音色库，请检查启动窗口中的安装结果。')
    output = Path(wav)
    with TemporaryDirectory(prefix='fluid-', dir=output.parent) as folder:
        stage = Path(folder) / 'render.wav'
        result = subprocess.run([str(FLUID), '-ni', '-q', '-R', '0', '-C', '0', '-g', '0.8',
                                 '-F', str(stage), '-r', str(rate), str(BANK), str(midi)],
                                capture_output=True, timeout=300)
        if result.returncode or not stage.is_file() or stage.stat().st_size < 1024:
            raise ValueError('FluidSynth 渲染失败：' + result.stderr.decode(errors='replace').strip()[-600:])
        stage.replace(output)
    return True


def sample(root: Path, program: int, pitch: int) -> Path:
    from .piano import _track
    import soundfile as sf

    if program not in SAMPLE_PROGRAMS or pitch not in SAMPLE_ROOTS:
        raise ValueError('无效的试听采样')
    directory = root / f'{BANK.stat().st_size if BANK.is_file() else 0}-{program}'
    output = directory / f'{pitch}.wav'
    if output.is_file():
        return output
    with LOCK:
        if output.is_file():
            return output
        directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='notes-', dir=directory) as folder:
            midi, wav = (Path(folder) / name for name in ('notes.mid', 'notes.wav'))
            events = [(0, 0, bytes((0xc0, program)))]
            for offset, note in enumerate(SAMPLE_ROOTS):
                begin = offset * 1920
                events += [(begin, 2, bytes((0x90, note, 82))), (begin + 1536, 1, bytes((0x80, note, 0)))]
            midi.write_bytes(b'MThd' + struct.pack('>IHHH', 6, 0, 1, 480) + _track(events))
            render_midi(midi, wav, SAMPLE_RATE)
            samples, _ = sf.read(wav, dtype='float32', always_2d=True)
            for offset, note in enumerate(SAMPLE_ROOTS):
                left = 2 * SAMPLE_RATE * offset
                staged = Path(folder) / f'{note}.wav'
                sf.write(staged, samples[left:left + int(1.85 * SAMPLE_RATE)], SAMPLE_RATE)
                staged.replace(directory / staged.name)
    return output
