from __future__ import annotations

import importlib.util
import os
import re
import unicodedata
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from .english import word_key
from .language import SUPPORTED_LANGUAGES, normalize_language

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EXAMPLES = ROOT / 'config' / 'pronunciation-examples.yaml'


def examples_path() -> Path:
    return Path(os.environ.get('MUSESHEET_PRONUNCIATION_EXAMPLES') or DEFAULT_EXAMPLES)


def _validate_examples(data, path: str) -> Dict[str, Dict[str, Tuple[str, ...]]]:
    languages = data.get('languages') if isinstance(data, dict) else None
    if not isinstance(languages, dict):
        raise ValueError(f'发音样例表格式无效：{path}')
    result: Dict[str, Dict[str, Tuple[str, ...]]] = {}
    for language, entries in languages.items():
        code = normalize_language(language)
        if not code:
            raise ValueError(f'发音样例表语言不合法：{language!r}')
        if not isinstance(entries, dict):
            raise ValueError(f'发音样例表 {code} 应为词条字典')
        words: Dict[str, Tuple[str, ...]] = {}
        for word, phones in entries.items():
            if not isinstance(phones, list) or not all(isinstance(p, str) and p for p in phones):
                raise ValueError(f'发音样例 {code}.{word} 应为音素列表')
            key = word_key(str(word))
            if not key:
                raise ValueError(f'发音样例外形为空：{code}.{word}')
            words[key] = tuple(phones)
        result[code] = words
    return result


def load_examples(path: Optional[Path | str] = None) -> Dict[str, Dict[str, Tuple[str, ...]]]:
    target = Path(path) if path else examples_path()
    if not target.exists():
        return {}
    from .config import read_yaml_cached
    return _validate_examples(read_yaml_cached(target), str(target))


def lookup_example(word: str, language: str,
                   path: Optional[Path | str] = None) -> Optional[Tuple[str, ...]]:
    code = normalize_language(language)
    key = word_key(word)
    if not code or not key:
        return None
    return load_examples(path).get(code, {}).get(key)


_EPITRAN_CODES = {'en': 'eng', 'es': 'spa', 'fr': 'fra', 'de': 'deu', 'it': 'ita',
                  'pt': 'por', 'ru': 'rus', 'ja': 'jpn', 'ko': 'kor', 'zh': 'cmn',
                  'la': 'lat', 'yue': 'yue'}
_GRUUT_CODES = {'en': 'en-US', 'fr': 'fr-FR', 'de': 'de-DE', 'es': 'es-ES',
                'it': 'it-IT', 'pt': 'pt-PT', 'ru': 'ru-RU'}
_ESPEAK_CODES = {'en': 'en-us', 'es': 'es', 'fr': 'fr-fr', 'de': 'de', 'it': 'it',
                 'pt': 'pt', 'ru': 'ru', 'ja': 'ja', 'ko': 'ko', 'zh': 'cmn',
                 'la': 'la', 'yue': 'yue'}

_BACKEND_LANG_MAPS: Dict[str, Dict[str, str]] = {
    'epitran': _EPITRAN_CODES,
    'gruut': _GRUUT_CODES,
    'phonemizer': _ESPEAK_CODES,
}

_BACKENDS = ('epitran', 'gruut', 'phonemizer')

_ESPEAK_MARKUP = re.compile(r'^\([a-z-]+\)$')


def _epitran_backend(code: str) -> Callable[[str, str], Sequence[str]]:
    import epitran

    epi = epitran.Epitran(_EPITRAN_CODES.get(code, code))

    def run(word: str, lang: str) -> Sequence[str]:
        text = epi.transliterate(word)
        return [ch for ch in text if ch.strip()]
    return run


def _gruut_backend(code: str) -> Callable[[str, str], Sequence[str]]:
    lang_code = _GRUUT_CODES[code]
    if importlib.util.find_spec(f'gruut_lang_{code}') is None:
        raise RuntimeError(f'gruut 语言包 gruut_lang_{code} 未安装')
    from gruut import sentences

    def run(word: str, lang: str) -> Sequence[str]:
        out: List[str] = []
        for sentence in sentences(word, lang=lang_code):
            for token in sentence:
                if isinstance(token, str):
                    out.extend(p for p in token.split() if p)
                else:
                    out.extend(getattr(token, 'phonemes', None) or [])
        if not out:
            raise RuntimeError(f'gruut 语言 {code} 未返回音素（语言包缺失或词形无法解析）')
        return out
    return run


