from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path


PHONEMIZER = "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer"
FRAGMENT = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*", re.UNICODE)
LATIN_FRAGMENT = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")
WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*", re.UNICODE)


def valid_word_form(text: object) -> bool:
    return isinstance(text, str) and bool(WORD_RE.fullmatch(text.replace('’', "'")))

VOWEL_EXTENSIONS = {
    ("al", "l"): (1,), ("world", "s"): (1,), ("ha", "ve"): (1,),
    ("b", "e", "lie", "ved"): (1, 3), ("ru", "le"): (1,), ("th", "at"): (1,),
    ("t", "o"): (1,), ("sur", "pa", "ss"): (2,), ("b", "e", "li", "eve"): (1, 3),
}


def word_key(text: str) -> str:
    import unicodedata

    normalized = unicodedata.normalize('NFKD', (text or '').replace('’', "'").casefold())
    stripped = ''.join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"[^a-z'-]", '', stripped)


def render_words(syllables: Sequence[tuple[str, str, int, int]], *, english: bool = True,
                 diagnostics: list[str] | None = None) -> list[str]:
    fragment = FRAGMENT if english else LATIN_FRAGMENT
    fragments = []
    for text, role, _, _ in syllables:
        clean = (text or '').replace("’", "'").strip().strip(".,!?;:…'“”\"")
        if role in ("begin", "middle", "end"):
            clean = clean.strip("-‐‑­")
        fragments.append(clean)
    lyrics = fragments.copy()
    roles: list[str] = [role if role in ("single", "begin", "middle", "end") else "?"
                        for _, role, _, _ in syllables]
    n = len(syllables)

    def contiguous(index: int) -> bool:
        return index > 0 and syllables[index][2] == syllables[index - 1][3]

    def fragment_ok(index: int) -> bool:
        return bool(fragments[index]) and bool(fragment.fullmatch(fragments[index]))

    inferred: set[int] = set()
    index = 0
    while index < n:
        if roles[index] != "?":
            index += 1
            continue
        run_lo = index
        while run_lo > 0 and contiguous(run_lo) and fragment_ok(run_lo) and fragment_ok(run_lo - 1):
            run_lo -= 1
        run_hi = index
        while (run_hi + 1 < n and contiguous(run_hi + 1)
               and fragment_ok(run_hi + 1) and fragment_ok(run_hi)):
            run_hi += 1
        cursor = run_lo
        while cursor <= run_hi:
            if roles[cursor] != "?":
                cursor += 1
                continue
            block_lo = cursor
            while cursor <= run_hi and roles[cursor] == "?":
                cursor += 1
            block_hi = cursor - 1
            left = roles[block_lo - 1] if block_lo > run_lo else None
            right = roles[block_hi + 1] if block_hi < run_hi else None
            if left in ("begin", "middle"):
                if right in ("middle", "end"):
                    for k in range(block_lo, block_hi + 1):
                        roles[k] = "middle"
                        inferred.add(k)
                else:
                    for k in range(block_lo, block_hi):
                        roles[k] = "middle"
                        inferred.add(k)
                    roles[block_hi] = "end"
                    inferred.add(block_hi)
            elif right in ("middle", "end"):
                roles[block_lo] = "begin"
                inferred.add(block_lo)
                for k in range(block_lo + 1, block_hi + 1):
                    roles[k] = "middle"
                    inferred.add(k)
            elif left is None and right is None and block_hi > block_lo:
                roles[block_lo] = "begin"
                inferred.add(block_lo)
                for k in range(block_lo + 1, block_hi):
                    roles[k] = "middle"
                    inferred.add(k)
                roles[block_hi] = "end"
                inferred.add(block_hi)
        index = run_hi + 1

    start = None
    for index, (_, role, begin, _) in enumerate(syllables):
        normalized_role = roles[index]
        if normalized_role == "?":
            normalized_role = "single"
            if diagnostics is not None:
                diagnostics.append(f'第 {index + 1} 个音节缺少有效 syllabic（{role!r}），按单音节处理')
        elif index in inferred and diagnostics is not None:
            diagnostics.append(f'第 {index + 1} 个音节缺少有效 syllabic（{role!r}），推断为 {normalized_role}')
        if normalized_role == "begin":
            if start is not None and diagnostics is not None:
                diagnostics.append(f'第 {start + 1} 个音节的 begin 未闭合即开始新词')
            if not fragments[index]:
                if diagnostics is not None:
                    diagnostics.append(f'第 {index + 1} 个音节缺少歌词文本，跳过组词')
                start = None
                continue
            start = index
            continue
        if normalized_role not in ("middle", "end"):
            if start is not None and diagnostics is not None:
                diagnostics.append(f'第 {index + 1} 个音节 {fragments[index]!r} 不是连续的 syllabic 链')
            start = None
            continue
        if start is None:
            if diagnostics is not None:
                diagnostics.append(f'第 {index + 1} 个音节 {fragments[index]!r} 缺少 begin')
            continue
        if begin != syllables[index - 1][3]:
            if diagnostics is not None:
                diagnostics.append(f'第 {index + 1} 个音节 {fragments[index]!r} 与上一音节之间有空隙')
            start = None
            continue
        if not fragment.fullmatch(fragments[index]):
            if diagnostics is not None:
                diagnostics.append(f'第 {index + 1} 个音节 {fragments[index]!r} 非拉丁字母片段')
            start = None
            continue
        if normalized_role == "end":
            pieces = tuple(word.lower() for word in fragments[start:index + 1])
            if all(fragment.fullmatch(piece) for piece in pieces):
                lyrics[start] = "".join(pieces)
                extends = VOWEL_EXTENSIONS.get(pieces, ()) if english else ()
                lyrics[start + 1:index + 1] = [
                    "+~" if step in extends else "+"
                    for step in range(1, len(pieces))
                ]
            elif diagnostics is not None:
                diagnostics.append(f'第 {start + 1}~{index + 1} 个音节无法拼成单词')
            start = None
    if start is not None and diagnostics is not None:
        diagnostics.append(f'第 {start + 1} 个音节的 begin 直到末尾仍未闭合')
    return lyrics


