from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
import yaml

from . import ustx, vocal_qa
from .score import Score

DEFAULT_BANKS = {
    'ning2_guang1': ['jiu3_tiao2_sha1_luo2', 'wen1_di2'],
    'Alemon': ['jiu3_tiao2_sha1_luo2', 'wen1_di2'],
    'jiu3_tiao2_sha1_luo2': ['wen1_di2', 'xiao1'],
    'wen1_di2': ['jiu3_tiao2_sha1_luo2'],
    **{name: ['wen1_di2', 'bai2_zhu2'] for name in
       ('zhong1_li2', 'na4_wei2_lai2_te4', 'di2_lu2_ke4', 'bai2_zhu2', 'xiao1')},
}


def _level(audio, row):
    start, end = row['start_s'], row['end_s']
    lo, hi = (round((start + (end-start)*p)*audio.samplerate) for p in (.3, .85))
    if lo >= len(audio) or hi <= lo:
        return -100.
    audio.seek(lo)
    x = audio.read(hi-lo, dtype='float32')
    return float(10*np.log10(np.mean(x*x) + 1e-10))


def assess(path, targets):
    rows = vocal_qa.measure_stem(path, targets)['notes']
    with sf.SoundFile(path) as audio:
        for row in rows:
            row['db'] = _level(audio, row)
    good = [r['db'] for r in rows if r['status'] == 'match']
    ref = float(np.median(good)) if good else -27.
    return rows, ref


def weak(row, ref):
    if 'end_midi' in row:
        return False
    return (row['status'] == 'silent' or row['db'] < min(-55, ref - 19) or
            (row['status'] in ('unvoiced', 'unstable') and
             (row['continuation'] or row['voiced_windows'] == 0 or
              row['db'] < ref - 7 or ustx.open_vowel(row['syllable']))))


def _isolated_take(notes, clock, missing, singer):
    from .render import SINGERS
    dictionary = Path(SINGERS)/singer/'dictionary-zh.txt'
    if not dictionary.is_file():
        return []
    from pypinyin import lazy_pinyin
    phones = {fields[0]: fields[1:] for line in dictionary.read_text(encoding='utf-8-sig').splitlines()
              if len(fields := line.split()) >= 2}
    def tick(seconds):
        left, right = 0, notes[-1]['position'] + notes[-1]['duration'] + 2*ustx.RES
        while left < right:
            mid = (left + right)//2
            if clock.q2s(mid/ustx.RES) < seconds:
                left = mid + 1
            else:
                right = mid
        return left

    result = []
    for i, row in enumerate(missing):
        pos = tick((row['start_s']+row['end_s'])/2)
        source = next((n for n in notes if n['position'] <= pos < n['position']+n['duration']), None)
        if not source or source['lyric'] == 'AP':
            continue
        text = source['lyric'].strip('，。！？；：、')
        if row['continuation']:
            if '[' in text and text.endswith(']'):
                sequence = text.split('[')[-1][:-1].split()
            elif len(text) == 1 and '\u4e00' <= text <= '\u9fff':
                sequence = phones.get(lazy_pinyin(text)[0], [])
            else:
                sequence = phones.get(text, [])
            if not sequence:
                continue
            text = f'a[{sequence[-1]}]'
        start = row['start_s'] - (.27 if row['continuation'] else .03)
        end = row['end_s'] + .27
        if i:
            start = max(start, (missing[i-1]['end_s']+row['start_s'])/2)
        if i+1 < len(missing):
            end = min(end, (row['end_s']+missing[i+1]['start_s'])/2)
        lo, hi = tick(start), tick(end)
        if hi <= lo:
            continue
        ms = 1000*(clock.q2s(hi/ustx.RES)-clock.q2s(lo/ustx.RES))
        result.append(dict(source, position=lo, duration=hi-lo, tone=row['midi'], lyric=text,
                           vibrato=dict(source['vibrato'], length=0, depth=0),
                           pitch=dict(snap_first=False, data=[dict(x=x, y=0, shape='l') for x in (0, ms)])))
    return result


