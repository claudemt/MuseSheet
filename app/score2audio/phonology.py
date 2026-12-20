from __future__ import annotations

import re
import unicodedata

LANGUAGE_PROFILES = {
    'zh': dict(stress='tone', vowel_length=False, clusters=False, liaison=False, trill=False,
               notes='普通话：声调与儿化由中文音素器处理，轻读与儿化词单独标注'),
    'en': dict(stress='lexical', vowel_length=False, clusters=True, liaison=True, trill=False,
               notes='英语：词重音、辅音簇、弱读虚词与连读过渡'),
    'ja': dict(stress='pitch_accent', vowel_length=True, clusters=False, liaison=False, trill=False,
               notes='日语：假名/罗马音归一、长音与拨音保持时值'),
    'fr': dict(stress='final', vowel_length=False, clusters=False, liaison=True, trill=True,
               notes='法语：词末重音、联诵、鼻化元音与小舌 r'),
    'es': dict(stress='penultimate', vowel_length=False, clusters=False, liaison=False, trill=True,
               notes='西班牙语：重音规则、ñ、双 r 弹舌与清浊辅音'),
    'de': dict(stress='initial', vowel_length=True, clusters=True, liaison=False, trill=True,
               notes='德语：变音 ä/ö/ü/ß、词首重音、词尾清化与长短元音'),
    'it': dict(stress='penultimate', vowel_length=True, clusters=True, liaison=False, trill=True,
               notes='意大利语：七元音、双辅音时值与开闭 e/o'),
    'pt': dict(stress='penultimate', vowel_length=False, clusters=False, liaison=True, trill=True,
               notes='葡萄牙语：鼻化元音、词末重音与清浊辅音'),
    'ru': dict(stress='lexical', vowel_length=False, clusters=True, liaison=False, trill=True,
               notes='俄语：重音与软硬辅音，西里尔字符由俄语音素器处理'),
    'la': dict(stress='penultimate', vowel_length=True, clusters=False, liaison=True, trill=True,
               notes='拉丁语：长元音、倒数第二音节重音与合唱传统发音'),
    'yue': dict(stress='tone', vowel_length=True, clusters=False, liaison=False, trill=False,
                notes='粤语：九声六调、入声韵尾，需粤语/粤拼音素器与对应声库'),
}

_ACCENTS = {'á': 'a', 'à': 'a', 'â': 'a', 'ä': 'a', 'ã': 'a', 'ā': 'a',
            'é': 'e', 'è': 'e', 'ê': 'e', 'ë': 'e', 'ē': 'e',
            'í': 'i', 'ì': 'i', 'î': 'i', 'ï': 'i', 'ī': 'i',
            'ó': 'o', 'ò': 'o', 'ô': 'o', 'ö': 'o', 'õ': 'o', 'ō': 'o',
            'ú': 'u', 'ù': 'u', 'û': 'u', 'ü': 'u', 'ū': 'u',
            'ñ': 'n', 'ç': 'c', 'ß': 'ss'}
_ACCENT_VOWELS = 'áàâäãāéèêëēíìîïīóòôöõōúùûüū'
_VOWEL_GROUPS = re.compile(r'[aeiouyáàâäãāéèêëēíìîïīóòôöõōúùûüū]+', re.IGNORECASE)

_DIGRAPHS = {'th', 'sh', 'ch', 'ph', 'wh', 'gh', 'kn', 'gn', 'wr', 'qu', 'ck', 'ng'}
_IBERIAN_DIGRAPHS = {'ll', 'rr', 'ch', 'gu', 'qu'}

_LIAISON_MAP = {'s': 'z', 'x': 'z', 'z': 'z', 'd': 't', 't': 't',
                'n': 'n', 'p': 'p', 'm': 'm', 'g': 'k', 'r': 'r'}

_ASPIRATED_H = {'hache', 'héros', 'haut', 'héro', 'hôtel', 'huit', 'hareng',
                'hors', 'hue', 'houle', 'honnête'}

_NEUTRAL_PARTICLES = {'的', '地', '得', '了', '着', '过', '吗', '呢', '吧', '啊',
                      '呀', '嘛', '么', '哦', '啦', '喽', '呗', '呐',
                      '着呢', '来着', '罢了'}

