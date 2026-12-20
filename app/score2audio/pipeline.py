from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, List
from xml.etree.ElementTree import ParseError

from . import english, piano, render, rhythmic_voice, spoken, ustx
from .score import Score, load


def vocal_overlaps(score: Score, vocal_ids: list[str]) -> list[str]:
    problems = []
    for pid in vocal_ids:
        part = score.parts[pid]
        for staff in range(1, part.staves + 1):
            merged = ustx.merge_ties(part.voiced(staff))
            groups = ustx.sung_groups([n for n in merged if not n.grace])
            previous = None
            previous_on = occupied_until = count = 0
            samples = []
            for head, notes in groups:
                on = ustx._t(head.on)
                end = on + ustx._sung_duration(notes)
                overlap = occupied_until - on
                if previous is not None and overlap > 0:
                    if previous.voice != head.voice or previous_on == on or overlap > 1:
                        count += 1
                        if len(samples) < 4:
                            samples.append(
                                f'm{previous.measure} v{previous.voice} MIDI {previous.midi}'
                                f' 与 m{head.measure} v{head.voice} MIDI {head.midi}'
                                f'（播放 tick {on}，重叠 {overlap} tick）')
                if end > occupied_until:
                    previous, previous_on, occupied_until = head, on, end
            if count:
                problems.append(f'{pid} {part.name} 谱表 {staff} 有 {count} 个重叠起音。'
                                f'需按原谱拆成独立歌者轨后再渲染。{"、".join(samples)}')
    return problems


def pronunciation_problems(score: Score, vocal_ids: list[str], performance: dict, *, selection=False) -> list[str]:
    errors = []
    settings = (('english_pronunciations', ustx.PHONEMIZER_EN),
                ('mandarin_pronunciations', ustx.PHONEMIZER_ZH))
    for field, phonemizer in settings:
        for pid, words in (performance.get(field) or {}).items():
            associated = [part for part in score.parts.values() if part.pid == pid or part.source_pid == pid]
            singing = [part for part in associated if part.pid in vocal_ids and not part.wordless]
            instrumental = [part for part in associated if part.program_explicit and type(part.program) is int]
            if not singing and (instrumental or selection):
                continue
            if not singing:
                errors.append(f'{field} 发音配置找不到演唱轨 {pid}')
                continue
            emitted = set()
            for part in singing + instrumental:
                for staff in range(1, part.staves + 1):
                    notes = ustx.merge_ties(part.voiced(staff))
                    groups = ustx.sung_groups([n for n in notes if not n.grace])
                    lyrics = ustx._render_lyrics(groups, phonemizer)
                    if phonemizer == ustx.PHONEMIZER_EN:
                        lyrics = [english.word_key(word) for word in lyrics]
                    emitted.update(lyrics)
            if not selection and (missing := set(words) - emitted):
                errors.append(f'{pid} 原谱演唱词找不到已登记的发音 {", ".join(sorted(missing))}')
    from .language import LANGUAGE_NAMES, normalize_language

    general = performance.get('pronunciations') or {}
    for pid, entry in general.items():
        associated = [part for part in score.parts.values() if part.pid == pid or part.source_pid == pid]
        singing = [part for part in associated if part.pid in vocal_ids and not part.wordless]
        instrumental = [part for part in associated if part.program_explicit and type(part.program) is int]
        if not singing and (instrumental or selection):
            continue
        if not singing:
            errors.append(f'pronunciations 发音配置找不到演唱轨 {pid}')
            continue
        if not isinstance(entry, dict) or not entry:
            errors.append(f'{pid} 的 pronunciations 配置应为词表或语言分组')
            continue
        flat = all(isinstance(value, (list, tuple)) for value in entry.values())
        groups = [('', entry)] if flat else [
            (normalize_language(str(key)) or str(key).lower(), value)
            for key, value in entry.items() if isinstance(value, dict)]
        if not flat and len(groups) != len(entry):
            errors.append(f'{pid} 的 pronunciations 语言分组格式无效')
            continue
        for lang, words in groups:
            targets = singing
            if lang:
                targets = [part for part in singing
                           if normalize_language(part.lyric_language) in ('', lang)]
            if not targets:
                errors.append(f'{pid} 的 pronunciations 语言 {lang} 找不到对应演唱轨')
                continue
            code = lang or normalize_language(targets[0].lyric_language) or 'en'
            phonemizer = ustx.LANGUAGE_PHONEMIZERS.get(code)
            if not phonemizer or phonemizer not in ustx.WORD_PHONEMIZERS:
                errors.append(f'{pid} 的 pronunciations 语言 {code} 没有词级音素器')
                continue
            emitted = set()
            for part in targets:
                for staff in range(1, part.staves + 1):
                    notes = ustx.merge_ties(part.voiced(staff))
                    groups_ = ustx.sung_groups([n for n in notes if not n.grace])
                    lyrics = ustx._render_lyrics(groups_, phonemizer)
                    emitted.update(english.word_key(word) for word in lyrics)
            if not selection and (missing := set(words) - emitted):
                label = LANGUAGE_NAMES.get(code, code)
                errors.append(f'{pid} 原谱{label}演唱词找不到已登记的发音 {", ".join(sorted(missing))}')
    return errors


