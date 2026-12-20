import collections
import re
import pymupdf
from .. import omrconf
from .vec import page_data, staves
from .build import (FILLED, HALF, WHOLE, NAMES, REST4a, REST4b, REST8, clef_at, group_attacks,
                    head_center, measure_bounds, pitch_from_y, sys_of)

DIV = omrconf.DIV
BAR = omrconf.BAR
ALLOWED = [(16,'whole',0),(12,'half',1),(8,'half',0),(6,'quarter',1),(4,'quarter',0),
           (3,'eighth',1),(2,'eighth',0),(1,'16th',0)]

def head_pitch(h, st, clef):
    yc = head_center(h)
    nm, oc, step = pitch_from_y(yc, st, clef)
    return NAMES[nm], oc, step, yc

def rests_in(pd, st, x0, x1):
    out = []
    for g in pd['glyphs']:
        if g['gid'] in (REST8, REST4a, REST4b) and x0-1 <= g['x'] <= x1+1 \
           and (st['top']-16) <= g['y'] <= (st['bottom']+18):
            out.append(g)
    return out

def snap(dur):
    return min(ALLOWED, key=lambda t: abs(t[0]-dur))

RESTDUR = dict(omrconf.RESTDUR)

def rhythm(items, x0, x1):
    if not items: return [], []
    span = x1 - x0
    if span <= 0: span = 1
    fixed = {i: RESTDUR.get(it.get('gid'), 2) for i, it in enumerate(items) if it['kind'] == 'rest'}
    remain = BAR - sum(fixed.values())
    note_idx = [i for i in range(len(items)) if i not in fixed]
    raw = []
    if note_idx:
        total_gap = 0.0
        gaps = {}
        for j, i in enumerate(note_idx):
            nx = items[note_idx[j+1]]['x'] if j+1 < len(note_idx) else x1
            gaps[i] = max(nx - items[i]['x'], 0.1)
            total_gap += gaps[i]
        for i in range(len(items)):
            raw.append(remain*gaps[i]/total_gap if i in gaps else fixed.get(i, 0))
    else:
        raw = [fixed.get(i, 0) for i in range(len(items))]
    durs = [max(1, snap(d)[0]) for d in raw]
    durs = [min(d, BAR) for d in durs]
    s = sum(durs)
    guard = 0
    while s != BAR and guard < 200:
        guard += 1
        if s > BAR:
            i = max(range(len(durs)), key=lambda k: durs[k])
            if durs[i] > 1:
                durs[i] -= 1; s -= 1
            else: durs = durs[:-1]; s -= 1
        else:
            i = max(range(len(durs)), key=lambda k: durs[k])
            ok = [a for a in ALLOWED if a[0] > durs[i]]
            if ok:
                durs[i] = min(ok, key=lambda a: a[0])[0]; s += 1
            else:
                durs[-1] += 1; s += 1
    ons = []; t = 0
    for d in durs:
        ons.append(t); t += d
    return ons, durs

def dur_type(d):
    for v, name, dot in ALLOWED:
        if v == d: return name, dot
    return 'quarter', 0

def collect_measure(info, si, mi):
    s = info['syss'][si]
    bars = s['bars']
    x0, x1 = bars[mi], bars[mi+1]
    pd = info['pd']
    res = []
    for k, (staff, clef) in enumerate(zip(s['staves'], s['clefs'])):
        sidx = s['idx'][k]
        if clef is None:
            WARN.append('page%d sys%d staff%d 无谱号（标定不全？）' % (info['pd']['page'] + 1, si, sidx))
            res.append(dict(staff=sidx, clef=None, events=[], empty=True))
            continue
        heads = [h for h in info['assign'].get(sidx, []) if x0-1.5 <= h['x'] <= x1+1.5]
        groups = group_attacks(sorted(heads, key=lambda g: g['x']))
        rests = rests_in(pd, staff, x0, x1)
        items = []
        for g in groups:
            items.append(dict(kind='note', x=g[0]['x'], heads=g))
        for g in rests:
            items.append(dict(kind='rest', x=g['x'], gid=g['gid']))
        items.sort(key=lambda it: it['x'])
        if not items:
            res.append(dict(staff=sidx, clef=clef, events=[], empty=True))
            continue
        eff0 = x0
        if mi == 0:
            eff0 = max(x0, items[0]['x'] - 0.5)
        ons, durs = rhythm(items, eff0, x1)
        evs = []
        for it, on, d in zip(items, ons, durs):
            if it['kind'] == 'rest':
                evs.append(dict(kind='rest', onset=on, dur=d))
            else:
                ps = []
                for h in it['heads']:
                    nm, oc, step, yc = head_pitch(h, staff, clef)
                    ps.append(dict(name=nm, oct=oc, step=step, y=yc))
                ps.sort(key=lambda p: -p['step'])
                evs.append(dict(kind='note', onset=on, dur=d, notes=ps, x=it['x'],
                                gtype=it['heads'][0]['gid']))
        res.append(dict(staff=sidx, clef=clef, events=evs, empty=False))
    return res

def lyrics_for(info, si):
    s = info['syss'][si]
    tops = [st['top'] for st in s['staves']]
    bots = [st['bottom'] for st in s['staves']]
    out = collections.defaultdict(list)
    pairs = [(0, 1), (2, 3)]
    for t in info['txt']:
        if t['font'] != omrconf.LYRIC_FONT or abs(t['size']-omrconf.LYRIC_SIZE) > 1.2: continue
        y = t['y']
        for pi, (a, b) in enumerate(pairs):
            if b >= len(bots): continue
            lo, hi = bots[a]+1, tops[b]-3
            if lo <= y <= hi:
                tt = t['t'].replace('\u00ad','').strip()
                if tt and tt not in ('-','\u2013','\u2014'):
                    out[pi].append((t['x'], tt))
                break
    for k in out: out[k].sort()
    return out

