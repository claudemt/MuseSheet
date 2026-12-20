from __future__ import annotations

import argparse
import copy
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

DEFAULTS = """<defaults>
  <scaling><millimeters>7.0556</millimeters><tenths>40</tenths></scaling>
  <page-layout>
    <page-height>1683.78</page-height><page-width>1190.55</page-width>
    <page-margins type="both">
      <left-margin>85.04</left-margin><right-margin>85.04</right-margin>
      <top-margin>85.04</top-margin><bottom-margin>85.04</bottom-margin>
    </page-margins>
  </page-layout>
  <system-layout>
    <system-margins><left-margin>0</left-margin><right-margin>0</right-margin></system-margins>
    <system-distance>130</system-distance>
    <top-system-distance>100</top-system-distance>
  </system-layout>
  <staff-layout><staff-distance>60</staff-distance></staff-layout>
  <appearance>
    <line-width type="stem">0.95</line-width>
    <line-width type="beam">5</line-width>
    <line-width type="staff">0.95</line-width>
    <line-width type="light-barline">0.95</line-width>
    <line-width type="heavy-barline">5</line-width>
  </appearance>
  <music-font font-family="Emmentaler"/>
  <word-font font-family="SimSun" font-size="10"/>
  <lyric-font font-family="SimSun" font-size="10"/>
</defaults>"""

COMPACT_STAFF_MM = 6.2
COMPACT_STAFF_DISTANCE = 4.5

MUSICAL = re.compile(
    r'^(?:p{1,4}|f{1,4}|mp|mf|fp|sf|sfz|sffz|fz)$|'
    r'^(?:[a-zà-ÿā–ž]{2,14}[\.\,]?\s*){1,6}$|'
    r'allegro|andante|adagio|moderato|vivace|presto|largo|grave|animato|scherzando|'
    r'rit|accel|allarg|stringendo|a\s+tempo|tempo\s+primo|meno|piu|assai|non\s+troppo|'
    r'dolce|espress|cantabile|legato|staccato|marcato|sotto\s+voce|grazioso|dolente|'
    r'cresc|dim|decresc|al|senza|con|poco|molto|non|un|ohne|mit|sehr|wie|'
    r'скоро|быстро|медленно|широко|нежно|песн|сдержанно|трагич| колыс',
    re.I)
CJK_OR_CYR = re.compile(r'[\u4e00-\u9fff\u0400-\u04ff\u0370-\u03ff]')


def _garbled(t: str) -> bool:
    t = (t or '').strip()
    if not t:
        return True
    if '\ufffd' in t or re.search(r'[ÂÃÐ×ß][\x80-\xbf]|â€|Ã.', t):
        return True
    if CJK_OR_CYR.search(t):
        return False
    return not re.search(r'[A-Za-zÀ-ÿ]', t)


def unknown_words(root) -> list:
    out = []
    for w in root.iter('words'):
        t = (w.text or '').strip()
        if not t or _garbled(t) or META_PAT.search(t):
            continue
        if CJK_OR_CYR.search(t) or MUSICAL.match(t):
            continue
        out.append(t)
    return out


META_PAT = re.compile(
    r'copyright|all\s+rights|reserved|\bismn\b|http://|https://|www\.|\.com|'
    r'scanned|transcrib|prepared\s+by|engraved|typeset|photo\s*-?\s*score|'
    r'sibelius|finale|musescore|pen\s*note|publisher|edition|'
    r'版权|出版社|制谱|扫描|记谱|译谱|打谱|校订|校谱|编配|编曲|配伴奏|订谱|'
    r'谱吧|歌谱|曲谱|上传|分享|未经许可|转载请注明出处', re.I)

KEEP_CREATOR = {'composer', 'lyricist'}
LABEL_PAT = re.compile(r'^\s*(?:作曲|作詞|作词|詞|词|曲|编曲|编配|作曲：|词：)\s*[:：]?\s*')
CREDIT_ROLES = (
    (re.compile(r'^\s*(?:词|作词|詞|作詞|Words?|Lyrics?|Lyricist|Text)\s*[:：]\s*', re.I), 'lyricist'),
    (re.compile(r'^\s*(?:曲|作曲|Music|Composer)\s*[:：]\s*', re.I), 'composer'),
)