def preflight(score_path: str, cfg: dict) -> dict:
    from .performance import _performance_settings, load_performance, render_parts, speech_binding
    from . import audio_selection, instruments

    errors: List[str] = []
    warns: List[str] = []
    checks: Dict[str, bool] = {}

    def need(path: str, label: str, fatal: bool = True):
        ok = os.path.exists(path)
        checks[label] = ok
        if not ok:
            (errors if fatal else warns).append(f'缺少 {label}: {path}')
        return ok

    if not need(score_path, '乐谱'):
        return dict(errors=errors, warns=warns, checks=checks)

    vocal_ids, piano_id = [], None
    needs_singers = False
    performance = _performance_settings(score_path, cfg)
    custom_audio = (cfg.get('_editor_audio') is not None
                    or audio_selection.is_custom(performance.get('editor_mixer')))
    try:
        performance_score = load_performance(score_path, cfg)
        vocal_ids, roles, piano_id = render_parts(performance_score, cfg, performance.get('editor_mixer'))
    except (OSError, ValueError, KeyError, ParseError) as exc:
        errors.append(f'读取演唱谱失败（{exc}）')
        checks['演唱谱可读'] = False
    else:
        checks['演唱谱可读'] = True
        needs_singers = any(performance_score.parts[pid].voiced() for pid in vocal_ids)
        if any(instruments.orchestral(part) and part.voiced() for part in performance_score.parts.values()):
            need(str(instruments.FLUID), 'FluidSynth')
            need(str(instruments.BANK), 'MuseScore General 音色库')
        empty = []
        for pid in vocal_ids:
            part = performance_score.parts[pid]
            for staff in range(1, part.staves + 1):
                has_vocal = any(note.staff == staff and not note.grace and
                                (not note.rest or note.rhythmic_lyric or note.delivery == 'spoken')
                                for note in part.notes)
                if not has_vocal:
                    empty.append(f'{pid} {part.name} 谱表 {staff}')
        checks['人声谱表有可唱音符'] = not empty
        if empty:
            errors.append('这些人声谱表没有可合成音符，请核对原谱或从演唱编制移除确属全休止的谱表。'
                          + '、'.join(empty))
        overlaps = vocal_overlaps(performance_score, vocal_ids)
        checks['人声谱表无重叠起音'] = not overlaps
        errors.extend(overlaps)
        from . import syllable_phonemizer
        from .divisi import _part_pronunciations

        for pid in vocal_ids:
            part = performance_score.parts.get(pid)
            if part is None or part.wordless or not any(n.lyric.strip() for n in part.notes):
                continue
            report = syllable_phonemizer.plan_part_syllable_languages(
                part, pronunciations=_part_pronunciations(part, performance))
            if report.summary.get('mixed_words'):
                samples = [f'{p.word}({"/".join(s.language for s in p.segments)})'
                           for p in report.plans if p.mixed][:4]
                fallback = report.summary.get('cross_lingual_fallback', 0)
                warns.append(
                    f'{pid} 词内逐音节语言切换 {report.summary["mixed_words"]} 词：'
                    + '、'.join(samples)
                    + (f'；其中 {fallback} 段词级音素器按音节段回退' if fallback else ''))
        glissando_errors = performance_score.gliss_problems(vocal_ids)
        checks['人声滑音端点成对'] = not glissando_errors
        errors.extend(glissando_errors)
        errors.extend(pronunciation_problems(performance_score, vocal_ids, performance, selection=custom_audio))
        speech_settings = performance.get('spoken_voice')
        try:
            binding = speech_binding(score_path, performance_score, cfg, speech_settings)
            if binding is not None:
                spoken.verify(binding)
            else:
                errors.extend(rhythmic_voice.missing(performance_score, vocal_ids))
        except (OSError, ValueError, KeyError, EOFError) as exc:
            errors.append(f'外部说白复核未通过：{exc}')
        if custom_audio:
            errors.extend(audio_selection.pending_review(performance, performance_score, vocal_ids))
        from .performance import _vocal_plan

        selection_warnings: List[str] = []
        for pid in vocal_ids:
            part = performance_score.parts.get(pid)
            if part is not None:
                _vocal_plan(part, roles.get(pid, ''), cfg, performance, warnings=selection_warnings)
        warns.extend(dict.fromkeys(selection_warnings))

    if needs_singers:
        need(performance.get('dotnet_runtime') or render.DOTNET, 'dotnet')
        need(render.OPENUTAU_DLL, 'OpenUtau.dll')
        need(render.SINGERS, '声库目录')
        need(os.path.join(os.path.dirname(render.DOTNET), 'Cache'), 'DiffSinger Cache', fatal=False)
        need(os.path.join(os.path.dirname(render.DOTNET), 'Dependencies', 'nsf_hifigan'), '全局声码器', fatal=False)
    ff = os.environ.get('SCORE2AUDIO_FFMPEG', render.FFMPEG)
    need(ff, 'ffmpeg')

    if piano_id:
        need(render.SFIZZ, 'sfizz_render')
        need(performance.get('piano_sfz') or cfg.get('piano_sfz') or render.PIANO_SFZ, '钢琴音色库')

    if not custom_audio:
        errors.extend(performance.get('audio_review') or [])
    selected = [spec[0] for plan in (performance.get('voices') or {}).values() for spec in plan]
    for name in dict.fromkeys([*(cfg.get('singers') or {}), *selected] if needs_singers else []):
        bank = Path(render.SINGERS) / name
        if not need(bank, f'声库 {name}'):
            continue
        cy = bank / 'character.yaml'
        if cy.is_file() and 'subbanks' not in cy.read_text(encoding='utf-8'):
            warns.append(f'声库 {name} 缺 subbanks（OpenUtau 会报 No subbanks defined）')
        hints = (cfg.get('english_hints') or {}).get(name)
        if hints:
            for path in dict.fromkeys(english.hint_files(bank, hints)):
                need(path, f'{name} 音素数据 {path.relative_to(bank)}')

    av = render.available_gb()
    w = render.safe_workers(int(cfg.get('workers', 4)))
    checks['可用内存GB'] = round(av, 1)
    if av < 5:
        warns.append(f'可用内存仅 {av:.1f} GB，并发限制为 {w}，渲染会较慢')
    print(f'  并发上限 {w}（可用内存 {av:.1f} GB，每路预留 {render.GB_PER_JOB} GB）')
    return dict(errors=errors, warns=warns, checks=checks, workers=w,
                available_gb=round(av, 1))