def hint_files(bank: Path, settings: dict) -> list[Path]:
    return [bank / name for name in (*settings['lexicons'], *settings['phonemes'], settings['symbols'])]


def load_hints(bank: Path, settings: dict) -> dict[str, tuple[str, ...]]:
    import yaml

    loader = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)

    def yaml_data(path: Path):
        return yaml.load(path.read_text(encoding='utf-8-sig'), Loader=loader)

    declared = yaml_data(bank / settings['symbols'])
    allowed = {entry['symbol'] for entry in declared['symbols']}
    for inventory in settings['phonemes']:
        allowed.intersection_update((bank / inventory).read_text(encoding='utf-8-sig').split())
    aliases = settings.get('aliases', {})
    hints: dict[str, tuple[str, ...]] = {}
    for lexicon in settings['lexicons']:
        path = bank / lexicon
        if path.suffix.lower() in ('.yaml', '.yml'):
            data = declared if lexicon == settings['symbols'] else yaml_data(path)
            entries = {e['grapheme']: e['phonemes'] for e in data['entries']}
        else:
            lines = (line.partition('\t') for line in path.read_text(encoding='utf-8-sig').splitlines())
            entries = {word: phones.split() for word, tab, phones in lines if tab}
        for word, sequence in entries.items():
            phones = tuple(aliases.get(phone, phone) for phone in sequence)
            if phones and all(phone in allowed for phone in phones):
                hints.setdefault(word.lower(), phones)
    return hints


def _language_pack(language: str) -> tuple[str, str]:
    from .language import normalize_language

    raw = (language or 'en').strip()
    code = normalize_language(raw) or 'en'
    return raw, code


def native_phone_inventory(bank: Path, language: str = 'en') -> set[str]:
    import yaml

    from .language import LANGUAGE_NAMES

    loader = getattr(yaml, 'CBaseLoader', yaml.BaseLoader)
    raw, code = _language_pack(language)
    label = LANGUAGE_NAMES.get(code, code)
    scope = f'{label}（{code}）'

    def read_yaml(path: Path):
        if not path.is_file():
            raise ValueError(f'{bank.name} 缺少音素配置 {path.relative_to(bank)}（{scope}）')
        data = yaml.load(path.read_text(encoding='utf-8-sig'), Loader=loader)
        if not isinstance(data, dict):
            raise ValueError(f'{bank.name} 音素配置 {path.relative_to(bank)} 格式无效（{scope}）')
        return data

    def inventory(folder: Path) -> set[str]:
        config = read_yaml(folder / 'dsconfig.yaml')
        phonemes = config.get('phonemes')
        if not phonemes:
            return set()
        path = folder / phonemes
        if not path.is_file():
            raise ValueError(f'{bank.name} 缺少音素清单 {path.relative_to(bank)}（{scope}）')
        content = path.read_text(encoding='utf-8-sig')
        try:
            loaded = json.loads(content) if path.suffix.lower() == '.json' else content.split()
        except json.JSONDecodeError as exc:
            raise ValueError(f'{bank.name} 音素清单无法解析：{path.relative_to(bank)}（{scope}）') from exc
        if isinstance(loaded, dict):
            return set(loaded)
        return set(loaded)

    candidates = []
    for tag in (raw, raw.replace('_', '-'), code, f'{code}-{raw.split("-", 1)[1]}' if '-' in raw else ''):
        if tag and tag not in candidates:
            candidates.append(tag)
    dictionary = None
    missing_path: Path | None = None
    for tag in candidates:
        path = bank / 'dsdur' / f'dsdict-{tag}.yaml'
        if path.is_file():
            dictionary = read_yaml(path)
            break
        missing_path = path
    if dictionary is None:
        rel = missing_path.relative_to(bank) if missing_path is not None else Path('dsdur') / f'dsdict-{candidates[0]}.yaml'
        raise ValueError(f'{bank.name} 缺少 {scope} 词典 {rel}（未找到 dsdict-{candidates[0]}.yaml）')
    symbols = dictionary.get('symbols') or []
    if isinstance(symbols, dict):
        allowed = set(symbols)
    else:
        allowed = {row.get('symbol') if isinstance(row, dict) else row for row in symbols}
    allowed.discard(None)
    if not allowed:
        return set()
    return allowed.intersection(inventory(bank), inventory(bank / 'dsdur'))


