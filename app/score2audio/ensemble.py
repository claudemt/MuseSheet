import re

import numpy as np
from scipy.ndimage import gaussian_filter1d, minimum_filter1d, maximum_filter1d, uniform_filter1d

from . import ustx

FPS = 20


def activity(part, score):
    named = bool(re.search(r'\bsolo(?:ist)?\b|独唱|领唱|獨唱|領唱', part.name, re.I))
    spans = []
    for staff in range(1, part.staves + 1):
        notes = ustx.merge_ties(part.voiced(staff))
        for head, group in ustx._merge_melisma([n for n in notes if not n.grace]):
            text = head.lyric.strip(' .,!?;:…，。！？；：、').lower()
            backing = (part.wordless or ustx.open_vowel(text) or
                       text in {'', '呜', '哦', '嗯', '唔', '喔', 'oo', 'ooh', 'oh', 'mmm'})
            solo = named if head.solo is None else head.solo
            kind = 'solo' if solo else 'vowel' if backing else 'lyric'
            start = round(score.q2s(head.on), 4)
            end = round(score.q2s(group[-1].on + group[-1].dur), 4)
            if spans and spans[-1][2] == kind and spans[-1][1] == start:
                spans[-1][1] = end
            else:
                spans.append([start, end, kind])
    return spans


def _sustained(mask):
    closed = minimum_filter1d(maximum_filter1d(mask, 7), 7)
    return maximum_filter1d(minimum_filter1d(closed, 13), 13)


def envelopes(parts, powers, cfg):
    if not powers:
        return {}
    n = max(map(len, powers.values()))
    families = {}
    for pid in powers:
        families.setdefault(parts[pid].get('source_pid') or pid, []).append(pid)
    state = np.zeros((len(families), n), dtype=np.int8)
    energy = np.zeros_like(state, dtype=float)
    for i, pids in enumerate(families.values()):
        for pid in pids:
            power = powers[pid]
            energy[i, :len(power)] += power
            for a, b, kind in parts[pid].get('activity', ()):
                lane = state[i, max(0, round(a*FPS)):max(0, round(b*FPS))]
                np.maximum(lane, {'vowel': 1, 'lyric': 2, 'solo': 3}[kind], out=lane)
    if not np.any(state):
        return {}
    active = state > 0
    valid = active & (energy > 10**(-48/10))
    def smooth(x):
        return uniform_filter1d(x.astype(float), 23, axis=1)
    weight = smooth(valid)
    levels = 10*np.log10(np.maximum(1e-10, smooth(energy*valid) / np.maximum(weight, .001)))
    reliable = active & (weight > .25)
    solo = state == 3
    alone = active & (active.sum(axis=0) == 1) & (len(families) > 1)
    lead = (state == 2) & ((state >= 2).sum(axis=0) == 1) & (active.sum(axis=0) > 1)
    focus = np.array([_sustained(m) for m in (alone | lead)]) | solo
    together = reliable & ~focus
    mean = (levels*together).sum(axis=0) / np.maximum(1, together.sum(axis=0))
    limit = cfg.get('balance_limit_db', 4.)
    correction = np.clip((mean-levels)*.72, -limit, limit) * together
    correction += focus * reliable * cfg.get('solo_gain_db', 4.)
    gains = gaussian_filter1d(correction, 3.2, axis=1)
    return {pid: gains[i] for i, pids in enumerate(families.values()) for pid in pids}


def apply(wave, db, sr):
    hop = sr // FPS
    centers = np.arange(len(db))*hop + hop/2
    for a in range(0, len(wave), sr*5):
        chunk = wave[a:a+sr*5]
        curve = np.interp(np.arange(a, a+len(chunk)), centers, db)
        chunk *= (10**(curve/20))[:, None]
