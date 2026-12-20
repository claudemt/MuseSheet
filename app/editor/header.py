import re
from xml.etree import ElementTree as ET


ROLE_LABELS = {
    'lyricist': ('词', 'Words'),
}
LYRIC_CREDIT = re.compile(r'^\s*(?:词|作词|詞|作詞|Words?|Lyrics?|Lyricist|Text)\s*[:：]', re.I)


def opening_directions(root):
    bar = root.find('part/measure')
    if bar is None:
        return []
    result = []
    for child in bar:
        if child.tag in ('note', 'forward', 'backup'):
            break
        if child.tag != 'direction':
            continue
        try:
            offset = float(child.findtext('offset') or 0)
        except (TypeError, ValueError):
            offset = 0
        if offset == 0:
            result.append(child)
    return result


def _lines(value):
    return [line.strip() for line in str(value or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
            if line.strip()]


def _title_and_subtitle(root):
    work = (root.findtext('work/work-title') or '').strip()
    movement = _lines(root.findtext('movement-title'))
    if work:
        title = work
        subtitle = movement[1:] if movement[:1] == [work] else movement
    else:
        title = movement[0] if movement else ''
        subtitle = movement[1:]
    return title, '\n'.join(subtitle)


def _creator_text(creator):
    return '\n'.join(_lines(creator.text or ''))


def _explicit_credits(root):
    explicit = []
    for credit in root.findall('credit'):
        kinds = {(kind.text or '').strip().lower() for kind in credit.findall('credit-type')}
        if kinds and 'subtitle' in kinds and not kinds - {'subtitle'}:
            continue
        for words in credit.findall('credit-words'):
            explicit.extend(_lines(words.text or ''))
    return explicit


def _credit_lines(root):
    explicit = [line for line in _explicit_credits(root) if LYRIC_CREDIT.match(line)]
    if explicit:
        return explicit
    result = []
    chinese = any('\u3400' <= char <= '\u9fff' for char in ''.join(
        (node.text or '') for node in root.findall('identification/creator')))
    for creator in root.findall('identification/creator'):
        role = (creator.get('type') or '').strip().lower()
        if role != 'lyricist':
            continue
        name = _creator_text(creator)
        if not name:
            continue
        label = ROLE_LABELS[role][0] if chinese else ROLE_LABELS[role][1]
        result.append(f'{label}：{name}' if chinese else f'{label}: {name}')
    return result


def header(root):
    creator = root.find("identification/creator[@type='composer']")
    words, bpm = '', ''
    for direction in opening_directions(root):
        for mark in direction.findall('direction-type/words'):
            if mark.get('halign') == 'right':
                words = (mark.text or '').strip()
        bpm = direction.findtext('direction-type/metronome/per-minute') or bpm
    title, subtitle = _title_and_subtitle(root)
    result = {'title': title, 'composer': _creator_text(creator) if creator is not None else '',
              'openingWords': words, 'openingBpm': bpm}
    if subtitle:
        result['subtitle'] = subtitle
    credits = _credit_lines(root)
    if credits:
        result['credits'] = credits
    return result


def _clean_lines(value, label, line_limit=100, max_lines=12):
    if isinstance(value, (list, tuple)):
        raw = '\n'.join(str(item) for item in value)
    else:
        raw = str(value or '')
    lines = []
    for line in raw.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        text = line.strip()
        if not text:
            continue
        if len(text) > line_limit:
            raise ValueError(f'{label}每行不能超过 {line_limit} 个字符')
        lines.append(text)
    if len(lines) > max_lines:
        raise ValueError(f'{label}最多 {max_lines} 行')
    return lines


def edit_header(document, command):
    from . import core

    root = document.root
    new_headers = {}

    def insert_before(element, anchor):
        offset = document.spans[anchor][0]
        data = ET.tostring(element, encoding=document.encoding, xml_declaration=False)
        new_headers.setdefault(offset, []).append(data)

    current = header(root)
    prior_title = current['title']
    prior_subtitle = current.get('subtitle', '')
    title = prior_title
    subtitle = prior_subtitle
    if 'title' in command:
        title = core._text(command['title'], '曲名', 100).strip()
        if not title:
            raise ValueError('请输入曲名')
    if 'subtitle' in command:
        subtitle = '\n'.join(_clean_lines(command['subtitle'], '副标题', 120, 6))
    if title != prior_title or subtitle != prior_subtitle:
        work = root.find('work')
        if work is None:
            work = ET.Element('work')
            ET.SubElement(work, 'work-title').text = title
            insert_before(work, next(node for node in root if node in document.spans))
        else:
            document.changed.setdefault(work, ET.tostring(work, encoding='unicode'))
            element = work.find('work-title')
            if element is None:
                element = ET.Element('work-title')
                work.insert(int(work.find('work-number') is not None), element)
            element.text = title
        movement = root.find('movement-title')
        if subtitle:
            if movement is None:
                movement = ET.Element('movement-title')
                anchor = next((node for node in root if node.tag in ('identification', 'defaults', 'credit', 'part-list')
                               and node in document.spans), next(node for node in root if node in document.spans))
                insert_before(movement, anchor)
                movement.text = subtitle
            else:
                document.changed.setdefault(movement, ET.tostring(movement, encoding='unicode'))
                movement.text = subtitle
        elif movement is not None:
            span = document.spans.get(movement)
            if span and span[1] is not None:
                document.splices.append((span[0], span[1], b''))
            root.remove(movement)

    if 'composer' in command:
        lines = _clean_lines(command['composer'], '作曲者', 100, 12)
        name = '\n'.join(lines)
        if name != current['composer']:
            ident = root.find('identification')
            if ident is not None:
                document.changed.setdefault(ident, ET.tostring(ident, encoding='unicode'))
            elif name:
                ident = ET.Element('identification')
            if ident is not None:
                for existing in ident.findall("creator[@type='composer']"):
                    ident.remove(existing)
                if name:
                    ident.insert(0, ET.Element('creator', type='composer'))
                    ident[0].text = name
                if ident not in document.spans:
                    anchor = next(node for node in root if node.tag in ('defaults', 'credit', 'part-list'))
                    insert_before(ident, anchor)

    if 'credits' in command:
        lines = _clean_lines(command['credits'], '署名', 120, 12)
        explicit = _explicit_credits(root)
        if lines != explicit:
            for credit in list(root.findall('credit')):
                kinds = {(kind.text or '').strip().lower() for kind in credit.findall('credit-type')}
                if kinds and 'subtitle' in kinds and not kinds - {'subtitle'}:
                    continue
                span = document.spans.get(credit)
                if span and span[1] is not None:
                    document.splices.append((span[0], span[1], b''))
                root.remove(credit)
            if lines:
                anchor = next((node for node in root if node.tag in ('part-list', 'part') and node in document.spans), None)
                for line in lines:
                    credit = ET.Element('credit', page='1')
                    ET.SubElement(credit, 'credit-type').text = 'credit'
                    ET.SubElement(credit, 'credit-words').text = line
                    if anchor is None:
                        insert_before(credit, next(node for node in root if node in document.spans))
                    else:
                        insert_before(credit, anchor)
    for offset, fragments in new_headers.items():
        document.splices.append((offset, offset, b'\n '.join(fragments) + b'\n '))

    if 'openingWords' not in command:
        return
    text = core._text(command['openingWords'], '谱首演奏提示', 80).strip()
    if not document.parts[0][1]:
        raise ValueError('找不到曲谱的第一小节')
    bar = document.parts[0][1][0]
    prior = current['openingWords']
    previous = core._text(command.get('replaceOpeningWords', prior), '原有演奏提示', 80).strip()
    if previous == text == prior:
        return
    document.edit(bar)
    for direction in opening_directions(root):
        for group in direction.findall('direction-type'):
            for mark in group.findall('words'):
                if mark.get('halign') == 'right' or previous and (mark.text or '').strip() == previous:
                    group.remove(mark)
            if not len(group):
                direction.remove(group)
        if core._direction_empty(direction):
            bar.element.remove(direction)
    if text:
        if not bar.notes or bar.notes[0].onset != 0:
            raise ValueError('谱首演奏提示需要第一小节的起始拍位')
        _, mark = core._direction(bar.notes[0], 'words', placement='above', attributes={'halign': 'right'})
        mark.text = text
