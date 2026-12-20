import xml.sax.saxutils as sx
from .. import omrconf
from .make_xml import build_data, PARTS, dur_type, DIV, BAR

def esc(t): return sx.escape(t or '')

def note_xml(e, with_lyric=None, staff=None):
    if e['kind'] == 'rest':
        t, dot = dur_type(e['dur'])
        s = f'      <note><rest/><duration>{e["dur"]}</duration><voice>1</voice><type>{t}</type>'
        if dot: s += '<dot/>'
        if staff: s += f'<staff>{staff}</staff>'
        return s + '</note>\n'
    out = ''
    for i, p in enumerate(e['notes']):
        t, dot = dur_type(e['dur'])
        out += '      <note>'
        if i: out += '<chord/>'
        out += f'<pitch><step>{p["name"]}</step><octave>{p["oct"]}</octave></pitch>'
        out += f'<duration>{e["dur"]}</duration><voice>1</voice><type>{t}</type>'
        if dot: out += '<dot/>'
        if staff: out += f'<staff>{staff}</staff>'
        if i == 0 and with_lyric:
            out += ('<lyric number="1"><syllabic>%s</syllabic><text>%s</text></lyric>'
                    % (with_lyric[0], esc(with_lyric[1])))
        out += '</note>\n'
    return out

def build(outfile='out.musicxml', npages=10):
    data, lm, order = build_data(npages)
    order = list(range(1, max(order)+1))
    X = ['<?xml version="1.0" encoding="UTF-8"?>\n',
         '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
         '"http://www.musicxml.org/dtds/partwise.dtd">\n',
         '<score-partwise version="4.0">\n <work><work-title>%s</work-title></work>\n' % esc(omrconf.TITLE),
         ' <identification><encoding><software>vector-pdf reconstruction</software></encoding>'
         '<encoding><supports element="beam" type="yes"/></encoding></identification>\n',
         ' <part-list>\n']
    clefs = omrconf.CLEFS
    for p in PARTS:
        nm = f'<part-name>{ ("Piano" if p=="Piano" else p) }</part-name>'
        X.append(f'  <score-part id="{p}">{nm}</score-part>\n')
    X.append(' </part-list>\n')
    for p in PARTS:
        X.append(f' <part id="{p}">\n')
        for mno in order:
            evs = data[p].get(mno, [])
            X.append(f'  <measure number="{mno}">\n')
            if mno == 1:
                X.append('   <attributes><divisions>%d</divisions><key><fifths>%d</fifths></key>'
                         '<time><beats>%d</beats><beat-type>%d</beat-type></time>\n'
                         % (DIV, omrconf.KEY, omrconf.BEATS, omrconf.BEAT_TYPE))
                if p == 'Piano':
                    X.append('    <staves>2</staves>\n')
                    X.append('    <clef number="1"><sign>G</sign><line>2</line></clef>\n')
                    X.append('    <clef number="2"><sign>F</sign><line>4</line></clef>\n')
                else:
                    sg, ln, oc = clefs[p]
                    X.append(f'    <clef><sign>{sg}</sign><line>{ln}</line>')
                    if oc: X.append(f'<clef-octave-change>{oc}</clef-octave-change>')
                    X.append('</clef>\n')
                X.append('   </attributes>\n')
            if not evs:
                X.append('   <note><rest measure="yes"/><duration>%d</duration><voice>1</voice>'
                         '<type>whole</type>%s</note>\n'
                         % (BAR, '<staff>1</staff>' if p == 'Piano' else ''))
            else:
                lm_m = lm[p].get(mno, {}) if p in lm else {}
                if p == 'Piano':
                    for stv in (1, 2):
                        sub = [e for e in evs if e.get('staff') == stv]
                        if not sub:
                            X.append('   <note><rest measure="yes"/><duration>%d</duration>'
                                     '<voice>1</voice><type>whole</type><staff>%d</staff></note>\n' % (BAR, stv))
                        else:
                            for e in sub: X.append(note_xml(e, None, stv))
                        if stv == 1: X.append('   <backup><duration>%d</duration></backup>\n' % BAR)
                else:
                    for e in evs:
                        syl = lm_m.get(e['onset'])
                        X.append(note_xml(e, ('single', syl) if syl else None, None))
            X.append('  </measure>\n')
        X.append(' </part>\n')
    X.append('</score-partwise>\n')
    open(outfile, 'w', encoding='utf-8').write(''.join(X))
    return order

if __name__ == '__main__':
    o = build('out.musicxml', 1)
    print('measures', len(o))