def analyze(score_path: str) -> dict:
    from .performance import PIANO_KEYS

    sc = load(score_path)
    named_pianos = {pid for pid, part in sc.parts.items()
                    if any(key in part.name.lower() for key in PIANO_KEYS)}
    roles: Dict[str, dict] = {}
    for pid, p in sc.parts.items():
        v = p.voiced()
        if not v:
            continue
        mid = [n.midi for n in v]
        roles[pid] = dict(name=p.name, notes=len(v),
                          low=min(mid), high=max(mid), staves=p.staves)
    orn = {}
    for pid, p in sc.parts.items():
        if pid in named_pianos or p.staves > 1 or len(p.voiced()) > 900:
            orn[pid] = piano.ornaments_report(sc, p)
    from . import language as lyric_language

    lyr = ''.join((n.lyric or '') for p in sc.parts.values() for n in p.notes)
    latin = sum(1 for c in lyr if c.isascii() and c.isalpha())
    cjk = sum(1 for c in lyr if '\u4e00' <= c <= '\u9fff')
    cyr = sum(1 for c in lyr if '\u0400' <= c <= '\u04ff')
    lyric_tokens = [word for p in sc.parts.values()
                    for words in lyric_language.reconstruct_words(p.notes).values()
                    for word, _ in words]
    lang = lyric_language.dominant_language(lyric_tokens) or (
        'zh' if cjk >= latin and cjk >= cyr else ('en' if latin >= cyr else 'ru'))
    warns: List[str] = []
    errors: List[str] = []
    if cyr and lang != 'ru':
        warns.append('歌词含西里尔字母但主语言检测不是俄语，请核对语言标签与音素器')
    if len(sc.time_sigs) < 2:
        warns.append('谱面只有单一拍号（若原谱有变化拍，OMR 可能丢了）')
    for pid, r in roles.items():
        if pid in named_pianos or r['staves'] > 1 or r['notes'] > 900:
            continue
        if r['high'] > 88 or r['low'] < 36:
            warns.append(f"{pid} {r['name']} 音域 {r['low']}~{r['high']} 异常，"
                         '检查 8vb 谱号 / transpose')
    return dict(duration_s=round(sc.q2s(sc.end), 1),
                bars_original=len(sc.bars), bars_played=len(sc.order),
                tempos=[(round(q, 1), round(b, 1)) for q, b in sc.tempos],
                time_sigs=sc.time_sigs, roles=roles, ornaments=orn,
                language=lang, lyric_chars=dict(zh=cjk, en=latin, ru=cyr),
                warns=warns, errors=errors)


