from .vec import staves
from .. import omrconf

_G = omrconf.GIDS
FILLED, HALF, WHOLE, DOT = _G['FILLED'], _G['HALF'], _G['WHOLE'], _G['DOT']
FLAT, SHARP, NAT, DS = _G['FLAT'], _G['SHARP'], _G['NAT'], _G['DS']
CLEF_G, CLEF_F, CLEF_G8 = _G['CLEF_G'], _G['CLEF_F'], _G['CLEF_G8']
REST8, REST4a, REST4b = _G['REST8'], _G['REST4a'], _G['REST4b']

def sys_of(pd):
    st = staves(pd)
    clefs = [clef_at(pd, s) for s in st]
    syss = []; i = 0
    while i < len(st):
        c = clefs[i:i+4]
        if c[:2] == ['G','F'] and not (len(c)>3 and c[2] in ('G','G8') and c[3]=='F'):
            syss.append(('piano', st[i:i+2])); i += 2
        elif len(c) >= 4 and c[3] == 'F' and c[0] == 'G':
            syss.append(('choir', st[i:i+4])); i += 4
        elif c[:2] == ['G','F']:
            syss.append(('piano', st[i:i+2])); i += 2
        else:
            syss.append(('unknown', st[i:i+1])); i += 1
    return syss

def clef_at(pd, st, xlimit=110):
    cands = [g for g in pd['glyphs'] if g['gid'] in (CLEF_G, CLEF_F, CLEF_G8)
             and (st['top']-12) <= g['y'] <= (st['bottom']+12) and g['x'] < xlimit]
    if not cands: return None
    g = min(cands, key=lambda g: g['x'])
    return {CLEF_G:'G', CLEF_F:'F', CLEF_G8:'G8'}[g['gid']]

def pitch_from_y(yc, st, clef):
    half = st['space']/2.0
    step = int(round((st['bottom'] - yc)/half))
    diat = {
        'G':  (2, 4),
        'G8': (2, 3),
        'F':  (4, 2),
    }[clef]
    name0, oct0 = diat
    idx = name0 + step
    name = idx % 7
    octv = oct0 + (idx)//7
    return name, octv, step

NAMES = ['C','D','E','F','G','A','B']

def head_center(g):
    b = GBOX[g['gid']]
    sc = g['size']/1000.0
    return g['y'] - (b[1]+b[3])/2.0*sc

GBOX = {}
def load_gbox():
    from fontTools.ttLib import TTFont
    from fontTools.pens.boundsPen import BoundsPen
    f=TTFont(omrconf.FONT_TTF); order=f.getGlyphOrder(); gs=f.getGlyphSet()
    for gid in (FILLED,HALF,WHOLE,DOT,FLAT,SHARP,NAT,DS,REST8,REST4a,REST4b,CLEF_G,CLEF_F,CLEF_G8,169):
        bp=BoundsPen(gs); gs[order[gid]].draw(bp); GBOX[gid]=bp.bounds

def measure_bounds(pd, sys_staves):
    top = min(s['top'] for s in sys_staves)-3
    bot = max(s['bottom'] for s in sys_staves)+3
    vs = [v for v in pd['ver'] if v[3] > 0.3 and v[1] <= top+8 and v[2] >= bot-8]
    xs = sorted(set(round(v[0],1) for v in vs))
    out=[]
    for x in xs:
        if out and x-out[-1] < 3: continue
        out.append(x)
    return out

def group_attacks(heads, tol=2.0):
    groups = []
    for h in heads:
        if groups and abs(h['x'] - groups[-1][-1]['x']) <= tol:
            groups[-1].append(h)
        else:
            groups.append([h])
    return groups