def _ensure_espeak_in_path() -> None:
    if os.name != 'nt':
        return
    candidates = [Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'eSpeak NG',
                  Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'eSpeak NG']
    path_items = os.environ.get('PATH', '').split(os.pathsep)
    for folder in candidates:
        if (folder / 'espeak-ng.exe').is_file() and str(folder) not in path_items:
            os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + str(folder)
            path_items.append(str(folder))


def _phonemizer_backend(code: str) -> Callable[[str, str], Sequence[str]]:
    _ensure_espeak_in_path()
    from phonemizer import phonemize
    from phonemizer.backend import EspeakBackend
    from phonemizer.separator import Separator

    if not EspeakBackend.is_available():
        raise RuntimeError('espeak-ng 二进制不可用，phonemizer 后端无法初始化')
    language = _ESPEAK_CODES.get(code, code)
    separator = Separator(phone=' ', syllable='', word='||')

    def run(word: str, lang: str) -> Sequence[str]:
        text = phonemize(word, language=language, backend='espeak',
                         strip=True, preserve_punctuation=False,
                         separator=separator)
        tokens: List[str] = []
        for token in (text or '').replace('||', ' ').split():
            if token and not _ESPEAK_MARKUP.match(token):
                tokens.append(token)
        if not tokens:
            raise RuntimeError(f'phonemizer/espeak-ng 语言 {code} 未返回音素')
        return tokens
    return run


def _backend_status(name: str) -> Tuple[bool, str]:
    if importlib.util.find_spec(name) is None:
        return False, '未安装'
    if name == 'phonemizer':
        try:
            _ensure_espeak_in_path()
            from phonemizer.backend import EspeakBackend

            if not EspeakBackend.is_available():
                return False, 'espeak-ng 二进制不可用'
        except Exception as exc:
            return False, f'phonemizer 初始化失败：{exc}'
    return True, ''


def available_backends() -> List[str]:
    return [name for name in _BACKENDS if _backend_status(name)[0]]


def backend_capabilities() -> Dict[str, List[str]]:
    capabilities: Dict[str, List[str]] = {}
    for name in _BACKENDS:
        ok, _ = _backend_status(name)
        if ok:
            capabilities[name] = sorted(_BACKEND_LANG_MAPS[name])
    return capabilities


def backend_report() -> Dict[str, object]:
    installed = available_backends()
    missing = [name for name in _BACKENDS if name not in installed]
    reasons: Dict[str, str] = {}
    for name in _BACKENDS:
        ok, reason = _backend_status(name)
        if not ok:
            reasons[name] = reason
    hint = ('未安装可选 G2P 后端（epitran/gruut/phonemizer），'
            '可 pip install epitran gruut phonemizer 后启用自动音素化') if missing else ''
    return {'installed': installed, 'missing': missing, 'available': bool(installed),
            'reasons': reasons, 'capabilities': backend_capabilities(), 'hint': hint}


def backend_diagnostics() -> List[str]:
    report = backend_report()
    return [str(report['hint'])] if report['missing'] else []


def _iter_backends(code: str, preferred: Optional[str] = None
                   ) -> Iterator[Tuple[str, Callable[[str, str], Sequence[str]]]]:
    order = [preferred] if preferred else available_backends()
    factories: Dict[str, Callable[[str], Callable[[str, str], Sequence[str]]]] = {
        'epitran': _epitran_backend,
        'gruut': _gruut_backend,
        'phonemizer': _phonemizer_backend,
    }
    for name in order:
        if not name:
            continue
        ok, reason = _backend_status(name)
        if not ok:
            continue
        if code not in _BACKEND_LANG_MAPS[name]:
            continue
        try:
            yield name, factories[name](code)
        except Exception:
            continue


def _candidate_backends(code: str, preferred: Optional[str] = None
                        ) -> List[Tuple[str, Callable[[str, str], Sequence[str]]]]:
    return list(_iter_backends(code, preferred))


def _detect_backend(code: str, preferred: Optional[str] = None
                    ) -> Tuple[Optional[str], Optional[Callable]]:
    candidates = _candidate_backends(code, preferred)
    return candidates[0] if candidates else (None, None)