def qa(mp3: str, expected_s: float, ff: str = None) -> dict:
    import numpy as np
    import soundfile as sf
    ff = ff or os.environ.get('SCORE2AUDIO_FFMPEG', render.FFMPEG)
    out = dict(exists=os.path.exists(mp3))
    if not out['exists']:
        out['error'] = '未生成成品 MP3'
        return out
    tmp = mp3 + '.qa.wav'
    try:
        result = subprocess.run([ff, '-hide_banner', '-loglevel', 'error', '-y', '-i', mp3,
                                 '-ar', '44100', '-ac', '1', tmp],
                                capture_output=True, text=True)
        if result.returncode:
            out['error'] = result.stderr.strip() or '成品 MP3 解码失败'
            return out
        x, sr = sf.read(tmp)
    except (OSError, RuntimeError) as exc:
        out['error'] = str(exc)
        return out
    finally:
        if os.path.isfile(tmp):
            os.remove(tmp)
    if not len(x):
        out['error'] = '成品 MP3 无音频帧'
        return out
    if not np.any(x):
        out['error'] = '成品 MP3 全程静音'
        return out
    out['duration_s'] = round(len(x) / sr, 1)
    out['duration_delta_s'] = round(len(x) / sr - expected_s, 1)
    fr = int(sr * 0.5)
    n = len(x) // fr
    r = np.sqrt((x[:n * fr].reshape(n, fr) ** 2).mean(1)) + 1e-12
    db = 20 * np.log10(r)
    holes = [round(i * 0.5, 1) for i in np.where(db < -45)[0]]
    runs: List[tuple] = []
    for t in holes:
        if runs and t - runs[-1][0] - runs[-1][1] < 0.6:
            runs[-1] = (runs[-1][0], round(t - runs[-1][0] + 0.5, 1))
        else:
            runs.append((t, 0.5))
    long_holes = [h for h in runs if h[1] > 4.0]
    out['silent_holes'] = len(runs)
    out['silent_holes_sample'] = runs[:8]
    out['long_holes'] = long_holes
    N, H = 2048, 1024
    noisy = voiced = 0
    window = np.hanning(N)
    for i in range(0, len(x) - N + 1, H):
        seg = x[i:i + N]
        if np.sqrt((seg ** 2).mean()) < 0.012:
            continue
        voiced += 1
        X = np.abs(np.fft.rfft(seg * window)) + 1e-9
        if np.exp(np.log(X).mean()) / X.mean() > 0.30:
            noisy += 1
    out['noisy_frame_pct'] = round(100 * noisy / max(voiced, 1), 2)
    NB, NH = 1024, 512
    art = 0
    art_times: List[float] = []
    window = np.hanning(NB)
    fr = np.fft.rfftfreq(NB, 1.0 / sr)
    high = (fr >= 3000) & (fr <= 8000)
    all_audio = (fr > 80) & (fr < 11000)
    for i in range(0, len(x) - NB + 1, NH):
        seg = x[i:i + NB]
        rms = np.sqrt((seg ** 2).mean())
        if rms < 0.012:
            continue
        X = np.abs(np.fft.rfft(seg * window)) + 1e-9
        hf = X[high]
        if hf.size == 0:
            continue
        tot = X[all_audio].sum()
        if hf.max() / hf.sum() > 0.45 and hf.sum() / tot > 0.55:
            art += 1
            if len(art_times) < 20:
                art_times.append(round(i / sr, 2))
    out['artifact_frames'] = art
    out['artifact_times_sample'] = art_times
    pr = subprocess.run([ff, '-hide_banner', '-i', mp3,
                         '-af', 'ebur128=framelog=quiet', '-f', 'null', '-'],
                        capture_output=True, text=True)
    m = re.search(r'I:\s*(-?[\d.]+) LUFS', pr.stderr)
    if m:
        out['lufs'] = float(m.group(1))
    warns = []
    if abs(out.get('duration_delta_s', 0)) > 12:
        warns.append(f"成品时长与谱面差 {out['duration_delta_s']}s，检查速度/反复")
    if len(long_holes) > 2:
        warns.append(f"长静音空洞 {len(long_holes)} 段 {long_holes[:4]}，可能有音素化失败")
    if out.get('noisy_frame_pct', 0) > 8:
        warns.append(f"非乐音帧 {out['noisy_frame_pct']}%，检查换气音/声库音域")
    if out.get('artifact_frames', 0) > 40:
        warns.append(f"高频窄带伪影 {out['artifact_frames']} 帧"
                     f"（样例 {out['artifact_times_sample'][:5]}s），"
                     f"像鸟叫——检查人声声库，必要时启用 artifact_suppress")
    out['warns'] = warns
    return out