def make_take(project, out, singer, missing, *, isolated=False):
    doc = yaml.load(Path(project).read_text(encoding='utf-8'), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))
    track = doc['tracks'][0]
    if track['phonemizer'] != ustx.PHONEMIZER_ZH:
        return False
    clock = Score({}, [(t['position']/ustx.RES, t['bpm']) for t in doc['tempos']], [], 0)
    part = doc['voice_parts'][0]
    notes = part['notes']
    keep = set()
    for i, note in enumerate(notes):
        if note['lyric'] == 'AP':
            continue
        a = clock.q2s(note['position']/ustx.RES)
        b = clock.q2s((note['position'] + note['duration'])/ustx.RES)
        if any(a < r['end_s']-.01 and b > r['start_s']+.01 for r in missing):
            keep.add(i)
            if i and notes[i-1]['position'] + notes[i-1]['duration'] == note['position']:
                keep.add(i-1)
            if i+1 < len(notes) and notes[i+1]['position'] == note['position'] + note['duration']:
                keep.add(i+1)
    if not keep:
        return False
    track.update(singer=singer, voice_color_names=[])
    part['notes'] = [notes[i] for i in sorted(keep)]
    if isolated:
        part['notes'] = _isolated_take(notes, clock, missing, singer)
        if not part['notes']:
            return False
    part['curves'] = [c for c in part.get('curves', []) if c['abbr'] != 'clr']
    Path(out).write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding='utf-8')
    return True


def blend(path, alternative, rows, ref, targets):
    affected = {r['start_s']: r for r in rows if weak(r, ref)}
    selected = [t for t in targets if round(t.start, 3) in affected]
    check, _ = assess(alternative, selected)
    usable = [r for r in check if r['status'] == 'match' and r['db'] > ref - 12]
    if not usable:
        return 0
    gain = 10**(np.clip(ref - np.median([r['db'] for r in usable]), -6, 6)/20)
    spans = []
    for row in usable:
        a, b = row['start_s'], row['end_s']
        if spans and spans[-1][1] == a:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    with sf.SoundFile(path, 'r+') as original, sf.SoundFile(alternative) as take:
        sr = original.samplerate
        if take.samplerate != sr or take.channels != original.channels:
            raise ValueError('补唱分轨的采样率或声道数不符')
        for a, b in spans:
            lo, hi = max(0, round(a*sr)), min(len(original), len(take), round(b*sr))
            if hi-lo < sr*.08:
                continue
            original.seek(lo)
            take.seek(lo)
            old = original.read(hi-lo, dtype='float32', always_2d=True)
            new = take.read(hi-lo, dtype='float32', always_2d=True)*gain
            fade = min(round(.035*sr), (hi-lo)//5)
            curve = np.sin(np.linspace(0, np.pi/2, fade))[:, None]**2
            new[:fade] = old[:fade]*(1-curve)+new[:fade]*curve
            new[-fade:] = old[-fade:]*curve+new[-fade:]*(1-curve)
            original.seek(lo)
            original.write(np.clip(new, -.99, .99))
    return len(usable)


def repair(project, wav, plan, synthesize):
    targets = [vocal_qa.PitchTarget(**t) for t in plan['targets']]
    rows, ref = assess(wav, targets)
    missing = [r for r in rows if weak(r, ref)]
    if not missing:
        return
    total = len(missing)
    starts = {r['start_s'] for r in missing}
    pending = [t for t in targets if round(t.start, 3) in starts]
    for i, bank in enumerate(plan['banks']):
        take = Path(wav).with_suffix(f'.retry{i}.ustx')
        result = take.with_suffix('.wav')
        if not make_take(project, take, bank, missing, isolated=i > 0):
            continue
        if not synthesize(str(take), str(result)):
            print(f'{Path(wav).name} {bank} 补唱失败，保留主轨', flush=True)
            continue
        blend(wav, result, missing, ref, pending)
        checked, _ = assess(wav, pending)
        missing = [r for r in checked if weak(r, ref)]
        if not missing:
            break
    print(f'{Path(wav).name} 补唱后通过 {total-len(missing)}/{total}', flush=True)