_EN_STRESS_SUFFIX = ('tion', 'sion', 'ic', 'ity', 'ial', 'ian', 'ious', 'eous',
                     'graphy', 'metry')
_EN_LIGHT_SUFFIX = ('ness', 'ing', 'ly', 'ment', 'ful', 'less', 'er', 'est', 'ous')

_DE_WEAK_PREFIX = ('be', 'ge', 'ver', 'er', 'ent', 'zer', 'emp', 'ent')


def normalize(word: str) -> str:
    text = unicodedata.normalize('NFC', (word or '').replace('’', "'").casefold())
    out = []
    for ch in text:
        out.append(_ACCENTS.get(ch, ch))
    return ''.join(out)


def syllables(word: str, language: str = 'en') -> list[str]:
    low = normalize(word).strip("'-,. ")
    if not low:
        return []
    if language in ('zh', 'ja', 'yue', 'ko'):
        return [low]
    chunks: list[str] = []
    start = 0
    last_end = None
    for match in _VOWEL_GROUPS.finditer(low):
        if match.start() > start and last_end is not None and match.start() > last_end:
            chunks.append(low[start:match.start()])
            start = match.start()
        last_end = match.end()
    if start < len(low):
        chunks.append(low[start:])
    return [c for c in chunks if c] or [low]


def stress_index(word: str, language: str = 'en', syllable_count: int | None = None) -> int:
    code = (language or 'en').lower().split('-', 1)[0]
    raw = unicodedata.normalize('NFC', (word or '').casefold())
    parts = syllables(word, code)
    count = syllable_count if syllable_count is not None else len(parts)
    if count <= 1:
        return 0
    accent_positions = [i for i, ch in enumerate(raw) if ch in _ACCENT_VOWELS]
    if accent_positions and code in ('es', 'pt', 'it', 'de', 'fr'):
        for index, match in enumerate(_VOWEL_GROUPS.finditer(raw)):
            if any(match.start() <= pos < match.end() for pos in accent_positions):
                return min(index, count - 1)
    if code in ('fr', 'ru'):
        return count - 1
    if code in ('es', 'pt', 'it'):
        low = raw.rstrip('.,!?;:').strip()
        if low and low[-1] in 'aeiouns':
            return max(0, count - 2)
        return count - 1
    if code == 'la':
        return max(0, count - 2)
    if code == 'de':
        return 0
    if code == 'en':
        return 0
    if code in ('ja', 'zh', 'yue', 'ko'):
        return 0
    return 0


def word_phonology(word: str, language: str = 'en') -> dict:
    profile = LANGUAGE_PROFILES.get((language or 'en').lower().split('-', 1)[0], {})
    parts = syllables(word, language)
    index = stress_index(word, language, len(parts))
    return dict(language=language, syllables=parts, stress_index=index,
                stressed=parts[index] if parts else '', profile=profile)


def has_long_vowel(word: str, language: str = 'en') -> bool:
    code = (language or 'en').lower().split('-', 1)[0]
    low = unicodedata.normalize('NFC', (word or '').casefold())
    if code == 'ja':
        return 'ー' in low or bool(re.search(
            r'[おこそとのほもよろごぞどぼぽ]う|[うくすつぬふむゆる]う|'
            r'[えけせてねへめれ]い|[あかさたなはまやらわ]あ|[いきしちにひみり]い', low))
    if code in ('de', 'la', 'fi'):
        return bool(re.search(r'(aa|ee|oo|ie|ā|ē|ī|ō|ū)', low))
    return bool(re.search(r'[āēīōū]', low))


def liaison_candidate(left: str, right: str, language: str = 'fr') -> bool:
    if (language or '').lower().split('-', 1)[0] != 'fr':
        return False
    l = normalize(left).strip(".,!?;:'\"")
    r = normalize(right).strip(".,!?;:'\"")
    if not l or not r or r[0] not in 'aeiouyh':
        return False
    return l[-1] in 'stdnxzmp'


def _code(language: str) -> str:
    return (language or 'en').lower().split('-', 1)[0]