def run(score: str, outdir: str, cfg_path: str = None, mp3: str = None,
        lufs: float = -14.0, workers: int = 4, voices: int = None,
        fresh: bool = False, strict: bool = True, progress=None,
        steps: int = None) -> dict:
    from . import cli
    import shutil

    cfg = cli._cfg(cfg_path)
    if workers:
        cfg.setdefault('workers', workers)
    report: dict = {'score': score, 'out': outdir}
    render_percent = 10.0

    def report_progress(stage, message, *, percent=None, completed=None, total=None,
                        active=True, **extra):
        if progress:
            progress(stage, message, percent=percent, completed=completed,
                     total=total, active=active, **extra)

    def on_render(stage, message, *, percent=None, completed=None, total=None,
                  active=True, **extra):
        nonlocal render_percent
        if percent is not None:
            render_percent = max(render_percent, 10.0 + max(0.0, min(100.0, float(percent))) * 76.0 / 100.0)
        report_progress("render", message, percent=render_percent, completed=completed,
                        total=total, active=active, **extra)

    report_progress("preflight", "正在检查渲染环境", percent=1)
    print('=== [1/6] 环境自检 preflight ===', flush=True)
    pf = preflight(score, cfg)
    report['preflight'] = pf
    for w in pf['warns']:
        print('  ⚠', w, flush=True)
    if pf['errors']:
        for e in pf['errors']:
            print('  ✗', e, flush=True)
        report['status'] = 'blocked:preflight'
        report_progress("error", "渲染前检查未通过", percent=1, active=False)
        _save(outdir, report)
        return report
    report_progress("preflight", "环境检查通过", percent=4)

    print('=== [2/6] 乐谱自检 analyze ===', flush=True)
    an = analyze(score)
    report['analyze'] = an
    print(f"  时长 {an['duration_s']}s | 小节 {an['bars_original']} -> "
          f"播放 {an['bars_played']} | 速度 {len(an['tempos'])} 处 | "
          f"拍号 {len(an['time_sigs'])} 处 | 歌词语言 {an['language']}", flush=True)
    for pid, o in an['ornaments'].items():
        print(f"  {pid} 演奏法: 琶音 {o['arpeggio']} / 倚音 {o['grace']} / "
              f"颤音 {o['trill']} / 震音 {o['tremolo']}", flush=True)
    for w in an['warns']:
        print('  ⚠', w, flush=True)
    if an['errors']:
        for e in an['errors']:
            print('  ✗', e, flush=True)
        report['status'] = 'blocked:analyze'
        report_progress("error", "乐谱自检未通过", percent=8, active=False)
        _save(outdir, report)
        return report
    report_progress("analyze", f"已分析乐谱（{an['duration_s']} 秒，{an['bars_played']} 小节）", percent=8)

    if fresh and os.path.isdir(outdir):
        shutil.rmtree(outdir)

    workers_effective = pf['workers']
    if workers and 0 < int(workers) < workers_effective:
        workers_effective = max(1, int(workers))
    print('=== [3/6] 建模 + 渲染（自适应并发/断点续跑/失败重试）===', flush=True)
    report_progress("build", "正在建模并生成分轨", percent=10)
    info = cli.build(score, outdir, cfg_path, steps=steps, workers=workers_effective,
                     voices_per_part=voices, progress=on_render)
    report['render_failed'] = info.get('render_failed', [])
    if report['render_failed']:
        print('  ✗ 渲染失败：', report['render_failed'], flush=True)
        report['status'] = 'blocked:render'
        report_progress("error", f"分轨渲染失败：{', '.join(report['render_failed'])}",
                        percent=render_percent, active=False)
        _save(outdir, report)
        return report
    report_progress("render", "全部分轨渲染完成", percent=86)

    report_progress("verify", "正在逐音核对分轨", percent=88)
    print('=== [4/6] 逐音核对 verify ===', flush=True)
    ver = cli.verify(outdir, score, cfg_path)
    bad = cli.verification_failures(ver)
    report['verify'] = {'tracks': len(ver), 'bad': bad}
    rhythmic = {name: data for name, data in ver.items() if name.endswith('_rhythmic.wav')}
    if rhythmic:
        report['rhythmic_voice'] = rhythmic
    speech = {name: data for name, data in ver.items() if name.endswith('.spoken.wav')}
    if speech:
        report['spoken_voice'] = speech
    if bad and strict:
        print('  ✗ 核对未通过的分轨：', bad, flush=True)
        report['status'] = 'blocked:verify'
        report_progress("error", f"分轨核对未通过：{', '.join(bad)}", percent=88, active=False)
        _save(outdir, report)
        return report

    vocal_warns = []
    if not bad:
        from . import vocal_qa

        f0 = vocal_qa.save_report(outdir, score, cfg_path)
        report['vocal_qa'] = f0
        if f0['errors'] or strict and (f0['counts'].get('octave') or f0['glissandi_unverified']):
            report['status'] = 'blocked:vocal-qa'
            report_progress("error", "人声分轨音高核对未通过", percent=90, active=False)
            _save(outdir, report)
            return report
        counts = f0['counts']
        if any(counts.get(k) for k in ('octave', 'off_pitch', 'silent')):
            vocal_warns.append(f'人声分轨八度偏差 {counts.get("octave", 0)}，'
                               f'其他音高偏差 {counts.get("off_pitch", 0)}，'
                               f'静音音符 {counts.get("silent", 0)}（同轨有其他歌者通过 '
                               f'{f0["silent_with_matching_layer"]}），见 vocal_qa.json')

    report_progress("mix", "正在混音与响度归一", percent=93)
    print('=== [5/6] 混音 + 响度归一 ===', flush=True)
    mp3 = mp3 or os.path.join(outdir, 'final.mp3')
    os.makedirs(os.path.dirname(mp3) or '.', exist_ok=True)
    cli.mix_and_export(outdir, cfg_path, mp3, lufs)
    report['mp3'] = mp3

    report_progress("qa", "正在验收成品音频", percent=97)
    print('=== [6/6] 成品验收 qa ===', flush=True)
    q = qa(mp3, an['duration_s'])
    report['qa'] = q
    if q.get('error'):
        print('  ✗ 成品验收失败：', q['error'], flush=True)
        report['status'] = 'blocked:qa'
        report_progress("error", f"成品验收失败：{q['error']}", percent=97, active=False)
        _save(outdir, report)
        return report
    q['warns'] = q.get('warns', []) + vocal_warns
    for w in q.get('warns', []):
        print('  ⚠', w, flush=True)
    report['status'] = 'ok' if not q.get('warns') else 'ok-with-warnings'
    _save(outdir, report)
    report_progress("done", f"音频完成（{report['status']}）", percent=100, active=False)
    print(f"=== 完成：{mp3}（{report['status']}）===", flush=True)
    return report