PARTS = list(omrconf.PARTS)
WARN = []

def build_data(npages=10):
    from .build import load_gbox
    load_gbox()
    data = collections.defaultdict(dict)
    lyric_map = collections.defaultdict(dict)
    measure_order = []
    prev_kind = None
    last_choir = None
    next_no = 1
    for pno in range(npages):
        info = page_info(pno)
        for si, s in enumerate(info['syss']):
            nm = len(s['bars']) - 1
            if nm < 1 or s['kind'] == 'unknown':
                continue
            if s['kind'] == 'choir':
                cand = [n for n in s['nums'] if n >= next_no-1]
                start = min(cand) if cand else next_no
                meas = [start + i for i in range(nm)]
                next_no = start + nm
                last_choir = meas
            else:
                if prev_kind == 'choir' and last_choir and len(last_choir) == nm:
                    meas = last_choir
                else:
                    meas = [next_no + i for i in range(nm)]
                    next_no += nm
                last_choir = None
            lyric_map_sys = lyrics_for(info, si) if s['kind'] == 'choir' else {}
            for mi in range(nm):
                mno = meas[mi]
                if mno not in measure_order: measure_order.append(mno)
                evs = collect_measure(info, si, mi)
                if s['kind'] == 'choir':
                    for k, part in enumerate(PARTS[:4]):
                        data[part].setdefault(mno, []).extend(
                            [dict(e, staff=1) for e in evs[k]['events']])
                    for pi, lst in lyric_map_sys.items():
                        lo_x, hi_x = s['bars'][mi], s['bars'][mi+1]
                        row = [(tx, tt) for (tx, tt) in lst if lo_x-6 < tx <= hi_x+1]
                        if not row: continue
                        for k in (pi*2, pi*2+1):
                            part = PARTS[k]
                            notes = [x for x in evs[k]['events'] if x['kind'] == 'note']
                            for idx, n in enumerate(notes):
                                if idx < len(row):
                                    lyric_map[part].setdefault(mno, {})[n['onset']] = row[idx][1]
                                else:
                                    break
                else:
                    for k, stv in enumerate((1, 2)):
                        data['Piano'].setdefault(mno, []).extend(
                            [dict(e, staff=stv) for e in evs[k]['events']])
            prev_kind = s['kind']
    return data, lyric_map, sorted(measure_order)

if __name__ == '__main__':
    data, lm, order = build_data(1)
    print('measures', order)
    for part in PARTS:
        for mno in order[:4]:
            ev = data[part].get(mno, [])
            txt = ' '.join(
                ('R%d' % e['dur']) if e['kind'] == 'rest' else
                ('/'.join(f"{n['name']}{n['oct']}" for n in e['notes'])+f":{e['dur']}") +
                ('['+lm[part][mno][e['onset']]+']' if lm[part].get(mno, {}).get(e['onset']) else '')
                for e in ev)
            print(f'{part:8s} m{mno}: {txt[:140]}')


def staff_of_all_heads(pd):
    st = staves(pd)
    heads = [g for g in pd['glyphs'] if g['gid'] in (FILLED, HALF, WHOLE)]
    assign = collections.defaultdict(list)
    for h in heads:
        best = None; bd = 1e9
        for i, s in enumerate(st):
            d = 0 if s['top'] <= h['y'] <= s['bottom'] else min(abs(h['y']-s['top']), abs(h['y']-s['bottom']))
            if d < bd: bd = d; best = i
        if bd <= 20:
            assign[best].append(h)
    return st, assign

def times_texts(pno):
    out = []
    doc = pymupdf.open(omrconf.PDF)
    p = doc[pno]
    for b in p.get_text('dict')['blocks']:
        if b['type'] != 0: continue
        for l in b['lines']:
            for s in l['spans']:
                t = s['text']
                if not t.strip() or 'Maestro' in s['font']: continue
                out.append(dict(t=t, x=s['bbox'][0], x1=s['bbox'][2], y=s['bbox'][1], y1=s['bbox'][3],
                                size=round(s['size'],2), font=s['font'], italic='Italic' in s['font']))
    return out

def page_info(pno):
    pd = page_data(pno)
    st, assign = staff_of_all_heads(pd)
    syss = sys_of(pd)
    txt = times_texts(pno)
    out = []
    for kind, ss in syss:
        idx = [st.index(s) for s in ss]
        bars = measure_bounds(pd, ss)
        if len(bars) < 2:
            x0 = min(x['x0'] for x in ss); x1 = max(x['x1'] for x in ss)
            bars = [x0, x1]
        clefs = [clef_at(pd, s) for s in ss]
        nums = sorted([t for t in txt if t['italic'] and re.fullmatch(r'\d+', t['t'].strip())
                       and abs(t['size']-9.16) < 1.5
                       and (min(x['top'] for x in ss)-26) <= t['y'] <= (min(x['top'] for x in ss)-1)],
                      key=lambda t: t['x'])
        out.append(dict(kind=kind, staves=ss, idx=idx, bars=bars, clefs=clefs,
                        nums=[int(t['t']) for t in nums],
                        numx=[t['x'] for t in nums]))
    return dict(pd=pd, st=st, assign=assign, syss=out, txt=txt)