def _vowel_spans(low: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _VOWEL_GROUPS.finditer(low)]


def _char_syllable_index(low: str, pos: int, count: int) -> int:
    if count <= 1:
        return 0
    spans = _vowel_spans(low)
    if not spans:
        return 0
    for index, (start, end) in enumerate(spans):
        if start <= pos < end:
            return index
    if pos < spans[0][0]:
        return 0
    last = count - 1
    for index, (start, end) in enumerate(spans):
        if end <= pos:
            last = index
    return last


def _marked_stress_index(raw: str, parts: list[str]) -> int | None:
    count = len(parts)
    if count <= 1:
        return 0 if count == 1 else None
    positions = [i for i, ch in enumerate(raw) if ch in _ACCENT_VOWELS]
    if not positions:
        return None
    spans = _vowel_spans(raw)
    for index, (start, end) in enumerate(spans):
        if any(start <= pos < end for pos in positions):
            return min(index, count - 1)
    return None


def _latin_long_penultimate(raw: str, parts: list[str]) -> bool:
    count = len(parts)
    if count < 2:
        return False
    pen = parts[count - 2]
    if re.search(r'(aa|ee|ii|oo|uu|ā|ē|ī|ō|ū|ae|oe|au)', pen):
        return True
    consonants = [ch for ch in pen if ch.isalpha() and ch not in 'aeiouyāēīōū']
    return len(consonants) >= 2


def _stress_detail(word: str, language: str) -> dict:
    code = _code(language)
    parts = syllables(word, code)
    count = len(parts)
    raw = unicodedata.normalize('NFC', (word or '').casefold())
    base = raw.rstrip('.,!?;:').strip()

    detail: dict = {'rule': 'default', 'primary': 0, 'secondary': [],
                    'syllables': parts, 'count': count}
    if count <= 1:
        detail['rule'] = 'monosyllable'
        return detail

    marked = _marked_stress_index(raw, parts)
    if code in ('fr', 'ru'):
        detail.update(rule='final', primary=count - 1)
        return detail
    if code in ('es', 'pt', 'it'):
        if marked is not None:
            detail.update(rule='marked-accent', primary=marked)
        elif base and base[-1] in 'aeiouns':
            detail.update(rule='penultimate', primary=max(0, count - 2))
        else:
            detail.update(rule='oxytone', primary=count - 1)
        return detail
    if code == 'la':
        if marked is not None:
            detail.update(rule='marked-accent', primary=marked)
        elif _latin_long_penultimate(raw, parts):
            detail.update(rule='penultimate-long', primary=max(0, count - 2))
        else:
            detail.update(rule='antepenultimate', primary=max(0, count - 3))
        return detail
    if code == 'de':
        for prefix in _DE_WEAK_PREFIX:
            if base.startswith(prefix) and len(base) > len(prefix):
                detail.update(rule='weak-prefix', primary=1)
                return detail
        detail.update(rule='initial', primary=0)
        return detail
    if code == 'en':
        stem = base
        for suffix in _EN_STRESS_SUFFIX:
            if stem.endswith(suffix) and len(stem) > len(suffix):
                head = stem[:-len(suffix)]
                head_spans = _vowel_spans(head)
                primary = min(len(head_spans) - 1, count - 1) if head_spans else 0
                detail.update(rule=f'suffix:{suffix}', primary=max(0, primary))
                return detail
        for suffix in _EN_LIGHT_SUFFIX:
            if stem.endswith(suffix) and len(stem) > len(suffix):
                stem = stem[:-len(suffix)]
                break
        head_spans = _vowel_spans(stem)
        primary = min(len(head_spans) - 1, count - 1) if head_spans else 0
        detail.update(rule='en-lexical-heuristic', primary=max(0, primary))
        return detail
    if code in ('ja', 'zh', 'yue', 'ko'):
        detail.update(rule='pitch-or-tone', primary=0)
        return detail
    detail.update(rule='default', primary=0)
    return detail


def stress_marks(word: str, language: str = 'en') -> list[int]:
    detail = _stress_detail(word, language)
    marks = [detail['primary']]
    marks.extend(detail['secondary'])
    return [index for index in marks if 0 <= index < detail['count']]


