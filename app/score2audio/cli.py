from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional

from . import piano, render, rhythmic_voice, spoken, ustx, vocal_style
from .score import Score, gliss_key, gliss_spans
from .performance import (
    DEFAULT_PLAN, PAN_SPREAD, PIANO_KEYS, ROLE_CN, ROLE_KEYS, _cfg, _custom_audio,
    _english_hints, _english_pronunciations, _g2p_pronunciations, _has_lyric,
    _language_role_plan, _mandarin_pronunciations, _mixer_settings,
    _performance_settings, _phonemizer_language, _resolve_phonemizer, _retake_banks,
    _rhythmic_events, _signature, _stem_current, _syllable_pronunciations, _vocal_options,
    _vocal_plan, _word_pronunciations, _words_for_language, guess_role,
    load_performance, render_parts, speech_binding, split_parts,
)

__all__ = [
    'DEFAULT_PLAN', 'PAN_SPREAD', 'PIANO_KEYS', 'ROLE_CN', 'ROLE_KEYS', '_cfg',
    '_custom_audio', '_english_hints', '_english_pronunciations', '_g2p_pronunciations',
    '_has_lyric', '_language_role_plan', '_mandarin_pronunciations', '_mixer_settings',
    '_performance_settings', '_phonemizer_language', '_resolve_phonemizer', '_retake_banks',
    '_rhythmic_events', '_signature', '_stem_current', '_syllable_pronunciations',
    '_vocal_options', '_vocal_plan', '_word_pronunciations', '_words_for_language',
    'build', 'guess_role', 'load_performance', 'main', 'mix_and_export', 'render_parts',
    'speech_binding', 'split_parts', 'verification_failures', 'verify',
]


def _subharmonic_windows(score, part, staff, coordinates):
    if not coordinates:
        return []
    from .divisi import _source_notes
    from .vocal_qa import score_targets

    expected = {tuple(row) for row in coordinates}
    if any(len(row) != 3 or any(type(value) is not int for value in row) for row in expected):
        raise ValueError(f'{part.pid} 的低频修复应指明小节、拍点和实际音高')
    targets = score_targets(part, score, staff)
    windows, found = [], set()
    for coordinate, note in _source_notes(score, part):
        key = (coordinate[0], coordinate[1], coordinate[4])
        if key not in expected or note.staff != staff or note.grace or note.tie_stop:
            continue
        at = score.q2s(note.on)
        found.add(key)
        target = next((item for item in targets if item.measure == note.measure and item.midi == note.midi
                       and abs(item.start - at) < 0.002), None)
        if not target or target.end_midi is not None or target.end - target.start < 0.18:
            raise ValueError(f'{part.pid} m{note.measure} 的低频修复需要一段明确的持续音')
        windows.append((target.start, target.end, target.midi))
    if found != expected:
        raise ValueError(f'{part.pid} 的低频修复坐标已改变：{sorted(expected - found)}')
    joined = []
    for start, end, midi in sorted(windows):
        if joined and joined[-1][2] == midi and abs(joined[-1][1] - start) < 1e-5:
            joined[-1] = (joined[-1][0], end, midi)
        else:
            joined.append((start, end, midi))
    return joined