PRINTED = {
    'Spring Waters': dict(title='Spring Waters', composer='S. Rachmaninoff',
                         lyricist='F. Tyutchev',
                         why='p1 «Весенние воды»／С. Рахманинов／Слова Ф. Тютчева'),
    '中国正青春': dict(composer='印青', lyricist='王晓岭', why='p1 右上「王晓岭词 印青曲」'),
    '是否': dict(composer='罗大佑', lyricist='罗大佑', why='p1「词曲：罗大佑」'),
    '百年荣光': dict(composer='胡廷江', lyricist='王宁', why='p1「王宁词 胡廷江曲」'),
    'Psalm Of Descension': dict(composer='忆灰、西勾恩', lyricist='忆灰',
                               why='p1「作曲：忆灰 西勾恩 作词：忆灰」'),
}

TITLE_OK = re.compile("^[\\u4e00-\\u9fffA-Za-z\\u00c0-\\u024f\\u0400-\\u04ff\\u0370-\\u03ff]"
                      "[\\u4e00-\\u9fffA-Za-z\\u00c0-\\u024f\\u0400-\\u04ff\\u0370-\\u03ff0-9'’“” .,&:()\\-、·]{1,60}$")
NOT_AUTHOR = re.compile(r'^(?:演唱|演奏|指挥|伴奏|钢琴|合唱|制谱|记谱|录音|混音)', re.I)
ARR_PAT = re.compile(r'\s*(?:[\(\[]?\s*(?:arr|arr\.|adapt|adapted|transcr|transc|ed\.|ed)\b'
                     r'|编曲|编配|改编|译配|编合唱)[\)\]]?\s*.*$', re.I | re.S)


def _credit_lines(root):
    out = []
    for c in root.findall('credit'):
        t = ' '.join((cw.text or '').strip() for cw in c.iter('credit-words')
                     if (cw.text or '').strip()).strip()
        if t and not t.isdigit() and TITLE_OK.match(t) and not _garbled(t):
            out.append(t)
    return out


def credit_lines_of(root):
    return _credit_lines(root)


def harvest_ident(root, song):
    done = []
    lines = credit_lines_of(root)
    cur = root.findtext('work/work-title') or root.findtext('movement-title')
    if not cur:
        title = next((t for t in lines[:2] if not META_PAT.search(t)), None)
        if title is None:
            title = re.sub(r'[_\-]', ' ', song).strip() or song
        work = root.find('work')
        if work is None:
            work = ET.Element('work')
            root.insert(0, work)
        wt = work.find('work-title')
        if wt is None:
            wt = ET.SubElement(work, 'work-title')
        wt.text = title
        done.append('work-title=' + title)
    ident = root.find('identification')
    if ident is None:
        ident = ET.Element('identification')
        title_tags = {'work', 'movement-number', 'movement-title'}
        index = next((i for i, el in enumerate(root) if el.tag not in title_tags), len(root))
        root.insert(index, ident)
    for cr in list(ident.findall('creator')):
        t = (cr.text or '').strip()
        if _garbled(t) or META_PAT.search(t):
            ident.remove(cr)
            done.append(f'去掉损坏/冗余署名({cr.get("type")}): {t[:20]!r}')
            continue
        clean = LABEL_PAT.sub('', ARR_PAT.sub('', t.split('\n')[0]).strip()).strip()
        if not clean or NOT_AUTHOR.match(clean) or not TITLE_OK.match(clean):
            ident.remove(cr)
            done.append(f'去掉非作者/不可读署名({cr.get("type")}): {t[:20]!r}')
            continue
        if clean != t:
            cr.text = clean
            done.append(f'署名精简({cr.get("type")}): {t!r}→{clean!r}')
    have = {(c.get('type') or 'composer') for c in ident.findall('creator')}
    cand = next((t for t in lines[1:3] if not META_PAT.search(t)), None)
    if 'composer' not in have and cand:
        c = ET.SubElement(ident, 'creator')
        c.set('type', 'composer')
        c.text = LABEL_PAT.sub('', cand)
        done.append('creator(composer)=' + c.text)
    pr = PRINTED.get(song) or {}
    have = {(c.get('type') or 'composer') for c in ident.findall('creator')}
    for k in ('composer', 'lyricist'):
        if pr.get(k) and k not in have:
            el = ET.SubElement(ident, 'creator')
            el.set('type', k)
            el.text = pr[k]
            done.append(f'creator({k})={pr[k]}（{pr.get("why", "")}）')
    if pr.get('title'):
        cur = root.findtext('work/work-title')
        if cur in (None, '', re.sub(r'[_\-]', ' ', song).strip()):
            wt = root.find('work/work-title')
            if wt is None:
                wt = ET.SubElement(root.find('work'), 'work-title')
            wt.text = pr['title']
            done.append('work-title=' + pr['title'] + '（原件标题）')
    return done