def _align_to_inventory(phones: Tuple[str, ...], code: str,
                        inventory: set) -> Tuple[str, ...]:
    if not inventory:
        return phones
    aligned: List[str] = []
    for token in phones:
        if token in inventory:
            aligned.append(token)
            continue
        base = token.lstrip('ˈˌ').replace('ː', '').replace('ˑ', '').replace('̯', '')
        normalized = ''.join(ch for ch in unicodedata.normalize('NFD', base)
                             if unicodedata.category(ch) != 'Mn')
        candidates = [f'{code}/{token}', f'{code}/{base}', f'{code}/{normalized}',
                      base, normalized]
        for candidate in candidates:
            if candidate and candidate in inventory:
                aligned.append(candidate)
                break
        else:
            aligned.append(token)
    return tuple(aligned)


def _normalize_phones(raw, aliases: Optional[Dict[str, str]]) -> Tuple[str, ...]:
    if isinstance(raw, str):
        tokens = [p for p in raw.split() if p]
        if len(tokens) == 1 and len(tokens[0]) > 1 and len(tokens[0]) <= 4:
            tokens = list(tokens[0])
        elif not tokens:
            tokens = list(raw)
    else:
        tokens = [str(p) for p in (raw or []) if str(p)]
    if aliases:
        tokens = [aliases.get(p, p) for p in tokens]
    return tuple(tokens)


def phonemize(word: str, language: str, *, inventory: Optional[set] = None,
              aliases: Optional[Dict[str, str]] = None,
              path: Optional[Path | str] = None,
              backend: Optional[Callable[[str, str], Sequence[str]]] = None,
              backend_name: Optional[str] = None) -> dict:
    code = normalize_language(language)
    key = word_key(word)
    report = backend_report()
    result = dict(word=word, key=key, language=code, phones=None, source='',
                  missing=[], error=None, unknown_backend=False,
                  suggestions=report['missing'])
    if not code or code not in SUPPORTED_LANGUAGES:
        result['error'] = f'未知语言：{language!r}'
        return result
    if not key:
        result['error'] = f'{word!r} 没有可查词形'
        return result
    example = lookup_example(key, code, path)
    if example:
        phones = tuple(aliases.get(p, p) for p in example) if aliases else example
        result.update(phones=phones, source='examples')
    else:
        candidates: List[Tuple[str, Callable]] = []
        if backend is not None:
            candidates.append((backend_name or 'custom', backend))
        else:
            detected = _detect_backend(code, backend_name)
            if detected[0] and detected[1]:
                candidates = _candidate_backends(code, backend_name)
        if not candidates:
            result['unknown_backend'] = True
            example_path = Path(path) if path else examples_path()
            missing_note = '' if example_path.exists() else '（样例词典文件缺失）'
            result['error'] = (f'{report["hint"]}；语言 {code} 词 {word!r} 样例词典也没有 '
                               f'{key} 的发音{missing_note}')
            return result
        failures: List[str] = []
        for name, caller in candidates:
            try:
                raw = caller(key, code)
            except Exception as exc:
                failures.append(f'{name} 失败：{exc}')
                continue
            phones = _normalize_phones(raw, aliases)
            if not phones:
                failures.append(f'{name} 未返回 {code} 词 {word!r}（{key}）的音素')
                continue
            result.update(phones=phones, source=f'backend:{name}')
            break
        else:
            result['error'] = '；'.join(failures)
            return result
    if inventory is not None:
        result['phones'] = _align_to_inventory(result['phones'], code, inventory)
        missing = sorted({p for p in result['phones'] if p not in inventory})
        if missing:
            result['missing'] = missing
    return result


def phonemize_notes(words_by_language: Dict[str, Sequence[str]], *,
                    inventories: Optional[Dict[str, set]] = None,
                    aliases: Optional[Dict[str, str]] = None,
                    path: Optional[Path | str] = None,
                    backend: Optional[Callable[[str, str], Sequence[str]]] = None,
                    backend_name: Optional[str] = None,
                    diagnostics: Optional[List[str]] = None) -> Dict[str, Dict[str, List[str]]]:
    out: Dict[str, Dict[str, List[str]]] = {}
    for language, words in words_by_language.items():
        code = normalize_language(language)
        if not code:
            continue
        for word in words:
            item = phonemize(word, code, inventory=(inventories or {}).get(code),
                             aliases=aliases, path=path, backend=backend,
                             backend_name=backend_name)
            if item.get('phones') and not item.get('missing') and not item.get('error'):
                out.setdefault(code, {}).setdefault(item['key'], list(item['phones']))
            elif diagnostics is not None:
                if item.get('error'):
                    diagnostics.append(f'{code} 词 {word!r} 音素化失败：{item["error"]}')
                elif item.get('missing'):
                    diagnostics.append(f'{code} 词 {word!r} 含声库未映射音素：'
                                       f'{", ".join(item["missing"])}')
    return out
