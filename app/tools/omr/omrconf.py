PDF = None
U2G = []
GID2UNI = {}
FONT_TTF = None
WORK = '.'

GIDS = dict(FILLED=157, HALF=199, WHOLE=84, DOT=13,
            FLAT=98, SHARP=2, NAT=75, DS=169,
            CLEF_G=38, CLEF_F=63, CLEF_G8=86,
            REST8=177, REST4a=156, REST4b=68,
            FLAGS=[40, 71, 48, 79, 18, 26], BEAMS=[135, 187, 12])
DIV = 4
BAR = 16
RESTDUR = {177: 2, 156: 4, 68: 4}
LYRIC_FONT = 'TimesNewRomanPSMT'
LYRIC_SIZE = 11.46
TITLE = ''
KEY = -3
BEATS = 4
BEAT_TYPE = 4
CLEFS = {'Soprano': ('G', 2, 0), 'Alto': ('G', 2, 0),
         'Tenor': ('G', 2, -1), 'Bass': ('F', 4, 0)}
PARTS = ['Soprano', 'Alto', 'Tenor', 'Bass', 'Piano']
NPAGES = None


def apply(calib: dict):
    g = globals()
    for k, v in (calib or {}).items():
        if k == 'GIDS':
            g['GIDS'].update(v)
        elif k in g:
            g[k] = v