def split_cn_credits(root):
    ident = root.find('identification')
    if ident is None:
        return []
    out = []
    for cr in list(ident.findall('creator')):
        t = (cr.text or '').strip()
        if '；' not in t and ';' not in t:
            continue
        parts = re.split(r'[；;]', t)
        got = {}
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if re.search(r'曲$|作曲', p):
                got.setdefault('composer', re.sub(r'\s*(曲|作曲)\s*$', '', p))
            elif re.search(r'词$|作词|歌词', p):
                got.setdefault('lyricist', re.sub(r'\s*(词|作词|歌词)\s*$', '', p))
        if not got:
            continue
        ident.remove(cr)
        for k, v in got.items():
            el = ET.SubElement(ident, 'creator')
            el.set('type', k)
            el.text = v
            out.append(f'{k}={v}')
    return out


def migrate_credit_creators(root):
    ident = root.find('identification')
    if ident is None:
        ident = ET.Element('identification')
        title_tags = {'work', 'movement-number', 'movement-title'}
        index = next((i for i, el in enumerate(root) if el.tag not in title_tags), len(root))
        root.insert(index, ident)
    have = {(c.get('type') or 'composer') for c in ident.findall('creator') if (c.text or '').strip()}
    out = []
    for credit in root.findall('credit'):
        for words in credit.iter('credit-words'):
            for line in (words.text or '').splitlines():
                for pattern, role in CREDIT_ROLES:
                    match = pattern.match(line)
                    if not match:
                        continue
                    name = line[match.end():].strip()
                    if (not name or role in have or _garbled(name) or META_PAT.search(name)
                            or not TITLE_OK.match(name)):
                        continue
                    el = ET.SubElement(ident, 'creator')
                    el.set('type', role)
                    el.text = name
                    have.add(role)
                    out.append(f'{role}={name}')
                    break
    return out


def clean_text(root, song=None) -> dict:
    parent = {c: p for p in root.iter() for c in p}
    gone = {'credit': 0, 'rights': 0, 'miscellaneous': 0, 'software': 0,
            'source': 0, 'creator': 0, 'words': 0, 'empty_direction': 0}
    kept = migrate_credit_creators(root) + split_cn_credits(root) + harvest_ident(
        root, song or (root.findtext('work/work-title') or 'Song'))
    for cr in root.findall('credit'):
        root.remove(cr)
        gone['credit'] += 1
    ident = root.find('identification')
    if ident is not None:
        for tag in ('rights', 'source'):
            for el in ident.findall(tag):
                ident.remove(el)
                gone[tag] += 1
        enc = ident.find('encoding')
        if enc is not None:
            for tag in ('software', 'encoding-description', 'encoder'):
                for el in enc.findall(tag):
                    enc.remove(el)
                    gone['software'] += 1
        misc = ident.find('miscellaneous')
        if misc is not None:
            ident.remove(misc)
            gone['miscellaneous'] += 1
        for cr in list(ident.findall('creator')):
            if (cr.get('type') or 'composer') not in KEEP_CREATOR:
                ident.remove(cr)
                gone['creator'] += 1
    for w in list(root.iter('words')):
        txt = w.text or ''
        if _garbled(txt) or META_PAT.search(txt):
            parent[w].remove(w)
            gone['words'] += 1
    for dt in [x for x in root.iter('direction-type') if not len(x)]:
        d = parent[dt]
        d.remove(dt)
        if not d.findall('direction-type') and d.find('sound') is None:
            parent[d].remove(d)
            gone['empty_direction'] += 1
    return {'deleted': {k: v for k, v in gone.items() if v}, 'kept': kept}