def load_pronunciations(bank: Path, words: dict[str, list[str]], language: str = 'en',
                        *, label: str | None = None) -> dict[str, tuple[str, ...]]:
    from .language import LANGUAGE_NAMES

    _, code = _language_pack(language)
    vocab = label or LANGUAGE_NAMES.get(code, code)
    allowed = native_phone_inventory(bank, language)
    pronunciations = {}
    for word, phones in words.items():
        key = word_key(word) if isinstance(word, str) else ''
        if not valid_word_form(word) or not key:
            raise ValueError(f'{bank.name}（{code}，{vocab}）不支持词形 {word!r}：无法解析为有效词条')
        if not isinstance(phones, list) or not phones:
            raise ValueError(f'{bank.name}（{code}，{vocab}）不支持{vocab}发音 {word!r}：音素列表为空')
        illegal = [phone for phone in phones if not isinstance(phone, str) or phone not in allowed]
        if illegal:
            raise ValueError(f'{bank.name}（{code}，{vocab}）不支持{vocab}发音 {word!r}，'
                             f'非法音素 {illegal}')
        pronunciations[key] = tuple(phones)
    return pronunciations


def parse_pronunciation_map(entry, language: str | None = None, *,
                            bank: Path | str | None = None
                            ) -> dict[str, dict[str, tuple[str, ...]]]:
    from .language import SUPPORTED_LANGUAGES, normalize_language

    def fail(message: str) -> ValueError:
        if bank is not None:
            bank_name = str(bank).replace('\\', '/').rstrip('/').rsplit('/', 1)[-1]
            prefix = f'{bank_name} '
        else:
            prefix = ''
        return ValueError(f'{prefix}发音配置结构无效：{message}')

    if not isinstance(entry, dict) or not entry:
        raise fail('应为非空词条字典')
    flat = normalize_language(language) or 'en'
    if flat not in SUPPORTED_LANGUAGES:
        raise fail(f'语言 {language!r} 无法识别')
    grouped: dict[str, dict[str, tuple[str, ...]]] = {}
    for key, value in entry.items():
        if isinstance(value, dict):
            code = normalize_language(str(key))
            if not code or code not in SUPPORTED_LANGUAGES:
                raise fail(f'分组语言 {key!r} 无法识别')
            target = grouped.setdefault(code, {})
            for word, phones in value.items():
                word_key_ = word_key(str(word)) if isinstance(word, str) else ''
                if not word_key_:
                    raise fail(f'{code} 词条 {word!r} 无法解析为有效词形')
                if not isinstance(phones, list) or not phones:
                    raise fail(f'{code} 词条 {word!r} 音素列表为空')
                target[word_key_] = tuple(phones)
        elif isinstance(value, (list, tuple)):
            target = grouped.setdefault(flat, {})
            if not valid_word_form(key) or not word_key(str(key)):
                raise fail(f'平铺词条 {key!r} 无法解析为有效词形')
            phones = list(value)
            if not phones:
                raise fail(f'词条 {key!r} 音素列表为空')
            target[word_key(str(key))] = tuple(phones)
        else:
            raise fail(f'词条 {key!r} 应为音素列表或语言分组字典')
    return grouped


def load_pronunciation_groups(bank: Path, entry, *, language: str | None = None,
                              label: str | None = None) -> dict[str, dict[str, tuple[str, ...]]]:
    from .language import LANGUAGE_NAMES

    groups = parse_pronunciation_map(entry, language, bank=bank)
    result: dict[str, dict[str, tuple[str, ...]]] = {}
    for code, words in groups.items():
        allowed = native_phone_inventory(bank, code)
        vocab = label or LANGUAGE_NAMES.get(code, code)
        validated: dict[str, tuple[str, ...]] = {}
        for word_key_, phones in words.items():
            illegal = [phone for phone in phones if not isinstance(phone, str) or phone not in allowed]
            if illegal:
                raise ValueError(f'{bank.name}（{code}，{vocab}）不支持{vocab}发音 {word_key_!r}，'
                                 f'非法音素 {illegal}')
            validated[word_key_] = tuple(phones)
        result[code] = validated
    return result


def render_hints(lyrics: Sequence[str], hints: dict[str, tuple[str, ...]], *,
                 strict: bool = True, language: str = 'en') -> list[str]:
    rendered = []
    missing = set()
    for text in lyrics:
        if text.startswith('+'):
            rendered.append(text)
            continue
        phones = hints.get(word_key(text))
        if phones is None:
            from .language import is_nonlexical

            if strict and not is_nonlexical(text):
                missing.add(text)
            rendered.append(text)
        else:
            rendered.append(f"{text}[{' '.join(phones)}]")
    if missing:
        from .language import LANGUAGE_NAMES, normalize_language

        label = LANGUAGE_NAMES.get(normalize_language(language), '英文')
        raise ValueError(f'{label}唱词缺少声库支持的音素提示：' + ', '.join(sorted(missing)))
    return rendered