def stress_profile(word: str, language: str = 'en') -> dict:
    detail = _stress_detail(word, language)
    return dict(language=_code(language), syllables=detail['syllables'],
                count=detail['count'], primary=detail['primary'],
                secondary=list(detail['secondary']), rule=detail['rule'])


def long_vowel_positions(word: str, language: str = 'en') -> list[int]:
    code = _code(language)
    raw = unicodedata.normalize('NFC', (word or '').casefold())
    parts = syllables(word, code)
    count = len(parts)
    if count == 0:
        return []

    ja_long = ('ー' in raw) or bool(re.search(
        r'[おこそとのほもよろごぞどぼぽ]う|[うくすつぬふむゆる]う|'
        r'[えけせてねへめれ]い|[あかさたなはまやらわ]あ|[いきしちにひみり]い|'
        r'[きしちにひみりぎじぢびぴょ][ゃゅょ]う|'
        r'[けせてねへめれげぜでべぺ][ゃゅょ]う', raw))
    positions: list[int] = []
    spans = _vowel_spans(raw)

    if code == 'ja':
        if ja_long:
            positions.append(0)
        return positions

    long_pattern = None
    if code in ('de', 'la', 'fi'):
        long_pattern = re.compile(r'(aa|ee|oo|ie|ā|ē|ī|ō|ū)')
    else:
        long_pattern = re.compile(r'[āēīōū]')

    for index, (start, end) in enumerate(spans):
        group = raw[start:end]
        if long_pattern.search(group):
            positions.append(min(index, count - 1))
    return list(dict.fromkeys(positions))


def _leading_consonants(low: str) -> str:
    match = re.match(r'^[bcdfghjklmnpqrstvwxyzñçßç]+', low)
    return match.group(0) if match else ''


def initial_consonant_cluster(word: str, language: str = 'en') -> str:
    code = _code(language)
    if code in ('zh', 'ja', 'yue', 'ko'):
        return ''
    low = normalize(word).strip("'-,. ")
    run = _leading_consonants(low)
    if not run:
        return ''
    digraphs = _DIGRAPHS | (_IBERIAN_DIGRAPHS if code in ('es', 'pt', 'fr') else set())
    if len(run) >= 2 and run[:2] in digraphs:
        return run[:2]
    return run


def has_consonant_cluster(word: str, language: str = 'en') -> bool:
    code = _code(language)
    if code in ('zh', 'ja', 'yue', 'ko'):
        return False
    low = normalize(word).strip("'-,. ")
    leading = initial_consonant_cluster(word, code)
    digraphs = _DIGRAPHS | (_IBERIAN_DIGRAPHS if code in ('es', 'pt', 'fr') else set())
    if len(leading) >= 2 and leading[:2] not in digraphs:
        return True
    for match in re.finditer(r'[bcdfghjklmnpqrstvwxyzñçß]{2,}', low):
        run = match.group(0)
        if run[:2] in digraphs:
            continue
        if len(set(run)) >= 2:
            return True
    return False


def double_consonants(word: str, language: str = 'en') -> list[tuple[int, str]]:
    code = _code(language)
    low = normalize(word).strip("'-,. ")
    parts = syllables(word, code)
    count = len(parts)
    out: list[tuple[int, str]] = []
    seen: set[tuple[int, str]] = set()
    skip_geminate = code in ('es', 'pt')
    index = 0
    while index < len(low) - 1:
        ch = low[index]
        if ch.isalpha() and ch == low[index + 1] and ch not in 'aeiouy':
            if skip_geminate and ch in 'lr':
                index += 2
                continue
            syl = _char_syllable_index(low, index, count)
            key = (syl, ch)
            if key not in seen:
                seen.add(key)
                out.append(key)
            index += 2
            continue
        index += 1
    return out


def mora_count(word: str, language: str = 'en') -> int:
    code = _code(language)
    if code == 'ja':
        raw = unicodedata.normalize('NFC', (word or '').casefold())
        small = set('ぁぃぅぇぉゃゅょ')
        kana = [ch for ch in raw if (ch.isalpha() or ch in 'んっー') and ch not in small]
        return max(1, len(kana))
    parts = syllables(word, code)
    return max(1, len(parts))