def apply_layout(root, keep_breaks=False):
    staff_count = sum(max((int(staves.text) for staves in part.iter('staves')), default=1)
                      for part in root.findall('part'))
    compact = staff_count == 6
    removed = Counter()
    for measure in root.iter('measure'):
        if measure.attrib.pop('width', None) is not None:
            removed['measure width'] += 1
        for pr in measure.findall('print'):
            if keep_breaks:
                continue
            for attr in ('new-system', 'new-page', 'blank-page', 'page-number'):
                if attr in pr.attrib:
                    del pr.attrib[attr]
                    removed[attr] += 1
            for el in list(pr):
                if el.tag in ('page-layout', 'system-layout', 'staff-layout', 'measure-layout'):
                    pr.remove(el)
                    removed[el.tag] += 1
            if not pr.attrib and not len(pr):
                measure.remove(pr)

    old = root.find('defaults')
    if old is not None:
        root.remove(old)
    new = ET.fromstring(DEFAULTS)
    if compact:
        new.find('scaling/millimeters').text = str(COMPACT_STAFF_MM)
        tenths_per_mm = 40 / COMPACT_STAFF_MM
        for tag, mm in [('page-height', 297), ('page-width', 210)]:
            new.find(f'page-layout/{tag}').text = f'{mm * tenths_per_mm:.5f}'
        for margin in new.findall('page-layout/page-margins/*'):
            margin.text = f'{15 * tenths_per_mm:.5f}'
        new.find('system-layout/system-distance').text = '95'
        new.find('system-layout/top-system-distance').text = '70'
        new.find('staff-layout/staff-distance').text = str(int(10 * COMPACT_STAFF_DISTANCE))

    idx = 0
    for i, ch in enumerate(root):
        if ch.tag in ('work', 'movement-number', 'movement-title', 'identification'):
            idx = i + 1
    root.insert(idx, new)
    return old is not None, dict(removed), compact


def normalize(xml_path, out_path, keep_breaks=False):
    tree = ET.parse(xml_path)
    root = tree.getroot()
    cleaned = clean_text(root, os.path.splitext(os.path.basename(xml_path))[0])
    had, removed, compact = apply_layout(root, keep_breaks)
    cleaned['layout'] = removed
    cleaned['compact'] = compact
    ET.indent(tree, space=" ")
    tree.write(out_path, encoding="UTF-8", xml_declaration=True)
    return had, cleaned


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("xml")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--keep-breaks", action="store_true",
                    help="保留谱内 <print new-system/new-page>，让 MuseScore 打开时按原分行排")
    ap.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    if not os.path.exists(a.xml):
        sys.exit("找不到 " + a.xml)
    if a.out:
        _, cleaned = normalize(a.xml, a.out, a.keep_breaks)
        print("已写统一版式:", a.out, "｜删除文本:", cleaned['deleted'] or "无",
              "｜补写:", cleaned['kept'] or "无", "｜移除旧排版:", cleaned['layout'] or "无")
        return 0
    if not a.apply:
        root = ET.parse(a.xml).getroot()
        cleaned = clean_text(copy.deepcopy(root),
                             os.path.splitext(os.path.basename(a.xml))[0])
        had, removed, compact = apply_layout(root, a.keep_breaks)
        profile = "六谱表紧凑" if compact else "常规"
        print(f"dry-run：当前{'有' if had else '无'} defaults；--apply 将使用 A4 {profile}版式（15 mm 页边距）")
        if removed:
            print("  将移除的旧排版:", removed)
        print("  将删除的非歌词文本:", cleaned['deleted'] or "（已经干净）")
        if cleaned['kept']:
            print("  将补写/拆分的歌名与作者:", cleaned['kept'])
        unk = unknown_words(root)
        if unk:
            import collections as _c
            print("  认不出的文字（只报告、不删，需看原件复核）:", dict(_c.Counter(unk)))
        return 0
    root0 = ET.parse(a.xml).getroot()
    unk = unknown_words(copy.deepcopy(root0))
    _, cleaned = normalize(a.xml, a.xml, a.keep_breaks)
    print("已就地应用统一版式:", a.xml,
          "｜删除文本:", cleaned['deleted'] or "无", "｜移除旧排版:", cleaned['layout'] or "无")
    if cleaned['kept']:
        print("   补写/拆分:", cleaned['kept'])
    if unk:
        import collections as _c
        print("   待复核的认不出文字:", dict(_c.Counter(unk)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