def _save(outdir: str, report: dict) -> None:
    os.makedirs(outdir, exist_ok=True)
    json.dump(report, open(os.path.join(outdir, 'report.json'), 'w',
                           encoding='utf-8'), ensure_ascii=False, indent=2)
    with open(os.path.join(outdir, 'report.md'), 'w', encoding='utf-8') as f:
        f.write(f"# score2audio 运行报告\n\n状态：**{report.get('status')}**\n\n")
        f.write(f"- 乐谱：`{report['score']}`\n")
        an = report.get('analyze') or {}
        f.write(f"- 时长 {an.get('duration_s')}s，小节 {an.get('bars_original')}"
                f" -> {an.get('bars_played')}，歌词语言 {an.get('language')}\n")
        for pid, o in (an.get('ornaments') or {}).items():
            f.write(f"- {pid} 演奏法：琶音 {o['arpeggio']}、倚音 {o['grace']}、"
                    f"颤音 {o['trill']}、震音 {o['tremolo']}\n")
        pf = report.get('preflight') or {}
        if pf.get('errors'):
            f.write('\n## 渲染前阻断\n' + ''.join(f'- {e}\n' for e in pf['errors']))
        if pf.get('warns'):
            f.write('\n## 环境警告\n' + ''.join(f'- {w}\n' for w in pf['warns']))
        if an.get('warns'):
            f.write('\n## 乐谱警告\n' + ''.join(f'- {w}\n' for w in an['warns']))
        if report.get('render_failed'):
            f.write('\n## 渲染失败\n' + ''.join(
                f'- {x}\n' for x in report['render_failed']))
        q = report.get('qa') or {}
        if q:
            f.write(f"\n## 成品\n- {report.get('mp3')}\n"
                    f"- 时长 {q.get('duration_s')}s（差 {q.get('duration_delta_s')}s）\n"
                    f"- 响度 {q.get('lufs')} LUFS\n"
                    f"- 静音空洞 {q.get('silent_holes')} 段，长空洞 {len(q.get('long_holes') or [])}\n"
                    f"- 非乐音帧 {q.get('noisy_frame_pct')}%\n"
                    f"- 高频窄带伪影帧（鸟叫）{q.get('artifact_frames')}\n")
        if report.get('verify'):
            f.write(f"\n## 逐音核对\n- {report['verify']['tracks']} 条分轨，"
                    f"不一致 {report['verify']['bad']}\n")
        if report.get('rhythmic_voice'):
            f.write('\n## 无定音人声\n')
            for stem, row in report['rhythmic_voice'].items():
                f.write(f'- {stem} 起音 {row["expected"]}，波形未通过 {row["missing"]}\n')
        if report.get('vocal_qa'):
            vocal = report['vocal_qa']
            counts = vocal['counts']
            f.write(f"\n## 人声波形\n- {vocal['tracks']} 条分轨，命中 {counts.get('match', 0)}，"
                    f"八度偏差 {counts.get('octave', 0)}，其他音高偏差 {counts.get('off_pitch', 0)}\n"
                    f"- 逐音报告 `{vocal['report_path']}`\n")
            for error in vocal['errors']:
                f.write(f'- 分轨无法检查 {error}\n')
            for lane, start, midi in vocal['glissandi_unverified']:
                f.write(f'- 未验出原写滑音 {lane}，从 {start} s、MIDI {midi} 开始\n')