def build(score_path: str, outdir: str, cfg_path: Optional[str] = None,
          steps: Optional[int] = None, workers: int = 6,
          voices_per_part: Optional[int] = None,
          only: Optional[List[str]] = None, progress=None) -> Dict:
    from .pipeline import pronunciation_problems, vocal_overlaps
    from . import ensemble
    from . import audio_selection, instruments

    cfg = _cfg(cfg_path)
    sc = load_performance(score_path, cfg, log=lambda m: print(m, flush=True))
    score_settings = _performance_settings(score_path, cfg)
    custom_audio = _custom_audio(score_path, cfg)
    vps, roles, piano_pid = render_parts(sc, cfg, score_settings.get('editor_mixer'))
    speech_settings = score_settings.get('spoken_voice')
    binding = speech_binding(score_path, sc, cfg, speech_settings)
    claps = [pid for pid, part in sc.parts.items() if rhythmic_voice.percussion(part)]
    orchestral = {pid: part for pid, part in sc.parts.items() if instruments.orchestral(part) and part.voiced()}
    source_ids = {sc.parts[pid].source_pid for pid in (*vps, *orchestral) if sc.parts[pid].source_pid}
    unknown = set(only or ()) - (set(vps) | set(roles.values()) | set(orchestral) | set(claps) | source_ids | {'piano', 'instruments'})
    if unknown:
        raise SystemExit(f'找不到这些演唱轨或角色：{", ".join(sorted(unknown))}')
    if not only or any(role != 'piano' for role in only):
        review = (audio_selection.pending_review(score_settings, sc, vps)
                  if custom_audio else score_settings.get('audio_review') or [])
        problems = list(review) + vocal_overlaps(sc, vps)
        problems.extend(sc.gliss_problems(vps))
        problems.extend(pronunciation_problems(sc, vps, score_settings, selection=custom_audio))
        if binding is None:
            problems.extend(rhythmic_voice.missing(sc, vps))
        if problems:
            raise SystemExit('\n'.join(problems))

    proj = os.path.join(outdir, 'projects')
    wavd = os.path.join(outdir, 'stems')
    os.makedirs(proj, exist_ok=True)
    os.makedirs(wavd, exist_ok=True)

    all_lyr = ''.join((n.lyric or '') for p in sc.parts.values() for n in p.notes)
    n_lat = sum(1 for c in all_lyr if c.isascii() and c.isalpha())
    n_cjk = sum(1 for c in all_lyr if '\u4e00' <= c <= '\u9fff')
    default_phon = ustx.PHONEMIZER_EN if n_lat > n_cjk else ustx.PHONEMIZER_ZH
    if n_lat > n_cjk:
        print(f'默认英语音素器（{n_lat} 个拉丁字符），已配置的声部按指定语言发音', flush=True)

    vocal_opts = _vocal_options(cfg, score_settings)
    dyn_offsets = vocal_opts['dyn_offsets']
    g2p_enabled = score_settings.get('g2p', cfg.get('g2p', True))
    g2p_aliases = score_settings.get('g2p_aliases') or cfg.get('g2p_aliases')
    color_switch = cfg.get('color_switch') or {}
    singer_colors = {}
    for name, meta in (cfg.get('singers') or {}).items():
        cols = (meta or {}).get('colors') or ['']
        singer_colors[name] = list(cols)
    info = {'score': score_path, 'end': sc.end, 'tempos': sc.tempos,
            'bars': len(sc.order), 'parts': {}}
    if score_settings.get('dotnet_runtime'):
        info['dotnet_runtime'] = score_settings['dotnet_runtime']
    if binding is not None:
        info.update(spoken=binding.files(), spoken_fingerprint=binding.identity['fingerprint'])
    jobs = []
    plan_warnings: List[str] = []
    balance_parts: dict[str, dict] = {}
    role_profiles = vocal_opts.get('role_profiles') or {}

    families = {lane: source for source, spec in (score_settings.get('divisi') or {}).items()
                for lane in spec.get('lanes', {})}
    for pid in vps:
        role = roles[pid]
        p = sc.parts[pid]
        do_render = not only or role in only or pid in only or p.source_pid in only
        plan = _vocal_plan(p, role, cfg, score_settings, warnings=plan_warnings)
        if voices_per_part:
            plan = plan[:voices_per_part]
        if plan:
            part_intervals = []
            for staff_i in range(1, p.staves + 1):
                part_intervals.extend(
                    (sc.q2s(lo), sc.q2s(hi))
                    for lo, hi in vocal_style.extract_part_intervals(p, staff_i))
            first_spec = plan[0]
            balance_parts[pid] = {
                'role': role, 'name': p.name, 'singer': first_spec[0],
                'color': int(first_spec[6]) if len(first_spec) > 6 else '',
                'intervals': part_intervals,
            }
        sw = color_switch.get(role)
        words = score_settings.get('english_pronunciations') or {}
        chars = score_settings.get('mandarin_pronunciations') or {}
        general_words = score_settings.get('pronunciations') or {}
        reviewed_words = words.get(pid) or words.get(p.source_pid)
        reviewed_chars = chars.get(pid) or chars.get(p.source_pid)
        reviewed_general = general_words.get(pid) or general_words.get(p.source_pid)
        vols = []
        for staff in range(1, p.staves + 1):
            if not p.voiced(staff):
                continue
            tag_base = f'{pid}' if p.staves == 1 else f'{pid}_s{staff}'
            windows = _subharmonic_windows(sc, p, staff, (score_settings.get('subharmonics') or {}).get(tag_base))
            for k, spec in enumerate(plan):
                singer, detune, formant, delay, gen, gain = spec[:6]
                vcolor = int(spec[6]) if len(spec) > 6 else None
                cols = singer_colors.get(singer, [''])
                phon = _resolve_phonemizer(p.lyric_language, singer, cfg, score_settings,
                                           default_phon, warnings=plan_warnings, pid=pid)
                word_words = _words_for_language(reviewed_general, _phonemizer_language(phon))
                word_pron = None if p.wordless else _word_pronunciations(
                    singer, phon, word_words, p.lyric_language)
                if not p.wordless:
                    word_pron = _g2p_pronunciations(
                        singer, phon, p, word_pron,
                        enabled=g2p_enabled, aliases=g2p_aliases,
                        warnings=plan_warnings)
                voice_vocal = vocal_style.resolve_voice_vocal(
                    role, k, vocal_opts, role_profiles=role_profiles)
                vc = ustx.VoiceCfg(
                    singer=singer,
                    phonemizer=phon,
                    english_hints=None if p.wordless else _english_hints(cfg, singer, phon),
                    english_pronunciations=None if p.wordless or phon != ustx.PHONEMIZER_EN
                    else _english_pronunciations(singer, phon, reviewed_words),
                    mandarin_pronunciations=None if p.wordless else _mandarin_pronunciations(singer, phon, reviewed_chars),
                    syllable_pronunciations=None if p.wordless else _syllable_pronunciations(
                        singer, phon, (score_settings.get('syllable_pronunciations') or {}).get(pid)),
                    word_pronunciations=word_pron,
                    track_name=f'{ROLE_CN.get(role, role)}{k + 1}',
                    color=['Blue', 'Red', 'Green', 'Orange'][k % 4],
                    voice_color=vcolor if len(cols) > 1 else None,
                    color_names=cols if len(cols) > 1 else [],
                    detune=detune, gender=gen,
                    breathiness=vocal_opts['breathiness'],
                    tension=voice_vocal['tension'],
                    bre_follow=vocal_opts['bre_follow'],
                    vibrato_scale=voice_vocal['vibrato_scale'],
                    vibrato_period=voice_vocal['vibrato_period'],
                    vibrato_min_beats=vocal_opts['vibrato_min_beats'],
                    vibrato_length=vocal_opts['vibrato_length'],
                    vibrato_in=vocal_opts['vibrato_in'],
                    vibrato_out=vocal_opts['vibrato_out'],
                    vibrato_depth_base=vocal_opts['vibrato_depth_base'],
                    vibrato_depth_slope=vocal_opts['vibrato_depth_slope'],
                    vibrato_max_depth=vocal_opts['vibrato_max_depth'],
                    breath_limit=vocal_opts['breath_limit'],
                    release_gap_scale=vocal_opts['release_gap_scale'],
                    accent_scale=vocal_opts['accent_scale'],
                    attack_boost=vocal_opts['attack_boost'],
                    stress_scale=vocal_opts['stress_scale'],
                    release_scale=vocal_opts['release_scale'],
                    legato_lift=vocal_opts['legato_lift'],
                    phrase_shape=vocal_opts['phrase_shape'],
                    dyn_offset=dyn_offsets[k % len(dyn_offsets)],
                    color_by_dyn=tuple(sw) if sw else None,
                    hum=vocal_opts['hum'],
                )
                info.setdefault('vocal_settings', {})[f'{tag_base}_v{k}'] = vocal_style.complete_vocal_settings({
                    'singer': singer, 'phonemizer': phon, 'language': p.lyric_language,
                    'vibrato_scale': round(voice_vocal['vibrato_scale'], 4),
                    'tension': voice_vocal['tension'],
                    'hum': vocal_opts['hum'],
                    'vibrato_period': vc.vibrato_period,
                    'vibrato_min_beats': vc.vibrato_min_beats,
                    'vibrato_length': vc.vibrato_length,
                    'vibrato_in': vc.vibrato_in, 'vibrato_out': vc.vibrato_out,
                    'vibrato_depth_base': vc.vibrato_depth_base,
                    'vibrato_depth_slope': vc.vibrato_depth_slope,
                    'vibrato_max_depth': vc.vibrato_max_depth,
                    'breathiness': vc.breathiness, 'bre_follow': vc.bre_follow,
                    'breath_limit': list(vc.breath_limit) if vc.breath_limit else None,
                    'release_gap_scale': vc.release_gap_scale,
                    'accent_scale': vc.accent_scale, 'attack_boost': vc.attack_boost,
                    'stress_scale': vc.stress_scale, 'release_scale': vc.release_scale,
                    'legato_lift': vc.legato_lift, 'phrase_shape': vc.phrase_shape,
                    'dyn_offset': vc.dyn_offset, 'g2p': bool(g2p_enabled),
                    'word_pronunciations': len(word_pron or {}),
                }, vocal_opts, voice={'voice_color': vc.voice_color})
                name = f'{tag_base}_v{k}'
                up = os.path.join(proj, name + '.ustx')
                project = Path(up)
                lyric_diagnostics: List[str] = []
                data = ustx.build(p, sc, vc, staff=staff, name=name, diagnostics=lyric_diagnostics)
                if lyric_diagnostics:
                    for message in lyric_diagnostics[:4]:
                        plan_warnings.append(f'{pid} 歌词警告：{message}')
                banks = _retake_banks(cfg, singer, phon)
                retry = None
                if banks:
                    from .vocal_qa import score_targets
                    targets = info.setdefault('vocal_targets', {})
                    if tag_base not in targets:
                        targets[tag_base] = [vars(t) for t in score_targets(p, sc, staff)]
                    retry = dict(banks=banks, targets=targets[tag_base])
                if windows or banks:
                    signature = json.dumps(_signature(windows, banks))
                    data = data.replace("comment: ''", f'comment: {signature}', 1)
                if not project.exists() or project.read_text(encoding='utf-8') != data:
                    project.write_text(data, encoding='utf-8')
                wp = os.path.join(wavd, name + '.wav')
                if do_render and not _stem_current(up, wp):
                    jobs.append((name, lambda up=up, wp=wp, windows=windows, retry=retry: render.render_vocal(
                        up, wp, steps=steps, log=wp + '.log',
                        dotnet_runtime=score_settings.get('dotnet_runtime'), subharmonics=windows, retry=retry)))
                elif do_render:
                    print(f'  跳过已完成 {name}', flush=True)
                vols.append({'stem': name + '.wav', 'singer': singer,
                             'detune': detune, 'formant': formant,
                             'delay_ms': delay, 'gain_db': gain,
                             'pan': PAN_SPREAD[k % len(PAN_SPREAD)]})
                if windows:
                    vols[-1]['subharmonics'] = windows
                if banks:
                    vols[-1]['retake_banks'] = banks
        source = p.source_pid or pid
        info['parts'][pid] = {'role': role, 'name': p.name, 'voices': vols,
                              'source_pid': families.get(source, source), 'activity': ensemble.activity(p, sc)}
        if p.export_gain_db:
            info['parts'][pid]['fader_db'] = p.export_gain_db
        print(f'  {pid} {p.name} -> {role}  {len(vols)} 声'
              f'{"（跳过渲染）" if not do_render else ""}', flush=True)

    if balance_parts:
        plan_warnings.extend(vocal_style.ensemble_balance_warnings(balance_parts, roles=roles))

    if plan_warnings:
        for warning in dict.fromkeys(plan_warnings):
            print(f'  ! {warning}', flush=True)
        info['warnings'] = list(dict.fromkeys(plan_warnings))

    for pid in (*vps, *claps):
        p = sc.parts[pid]
        role = roles.get(pid, 'clap')
        rhythmic_events = _rhythmic_events(sc, pid, role, external_speech=binding is not None)
        if rhythmic_events:
            do_render = not only or role in only or pid in only or p.source_pid in only
            meta = info['parts'].setdefault(pid, {'role': role, 'name': p.name, 'voices': []})
            if p.export_gain_db:
                meta['fader_db'] = p.export_gain_db
            name = f'{pid}_rhythmic'
            project = Path(proj) / f'{name}.json'
            wave = Path(wavd) / f'{name}.wav'
            data = rhythmic_voice.project_data(rhythmic_events)
            if not project.is_file() or project.read_text(encoding='utf-8') != data:
                project.write_text(data, encoding='utf-8')
            if do_render and not _stem_current(str(project), str(wave)):
                jobs.append((name, lambda events=rhythmic_events, path=wave:
                             rhythmic_voice.write(events, str(path))))
            info.setdefault('rhythmic', {})[pid] = wave.name

    for pid, part in orchestral.items():
        if only and pid not in only and part.source_pid not in only and 'instruments' not in only:
            continue
        name = instruments.stem_name(pid)
        project, wave = Path(proj, name + '.mid'), Path(wavd, name + '.wav')
        data = instruments.part_midi(sc, part)
        if not project.is_file() or project.read_bytes() != data:
            project.write_bytes(data)
        info.setdefault('instruments', {})[pid] = {'stem': wave.name, 'program': part.program}
        if part.export_gain_db:
            info['instruments'][pid]['fader_db'] = part.export_gain_db
        if not instruments.current(project, wave):
            jobs.append((name, lambda mp=project, wp=wave: instruments.render_midi(mp, wp)))

    pno = piano_pid
    if pno and not (only and 'piano' not in only):
        part = sc.parts[pno]
        sfz = score_settings.get('piano_sfz') or cfg.get('piano_sfz') or render.PIANO_SFZ
        if not os.path.exists(sfz):
            sys.stderr.write(f'缺钢琴音色库: {sfz}\n')
        rows = part.selected_piano_gains.items() or [(None, 0)]
        for staff, gain in rows:
            project = f'{pno}_s{staff}' if staff is not None else pno
            name = f'piano_s{staff}' if staff is not None else 'piano'
            mp = os.path.join(proj, f'{project}.mid')
            wp = os.path.join(wavd, f'{name}.wav')
            piano.write_midi(sc, part, mp, staff=staff)
            if staff is None:
                info['piano'] = {'part': pno, 'midi': mp}
            else:
                info.setdefault('piano_rows', []).append(dict(staff=staff, stem=Path(wp).name,
                                                              midi=mp, fader_db=gain))
            if os.path.exists(sfz):
                if not _stem_current(mp, wp):
                    jobs.append((name, lambda mp=mp, wp=wp: render.render_piano(mp, wp, sfz)))
                else:
                    print(f'  跳过已完成 {name}', flush=True)

    print(f'渲染 {len(jobs)} 个分轨…', flush=True)
    json.dump(info, open(os.path.join(outdir, 'info.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    failed = render.render_all(jobs, workers=workers, progress=progress)
    info['render_failed'] = failed
    json.dump(info, open(os.path.join(outdir, 'info.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    if failed:
        sys.stderr.write(f'渲染失败，未混音：{failed}\n')
    return info


def mix_and_export(outdir: str, cfg_path: Optional[str] = None,
                   mp3: Optional[str] = None, lufs: float = -14.0,
                   info_title: Optional[str] = None) -> str:
    from . import mix as mx

    cfg = _cfg(cfg_path)
    mixcfg = dict(cfg.get('mix') or {})
    if cfg.get('stage'):
        mixcfg['stage'] = cfg['stage']
    info = json.loads((Path(outdir) / 'info.json').read_bytes())
    score_path = info.get('score')
    speech_settings = _performance_settings(score_path, cfg).get('spoken_voice') if score_path else None
    speech = {}
    if info.get('spoken') or speech_settings and not _custom_audio(score_path, cfg):
        if not speech_settings:
            raise ValueError('请使用建模时绑定的外部说白配置')
        score = load_performance(score_path, cfg)
        render_parts(score, cfg, _mixer_settings(score_path, cfg))
        binding = speech_binding(score_path, score, cfg, speech_settings)
        if (binding is None or info.get('spoken') != binding.files()
                or info.get('spoken_fingerprint') != binding.identity['fingerprint']):
            raise ValueError('说白审核或乐谱已更新，请重新生成播放工程')
        speech = spoken.verify(binding)
    raw = mx.mix(outdir, mixcfg, speech=speech)
    choices = cfg.get('_editor_audio') or []
    if len(choices) == 1:
        lufs = min(-8, max(-48, lufs + choices[0]['gainDb']))
    mp3 = mp3 or os.path.join(outdir, 'mix.mp3')
    export_mp3(raw, mp3, lufs=lufs,
               title=os.path.splitext(os.path.basename(info_title or mp3))[0])
    print('导出', mp3, flush=True)
    return mp3


def export_mp3(raw: str, mp3: str, *, lufs: float = -14.0, title: str = '',
               sample_rate: int = 44100, channels: int = 2) -> str:
    ff = os.environ.get('SCORE2AUDIO_FFMPEG', render.FFMPEG)
    probe = subprocess.run(
        [ff, '-hide_banner', '-i', raw, '-af',
         f'loudnorm=I={lufs}:TP=-1.0:LRA=13:print_format=json', '-f', 'null', '-'],
        capture_output=True, text=True)
    js = re.search(r'\{[^{}]*"input_i"[^{}]*\}', probe.stderr, re.S)
    af = f'loudnorm=I={lufs}:TP=-1.0:LRA=13'
    if js:
        d = json.loads(js.group(0))
        af = (f"loudnorm=I={lufs}:TP=-1.0:LRA=13:measured_I={d['input_i']}"
              f":measured_TP={d['input_tp']}:measured_LRA={d['input_lra']}"
              f":measured_thresh={d['input_thresh']}:offset={d['target_offset']}:linear=true")
    result = subprocess.run(
        [ff, '-hide_banner', '-loglevel', 'error', '-y', '-i', raw,
         '-af', af + ',alimiter=limit=0.94:level=disabled:latency=1',
         '-ar', str(sample_rate), '-ac', str(channels),
         '-c:a', 'libmp3lame', '-b:a', '320k',
         '-map_metadata', '-1',
         '-metadata', 'title=' + title, mp3],
        capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or 'MP3 编码失败')
    return mp3


VERIFY_FIELDS = ('missing', 'pitch_mismatch', 'pitch_curve_mismatch',
                 'duration_mismatch', 'lyric_mismatch', 'lyric_fallback_a',
                 'tempo_mismatch', 'stem_stale', 'midi_mismatch', 'singer_mismatch')


def verification_failures(report: Dict) -> List[str]:
    return [name for name, row in report.items() if any(row.get(k) for k in VERIFY_FIELDS)]


def _pitch_matches(sc: Score, pos: int, dur: int, kids, pitch: dict, slides=None) -> bool:
    points = pitch.get('data') or []
    if len(points) < 2 or pitch.get('snap_first') is not False:
        return False
    xs = [n['x'] for n in points]
    ys = [n['y'] for n in points]
    if xs[0] != 0 or ys[0] != 0 or any(b <= a for a, b in zip(xs, xs[1:])):
        return False

    start = sc.q2s(pos / ustx.RES)
    end = 1000.0 * (sc.q2s((pos + dur) / ustx.RES) - start)
    if abs(xs[-1] - end) > 0.001:
        return False

    changes = [(a, b, ya, yb) for a, b, ya, yb in zip(xs, xs[1:], ys, ys[1:]) if ya != yb]
    slides = slides or {}
    boundaries = []
    previous_midi = kids[0].midi
    for note in kids:
        onset = ustx._t(note.on)
        if note.midi != previous_midi:
            boundaries.append((onset - 1, onset, previous_midi, note.midi))
        target = slides.get(gliss_key(note))
        if target is not None:
            boundaries.append((onset, ustx._t(target.on), note.midi, target.midi))
        previous_midi = target.midi if target is not None else note.midi
    if len(changes) != len(boundaries):
        return False
    for (left, right, before, after), (on, off, start_midi, end_midi) in zip(changes, boundaries):
        right_ms = 1000.0 * (sc.q2s(off / ustx.RES) - start)
        left_ms = 1000.0 * (sc.q2s(on / ustx.RES) - start)
        if (abs(right - right_ms) > 0.001 or abs(left - left_ms) > 0.001
                or before != (start_midi - kids[0].midi) * 10
                or after != (end_midi - kids[0].midi) * 10):
            return False
    return True


def verify(outdir: str, score_path: str, cfg_path: Optional[str] = None) -> Dict:
    import yaml

    from . import instruments

    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    cfg = _cfg(cfg_path)
    sc = load_performance(score_path, cfg)
    score_settings = _performance_settings(score_path, cfg)
    score_voices = score_settings.get('voices') or {}
    pronunciations = score_settings.get('english_pronunciations') or {}
    mandarin_pronunciations = score_settings.get('mandarin_pronunciations') or {}
    general_pronunciations = score_settings.get('pronunciations') or {}
    vocal_opts = _vocal_options(cfg, score_settings)
    vocal_time = replace(sc, tempos=[(ustx._t(q) / ustx.RES, bpm) for q, bpm in sc.tempos])
    expected_tempos = [(ustx._t(q), bpm) for q, bpm in vocal_time.tempos]
    root = Path(outdir)
    info = json.loads((root / 'info.json').read_text(encoding='utf-8'))
    voice_pids, roles, piano_pid = render_parts(sc, cfg, score_settings.get('editor_mixer'))
    report: Dict[str, dict] = {}

    for pid in voice_pids:
        p = sc.parts[pid]
        meta = info['parts'].get(pid, {})
        for staff in range(1, p.staves + 1):
            if not p.voiced(staff):
                continue
            tag = pid if p.staves == 1 else f'{pid}_s{staff}'
            windows = _subharmonic_windows(sc, p, staff, (score_settings.get('subharmonics') or {}).get(tag))
            raw = ustx.merge_ties(p.voiced(staff))
            slides = gliss_spans([note for note in p.notes if note.staff == staff])
            graces = ustx._grace_pairs(raw)
            groups = ustx.synthesis_groups([n for n in raw if not n.grace], vocal_time, slides, p.wordless)
            expected = {ustx._t(head.on): (head, kids) for head, kids in groups}
            durations, ornaments = ustx.vocal_timing(groups, graces, slides, vocal_time,
                                                      release_gap_scale=vocal_opts['release_gap_scale'])
            expected_graces = {pos: (dur, note) for group in ornaments.values() for pos, dur, note in group}
            stems = [Path(v['stem']) for v in meta.get('voices', [])
                     if Path(v['stem']).stem.startswith(tag + '_v')]
            if not stems:
                stems = sorted(f.with_suffix('.wav').name for f in (root / 'projects').glob(tag + '_v*.ustx'))
            for stem in stems or [f'{tag}_v0.wav']:
                f = root / 'projects' / Path(stem).with_suffix('.ustx')
                wav = root / 'stems' / stem
                d = (yaml.load(f.read_text(encoding='utf-8'), Loader=loader) or {}) if f.exists() else {}
                notes = (d.get('voice_parts') or [{}])[0].get('notes') or []
                got = {n['position']: n for n in notes if str(n.get('lyric')) != 'AP'}
                track = (d.get('tracks') or [{}])[0]
                singer = track.get('singer', '')
                phonemizer = track.get('phonemizer', '')
                hints = None if p.wordless else _english_hints(cfg, singer, phonemizer)
                overrides = None if p.wordless or phonemizer != ustx.PHONEMIZER_EN else _english_pronunciations(
                    singer, phonemizer, pronunciations.get(pid) or pronunciations.get(p.source_pid))
                mandarin = None if p.wordless else _mandarin_pronunciations(
                    singer, phonemizer, mandarin_pronunciations.get(pid) or mandarin_pronunciations.get(p.source_pid))
                syllables = None if p.wordless else _syllable_pronunciations(
                    singer, phonemizer, (score_settings.get('syllable_pronunciations') or {}).get(pid))
                general_entry = general_pronunciations.get(pid) or general_pronunciations.get(p.source_pid)
                general_words = _words_for_language(general_entry, _phonemizer_language(phonemizer))
                word_pron = None if p.wordless else _word_pronunciations(
                    singer, phonemizer, general_words, p.lyric_language)
                if not p.wordless:
                    word_pron = _g2p_pronunciations(
                        singer, phonemizer, p, word_pron,
                        enabled=score_settings.get('g2p', cfg.get('g2p', True)),
                        aliases=score_settings.get('g2p_aliases') or cfg.get('g2p_aliases'))
                from . import language as lyric_language
                lyrics_by_position = {
                    ustx._t(head.on): text for (head, _), text in
                    zip(groups, ustx._render_lyrics(groups, phonemizer, hints, overrides, mandarin,
                                                    wordless=p.wordless, syllable_pronunciations=syllables,
                                                    languages=[lyric_language.normalize_language(head.language)
                                                               for head, _ in groups],
                                                    word_pronunciations=word_pron))
                }
                got_tempos = [(ev['position'], ev['bpm']) for ev in d.get('tempos', [])]
                row = dict.fromkeys(VERIFY_FIELDS, 0)
                row['expected'] = len(expected)
                row['tempo_mismatch'] = int(got_tempos != expected_tempos)
                window_signature = _signature(windows, _retake_banks(cfg, singer, phonemizer))
                row['stem_stale'] = int(not _stem_current(str(f), str(wav))
                                        or (d.get('comment') or '') != window_signature)
                should_verify_plan = (p.program in instruments.VOICE_PATCHES or pid in score_voices
                                      or p.source_pid in score_voices
                                      or (p.lyric_language and p.lyric_language != 'zh'))
                plan = _vocal_plan(p, roles[pid], cfg, score_settings) if should_verify_plan else None
                if plan:
                    voice_index = f.stem.rsplit('_v', 1)[-1]
                    row['singer_mismatch'] = int(not voice_index.isdecimal()
                                                 or int(voice_index) >= len(plan)
                                                 or singer != plan[int(voice_index)][0])
                miss, pitch_bad, lyric_bad, dur_bad, curve_bad = [], [], [], [], []
                for pos, (head, kids) in expected.items():
                    n = got.get(pos)
                    where = (head.measure, pos)
                    if n is None:
                        miss.append((*where, head.midi, head.lyric))
                        continue
                    if n['tone'] != head.midi:
                        pitch_bad.append((*where, head.midi, n['tone']))
                    dur = durations[pos]
                    if n['duration'] != dur:
                        dur_bad.append((*where, dur, n['duration']))
                    if not _pitch_matches(vocal_time, pos, dur, kids, n.get('pitch') or {}, slides):
                        curve_bad.append((*where, head.lyric))
                    if n.get('lyric') != lyrics_by_position[pos]:
                        lyric_bad.append((*where, lyrics_by_position[pos], n.get('lyric')))
                        row['lyric_fallback_a'] += int(n.get('lyric') == 'a')
                for pos, (dur, note) in expected_graces.items():
                    n = got.get(pos)
                    where = (note.measure, pos)
                    if n is None:
                        miss.append((*where, note.midi, note.lyric))
                        continue
                    if n['tone'] != note.midi:
                        pitch_bad.append((*where, note.midi, n['tone']))
                    if n['duration'] != dur:
                        dur_bad.append((*where, dur, n['duration']))
                extra = set(got) - set(expected) - set(expected_graces)
                row.update(missing=len(miss) + len(extra), pitch_mismatch=len(pitch_bad),
                           pitch_curve_mismatch=len(curve_bad), duration_mismatch=len(dur_bad),
                           lyric_mismatch=len(lyric_bad), samples_missing=miss[:5],
                           samples_pitch=pitch_bad[:5], samples_lyric=lyric_bad[:5],
                           samples_duration=dur_bad[:5], samples_curve=curve_bad[:5])
                report[f.name] = row

    print(f'共核对 {len(report)} 条人声 / {sum(v["expected"] for v in report.values())} 个发音单元')
    claps = [pid for pid, part in sc.parts.items() if rhythmic_voice.percussion(part)]
    for pid in (*voice_pids, *claps):
        events = _rhythmic_events(sc, pid, roles.get(pid, 'clap'), external_speech=bool(info.get('spoken')))
        if not events:
            continue
        tag = f'{pid}_rhythmic'
        project = root / 'projects' / f'{tag}.json'
        wav = root / 'stems' / f'{tag}.wav'
        windows, failed = rhythmic_voice.check(events, wav)
        expected = rhythmic_voice.project_data(events)
        project_mismatch = (not project.is_file() or project.read_text(encoding='utf-8') != expected
                            or info.get('rhythmic', {}).get(pid) != wav.name)
        report[wav.name] = dict(expected=len(events), missing=failed, measured=windows,
                                lyric_mismatch=int(project_mismatch),
                                stem_stale=int(not _stem_current(str(project), str(wav))))
        print(f'  无定音人声 {pid}，已核 {len(events) - failed}/{len(events)} 个起音')
    for pid, part in sc.parts.items():
        if not instruments.orchestral(part) or not part.voiced():
            continue
        name = instruments.stem_name(pid)
        project, wave = root / 'projects' / (name + '.mid'), root / 'stems' / (name + '.wav')
        matches = project.is_file() and project.read_bytes() == instruments.part_midi(sc, part)
        entry = (info.get('instruments') or {}).get(pid)
        expected = {'stem': wave.name, 'program': part.program}
        if part.export_gain_db:
            expected['fader_db'] = part.export_gain_db
        bound = entry == expected
        stale = not instruments.current(project, wave) or not bound
        report[wave.name] = {'ok': matches and not stale, 'midi_mismatch': int(not matches),
                             'stem_stale': int(stale), 'missing': int(not wave.is_file())}

    if piano_pid and sc.parts[piano_pid].selected_piano_gains:
        part = sc.parts[piano_pid]
        for staff, gain in part.selected_piano_gains.items():
            project = root / 'projects' / f'{piano_pid}_s{staff}.mid'
            wav = root / 'stems' / f'piano_s{staff}.wav'
            expected = dict(staff=staff, stem=wav.name, midi=str(project), fader_db=gain)
            matches = (expected in info.get('piano_rows', []) and project.is_file()
                       and project.read_bytes() == piano.midi_data(sc, part, staff=staff))
            report[wav.name] = dict(expected=0, midi_mismatch=int(not matches),
                                    stem_stale=int(not _stem_current(str(project), str(wav))))
    elif piano_pid:
        project = root / 'projects' / f'{piano_pid}.mid'
        wav = root / 'stems' / 'piano.wav'
        midi_matches = project.is_file() and project.read_bytes() == piano.midi_data(sc, sc.parts[piano_pid])
        report['piano.wav'] = dict(
            expected=0, midi_mismatch=int(not midi_matches),
            stem_stale=int(not _stem_current(str(project), str(wav))))
        if not verification_failures({'piano.wav': report['piano.wav']}):
            print('✓ 钢琴 MIDI 和 WAV 时效核对通过')
    speech_settings = _performance_settings(score_path, cfg).get('spoken_voice')
    if info.get('spoken') or speech_settings and not _custom_audio(score_path, cfg):
        try:
            if not speech_settings:
                raise ValueError('缺少外部说白配置')
            binding = speech_binding(score_path, sc, cfg, speech_settings)
            if (binding is None or info.get('spoken') != binding.files()
                    or info.get('spoken_fingerprint') != binding.identity['fingerprint']):
                raise ValueError('说白审核或乐谱已更新，请重新生成播放工程')
            for part, result in spoken.verify(binding).items():
                report[binding.files()[part]] = result
                print(f"  外部说白 {part}，已核 {result['expected']} 个起音")
        except (OSError, ValueError, KeyError, EOFError) as exc:
            report['external_speech'] = dict(missing=1, detail=str(exc))
    elif missing := rhythmic_voice.missing(sc, voice_pids):
        report['external_speech'] = dict(missing=len(missing), detail='、'.join(missing))
    (root / 'verify.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    bad = verification_failures(report)
    if not bad:
        print('✓ USTX 音高、时值、歌词、速度及分轨时效核对通过')
    for name in bad:
        v = report[name]
        if name == 'external_speech':
            print(f'✗ 说白核对失败：{v["detail"]}')
            continue
        if name == 'piano.wav' or name.startswith('piano_s'):
            print(f'✗ 钢琴 MIDI 不符 {v["midi_mismatch"]}，分轨缺失或需重渲 {v["stem_stale"]}')
            continue
        if name.startswith('instrument-'):
            print(f'✗ {name} MIDI 不符 {v["midi_mismatch"]}，分轨缺失或需重渲 {v["stem_stale"]}')
            continue
        if name.endswith('_rhythmic.wav'):
            print(f'✗ {name} 波形未通过 {v["missing"]}，谱面事件不符 {v["lyric_mismatch"]}，'
                  f'分轨缺失或需重渲 {v["stem_stale"]}')
            continue
        print(f'✗ {name} 缺/多 {v["missing"]}，音高 {v["pitch_mismatch"]}，'
              f'换音曲线 {v["pitch_curve_mismatch"]}，时值 {v["duration_mismatch"]}，'
              f'歌词 {v["lyric_mismatch"]}，速度表 {v["tempo_mismatch"]}，'
              f'声库 {v["singer_mismatch"]}，分轨缺失或需重渲 {v["stem_stale"]}')
        for label in ('missing', 'pitch', 'lyric', 'duration', 'curve'):
            samples = v[f'samples_{label}']
            if samples:
                print(f'    {label} {samples[:3]}')
    return report


def main(argv=None):
    ap = argparse.ArgumentParser('score2audio')
    sub = ap.add_subparsers(dest='cmd', required=True)

    b = sub.add_parser('build')
    b.add_argument('score')
    b.add_argument('-o', '--out', default='out')
    b.add_argument('-c', '--config')
    b.add_argument('--steps', type=int, default=None)
    b.add_argument('--workers', type=int, default=6)
    b.add_argument('--voices', type=int, default=None)
    b.add_argument('--only', default=None,
                   help='只重做指定的播放声部 ID 或角色，逗号分隔，如 P1,tenor,piano')
    b.add_argument('--no-mix', action='store_true')

    m = sub.add_parser('mix')
    m.add_argument('dir')
    m.add_argument('-c', '--config')
    m.add_argument('-o', '--mp3')
    m.add_argument('--lufs', type=float, default=-14.0)

    r = sub.add_parser('render')
    r.add_argument('dir')
    r.add_argument('--steps', type=int, default=None)
    r.add_argument('--workers', type=int, default=6)

    v = sub.add_parser('verify', help='核对 ustx 与谱面是否逐音一致')
    v.add_argument('dir')
    v.add_argument('score')
    v.add_argument('-c', '--config')

    av = sub.add_parser('verify-audio', help='逐音核对人声 WAV 的基频和八度')
    av.add_argument('dir')
    av.add_argument('score')
    av.add_argument('-c', '--config')

    md = sub.add_parser('midi', help='权威谱 -> 全声部 MIDI（音高与音频同源）')
    md.add_argument('score')
    md.add_argument('-o', '--out', default=None)
    md.add_argument('-c', '--config')

    pl = sub.add_parser('pipeline', help='一键：自检->渲染->核对->混音->验收')
    pl.add_argument('score')
    pl.add_argument('-o', '--out', default='out')
    pl.add_argument('-c', '--config')
    pl.add_argument('--mp3', default=None)
    pl.add_argument('--lufs', type=float, default=-14.0)
    pl.add_argument('--workers', type=int, default=4)
    pl.add_argument('--voices', type=int, default=None)
    pl.add_argument('--steps', type=int, default=None,
                    help='DiffSinger 采样步数（默认用声库/运行时默认；试听可用 16–20 加速）')
    pl.add_argument('--fresh', action='store_true', help='清掉旧产物全部重来')
    pl.add_argument('--no-strict', action='store_true',
                    help='逐音核对有差异也继续混音')

    a = ap.parse_args(argv)
    if a.cmd == 'pipeline':
        from . import pipeline
        report = pipeline.run(a.score, a.out, a.config, a.mp3, a.lufs,
                              a.workers, a.voices, a.fresh,
                              strict=not a.no_strict, steps=a.steps)
        if report['status'].startswith('blocked:'):
            raise SystemExit(2)
        return report
    if a.cmd == 'build':
        only = [x.strip() for x in a.only.split(',')] if a.only else None
        info = build(a.score, a.out, a.config, steps=a.steps,
                     workers=a.workers, voices_per_part=a.voices, only=only)
        if info['render_failed']:
            raise SystemExit(2)
        if not a.no_mix:
            mix_and_export(a.out, a.config, os.path.join(a.out, 'mix.mp3'))
        return info
    if a.cmd == 'mix':
        mix_and_export(a.dir, a.config, a.mp3, a.lufs)
        return
    if a.cmd == 'render':
        info = json.load(open(os.path.join(a.dir, 'info.json'), encoding='utf-8'))
        jobs = []
        for pid, meta in info['parts'].items():
            for v in meta['voices']:
                stem = os.path.splitext(v['stem'])[0]
                up = os.path.join(a.dir, 'projects', stem + '.ustx')
                wp = os.path.join(a.dir, 'stems', stem + '.wav')
                retry = (dict(banks=v['retake_banks'], targets=info['vocal_targets'][stem.rsplit('_v', 1)[0]])
                         if v.get('retake_banks') else None)
                jobs.append((stem, lambda up=up, wp=wp, windows=v.get('subharmonics'), retry=retry: render.render_vocal(
                    up, wp, steps=a.steps, log=wp + '.log', dotnet_runtime=info.get('dotnet_runtime'),
                    subharmonics=windows, retry=retry)))
        if render.render_all(jobs, workers=a.workers):
            raise SystemExit(2)
        return
    if a.cmd in ('verify', 'verify-audio'):
        if verification_failures(verify(a.dir, a.score, a.config)):
            raise SystemExit(2)
        if a.cmd == 'verify-audio':
            from . import vocal_qa

            if vocal_qa.save_report(a.dir, a.score, a.config)['errors']:
                raise SystemExit(2)
        return
    if a.cmd == 'midi':
        from . import midi as midi_mod
        cfg = _cfg(a.config)
        sc = load_performance(a.score, cfg)
        out = a.out or os.path.splitext(a.score)[0] + '.midi'
        programs = cfg.get('midi_programs') or {}
        midi_mod.write_score_midi(sc, out, title=os.path.splitext(os.path.basename(a.score))[0],
                                  programs=programs)
        print(f'完成：{out} ({os.path.getsize(out) // 1024} KB，{len(sc.parts)} 声部)')
        return


if __name__ == '__main__':
    main()