def liaison_target(left: str, right: str, language: str = 'fr') -> str | None:
    if not liaison_candidate(left, right, language):
        return None
    code = _code(language)
    l = normalize(left).strip(".,!?;:'\"")
    r = normalize(right).strip(".,!?;:'\"")
    if code == 'fr' and r.startswith('h'):
        if r in _ASPIRATED_H:
            return None
    return _LIAISON_MAP.get(l[-1])


def elision_candidate(left: str, right: str, language: str = 'fr') -> bool:
    if _code(language) != 'fr':
        return False
    l = normalize(left).strip(".,!?;:'\"")
    r = normalize(right).strip(".,!?;:'\"")
    if not l or not r:
        return False
    if r[0] not in 'aeiouyh':
        return False
    if r.startswith('h') and r in _ASPIRATED_H:
        return False
    return l == 'que' or l[-1] == 'e'


def erhua_forms(word: str) -> dict:
    text = (word or '').strip()
    base = text[:-1] if text.endswith('儿') else text
    result: dict = {'input': text, 'base': base, 'r_form': None,
                    'split_form': None, 'rule': '', 'notes': '启发式规则，非词典注音'}

    if not base:
        result['rule'] = 'empty'
        return result

    latin = re.fullmatch(r'[a-zü]+', base)
    if not latin:
        result['r_form'] = base + 'r'
        result['split_form'] = base + ' 儿'
        result['rule'] = 'chinese-erhua'
        return result

    if base[-1] == 'r':
        base = base[:-1]
        result['base'] = base
    if not base:
        result['rule'] = 'empty'
        return result

    tail = base[-1]
    if tail in 'aoeu':
        result['r_form'] = base + 'r'
        result['split_form'] = base + ' er'
        result['rule'] = 'open-vowel-tail: add r'
    elif tail == 'i':
        result['r_form'] = base[:-1] + 'r'
        result['split_form'] = base[:-1] + ' er'
        result['rule'] = 'i-tail: drop i, add r'
    elif tail == 'n':
        result['r_form'] = base[:-1] + 'r'
        result['split_form'] = base[:-1] + ' er'
        result['rule'] = 'n-tail: drop nasal coda, add r'
    elif tail == 'g' and len(base) >= 2 and base[-2] in 'aeoiu':
        result['r_form'] = base[:-2] + 'r'
        result['split_form'] = base[:-2] + ' er'
        result['rule'] = 'ng-tail: nasalized r'
    else:
        result['r_form'] = base + 'r'
        result['split_form'] = base + ' er'
        result['rule'] = 'default: add r'
    return result


def neutral_tone_candidates(token: str) -> list[str]:
    text = (token or '').strip()
    out: list[str] = []
    for ch in text:
        if ch in _NEUTRAL_PARTICLES and ch not in out:
            out.append(ch)
    return out


def is_neutral_tone_syllable(text: str, context: str | None = None) -> bool:
    syllable = (text or '').strip()
    if syllable in _NEUTRAL_PARTICLES:
        return True
    if context:
        tail = context.strip()[-1:]
        if tail in _NEUTRAL_PARTICLES:
            return True
    return False


def prosody_hints(word: str, language: str = 'en',
                  next_word: str | None = None) -> dict:
    code = _code(language)
    parts = syllables(word, code)
    hints: dict = {
        'language': code,
        'syllables': parts,
        'mora_count': mora_count(word, code),
        'stress_profile': stress_profile(word, code),
        'long_vowel_positions': long_vowel_positions(word, code),
        'initial_cluster': initial_consonant_cluster(word, code),
        'has_consonant_cluster': has_consonant_cluster(word, code),
        'double_consonants': double_consonants(word, code),
        'erhua': erhua_forms(word) if code == 'zh' else None,
        'neutral_tone': neutral_tone_candidates(word) if code == 'zh' else [],
    }
    if next_word is not None:
        hints['liaison'] = {
            'candidate': liaison_candidate(word, next_word, code),
            'target': liaison_target(word, next_word, code),
            'elision': elision_candidate(word, next_word, code),
        }
    return hints
