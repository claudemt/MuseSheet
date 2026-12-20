from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path
from statistics import median_low
from typing import Dict, List, Optional

from . import english, render, rhythmic_voice, spoken, ustx
from .score import Part, Score, load


ROLE_KEYS = [
    ('soprano', ('soprano', '女高', 's.', 'sop', 'descant', 'desc.')),
    ('alto', ('alto', '女低', '女中', 'a.')),
    ('tenor', ('tenor', '男高', 't.', 'ten')),
    ('baritone', ('baritone', '男中', 'bar.', 'barit')),
    ('bass', ('bass', '男低', '低音', 'b.', 'bas')),
]

ROLE_CN = {'soprano': '女高', 'alto': '女中', 'tenor': '男高',
           'baritone': '男中', 'bass': '男低'}

DEFAULT_PLAN: Dict[str, List[tuple]] = {
    'soprano': [
        ('ning2_guang1', -6.0, 0.985, 0.0, -4.0, 0.0),
        ('ning2_guang1', +6.0, 1.020, 23.0, +5.0, -2.5),
        ('ning2_guang1', +1.0, 0.995, 46.0, 0.0, -6.0),
    ],
    'alto': [
        ('ning2_guang1', -5.0, 0.975, 0.0, -8.0, 0.0),
        ('ning2_guang1', +7.0, 1.010, 26.0, 0.0, -3.0),
    ],
    'tenor': [
        ('xiao1', -7.0, 1.000, 0.0, -2.0, 0.0),
        ('bai2_zhu2', +6.0, 1.025, 25.0, +4.0, -2.5),
        ('xiao1', +1.0, 0.980, 48.0, -6.0, -6.0),
    ],
    'baritone': [
        ('bai2_zhu2', -6.0, 0.985, 0.0, -4.0, 0.0),
        ('zhong1_li2', +7.0, 1.010, 24.0, +3.0, -2.5),
        ('bai2_zhu2', 0.0, 0.970, 45.0, -8.0, -6.0),
    ],
    'bass': [
        ('zhong1_li2', -7.0, 0.960, 0.0, -6.0, 0.0),
        ('zhong1_li2', +6.0, 1.000, 26.0, 0.0, -2.5),
        ('bai2_zhu2', +1.0, 0.945, 50.0, -10.0, -6.0),
    ],
}

PAN_SPREAD = (-0.26, 0.0, +0.26)


def guess_role(name: str, pid: str) -> str:
    low = (name or '').lower()
    for role, keys in ROLE_KEYS:
        for k in keys:
            if k.endswith('.'):
                if re.search(rf'(?<![a-z]){re.escape(k)}', low):
                    return role
            elif k in low:
                return role
    return ''


PIANO_KEYS = ('piano', '钢琴', 'pno', 'pf', 'pianoforte', 'klavier')


def _has_lyric(part) -> bool:
    return any((n.lyric or '').strip() for n in part.notes)


def split_parts(sc: Score):
    from .instruments import is_voice, orchestral, split_staff_patches, voice_role

    split_staff_patches(sc)
    candidates = {pid: part for pid, part in sc.parts.items()
                  if not orchestral(part) and not rhythmic_voice.percussion(part)}
    roles: Dict[str, str] = {}
    for pid, p in candidates.items():
        r = guess_role(p.name, pid)
        if r:
            roles[pid] = r

    piano_pids = [pid for pid, p in candidates.items()
                  if p.program == 0 or (not is_voice(p.program) and any(k in (p.name or '').lower() for k in PIANO_KEYS))]
    if not piano_pids:
        cand = [pid for pid, p in candidates.items()
                if pid not in roles and not is_voice(p.program) and not _has_lyric(p)
                and len(p.voiced()) > 300]
        if cand:
            piano_pids = [max(cand, key=lambda x: len(sc.parts[x].voiced()))]
    for pid, p in candidates.items():
        if pid in piano_pids or pid in roles or is_voice(p.program) or _has_lyric(p):
            continue
        if len(p.voiced()) > 300:
            piano_pids.append(pid)

    piano = None
    if len(piano_pids) == 1:
        piano = piano_pids[0]
    elif len(piano_pids) > 1:
        notes = []
        staff_offset = 0
        for pid in piano_pids:
            part = sc.parts[pid]
            notes.extend(replace(n, staff=n.staff + staff_offset) for n in part.notes)
            staff_offset += part.staves
        piano = 'P_PIANO'
        explicit = any(sc.parts[pid].program_explicit for pid in piano_pids)
        sc.parts[piano] = Part(pid=piano, name='Piano', notes=notes, staves=staff_offset,
                             program=0 if explicit else None, program_explicit=explicit)
        for pid in piano_pids:
            sc.parts.pop(pid, None)

    voices = [pid for pid in sc.parts if pid != piano and pid in candidates]
    if len(voices) == 1 and not roles:
        ns = sorted(n.midi for n in sc.parts[voices[0]].voiced())
        med = ns[len(ns) // 2] if ns else 60
        roles[voices[0]] = 'soprano' if med >= 62 else 'tenor'
    if voices and not roles:
        order = sorted(voices, key=lambda p: median_low(
            [n.midi for n in sc.parts[p].voiced()] or [60]))
        names = ['bass', 'baritone', 'tenor', 'alto', 'soprano']
        for i, pid in enumerate(order):
            roles[pid] = names[min(i, len(names) - 1)]
    for pid in voices:
        roles[pid] = voice_role(sc.parts[pid].program, roles.get(pid, 'tenor'))
    return voices, roles, piano


def render_parts(score: Score, cfg: dict, saved_mixer: Optional[dict] = None):
    from . import audio_selection

    voices, roles, piano = split_parts(score)
    choices = cfg.get('_editor_audio')
    if choices is not None:
        return audio_selection.apply(score, choices, voices, roles, piano)
    if saved_mixer is not None and audio_selection.is_custom(saved_mixer):
        catalog = audio_selection.lanes(score, voices, piano)
        rows = audio_selection.resolve(saved_mixer, catalog)
        return audio_selection.apply(score, rows, voices, roles, piano)
    return voices, roles, piano


def _mixer_settings(score_path: str, cfg: dict):
    return _performance_settings(score_path, cfg).get('editor_mixer')


def _custom_audio(score_path: str, cfg: dict) -> bool:
    from . import audio_selection

    return cfg.get('_editor_audio') is not None or audio_selection.is_custom(_mixer_settings(score_path, cfg))


def speech_binding(score_path, score, cfg, settings):
    if not settings:
        return None
    if _custom_audio(score_path, cfg):
        selected = {pid for pid, part in score.parts.items()
                    if any(note.unpitched and not note.rhythmic_lyric and note.delivery != 'clap'
                           for note in part.notes)}
        if not selected:
            return None
        original = load_performance(score_path, cfg)
        split_parts(original)
        binding = spoken.bind(score_path, original, settings)
        if selected != binding.lanes.keys():
            raise ValueError('请一起选择需要外部说白的全部声部，或导出其他声部。')
        return binding
    return spoken.bind(score_path, score, settings)


def _language_role_plan(pool, language: str, role: str):
    if not isinstance(pool, dict) or not language:
        return None
    nested = pool.get(language)
    if isinstance(nested, dict):
        candidate = nested.get(role)
        if isinstance(candidate, (list, tuple)) and candidate:
            return candidate
    by_language = pool.get('by_language')
    if isinstance(by_language, dict):
        nested = by_language.get(language)
        if isinstance(nested, dict):
            candidate = nested.get(role)
            if isinstance(candidate, (list, tuple)) and candidate:
                return candidate
    return None


def _vocal_plan(part: Part, role: str, cfg: dict, settings: dict, *, warnings=None):
    from .instruments import VOICE_PATCHES, voice_role
    from . import language as lyric_language, voicebanks

    special = settings.get('voices') or {}
    known_role = guess_role(part.name, part.pid)
    explicit_change = part.program in VOICE_PATCHES and voice_role(part.program, known_role) != known_role
    reviewed = None if explicit_change else special.get(part.pid) or special.get(part.source_pid)
    if reviewed:
        if warnings is not None:
            warnings.extend(voicebanks.range_warnings(
                reviewed, part, language=getattr(part, 'lyric_language', '') or ''))
        return reviewed
    code = lyric_language.normalize_language(getattr(part, 'lyric_language', ''))
    if code and code != 'zh':
        for pool in (settings.get('voices_by_language'), special,
                     cfg.get('voices_by_language'), cfg.get('voices')):
            candidate = _language_role_plan(pool, code, role)
            if candidate:
                if warnings is not None:
                    warnings.extend(voicebanks.range_warnings(candidate, part, language=code))
                return candidate
        plan, bank_name, warns = voicebanks.resolve_default(code, role)
        if warnings is not None:
            warnings.extend(warns)
        if plan:
            if warnings is not None:
                warnings.extend(voicebanks.range_warnings(plan, part, language=code))
            return plan
    role_plan = (cfg.get('voices') or {}).get(role)
    if role_plan and not isinstance(role_plan, dict):
        if warnings is not None and code and code != 'zh':
            warnings.append(f'{part.pid} {part.name} 的 {code} 语言无匹配声库，回退配置声部默认计划')
        if warnings is not None:
            warnings.extend(voicebanks.range_warnings(role_plan, part, language=code))
        return role_plan
    if warnings is not None and code and code != 'zh':
        warnings.append(f'{part.pid} {part.name} 的 {code} 语言无匹配声库，回退内置声部兜底计划')
    return DEFAULT_PLAN[role]


def _rhythmic_events(score, pid, role, *, external_speech):
    gender = 'Male' if role in ('tenor', 'baritone', 'bass') else 'Female'
    return rhythmic_voice.attacks(score, pid, include_spoken=not external_speech, gender=gender)


def _cfg(cfg_path: Optional[str]) -> dict:
    from .config import read_config

    return read_config(cfg_path)


def _performance_settings(score_path: str, cfg: dict) -> dict:
    return (cfg.get('performances') or {}).get(Path(score_path).stem, {})


def _vocal_options(cfg: dict, settings: dict) -> dict:
    vocal = {}
    if isinstance(cfg.get('vocal'), dict):
        vocal.update(cfg['vocal'])
    if isinstance(settings.get('vocal'), dict):
        vocal.update(settings['vocal'])

    def number(key: str, default: float, *, minimum: Optional[float] = None) -> float:
        value = vocal.get(key, default)
        value = float(default if value is None else value)
        if minimum is not None:
            value = max(minimum, value)
        return value

    def optional_depth() -> Optional[int]:
        value = vocal.get('vibrato_max_depth')
        if value is None:
            return None
        return max(0, int(round(float(value))))

    limit = vocal.get('breath_limit')
    breath_limit = None
    if isinstance(limit, (list, tuple)) and len(limit) == 2:
        lo, hi = sorted(float(x) for x in limit)
        breath_limit = (lo, hi)
    periods = vocal.get('vibrato_periods')
    if not isinstance(periods, (list, tuple)) or not periods:
        periods = [150.0, 172.0, 192.0]
    offsets = vocal.get('dyn_offsets')
    if not isinstance(offsets, (list, tuple)) or not offsets:
        offsets = [-2.5, 1.0, 3.0]
    scale = settings.get('vibrato_scale', vocal.get('vibrato_scale',
                       cfg.get('vibrato_scale', 1.0)))
    breathiness = settings.get('breathiness', vocal.get('breathiness',
                             cfg.get('breathiness', 0.0)))
    bre_follow = settings.get('bre_follow', vocal.get('bre_follow', cfg.get('bre_follow', 0.0)))
    tension = settings.get('tension', vocal.get('tension', cfg.get('tension', 0.0)))
    hum = settings.get('breath', vocal.get('breath', cfg.get('breath', False)))
    return {
        'vibrato_scale': float(scale if scale is not None else 1.0),
        'vibrato_periods': [float(x) for x in periods],
        'dyn_offsets': [float(x) for x in offsets],
        'vibrato_min_beats': number('vibrato_min_beats', 3.0, minimum=0.0),
        'vibrato_length': int(round(number('vibrato_length', 72, minimum=0))),
        'vibrato_in': int(round(number('vibrato_in', 35, minimum=0))),
        'vibrato_out': int(round(number('vibrato_out', 25, minimum=0))),
        'vibrato_depth_base': number('vibrato_depth_base', 11.0, minimum=0.0),
        'vibrato_depth_slope': number('vibrato_depth_slope', 0.22),
        'vibrato_max_depth': optional_depth(),
        'breathiness': float(breathiness if breathiness is not None else 0.0),
        'bre_follow': float(bre_follow if bre_follow is not None else 0.0),
        'tension': float(tension if tension is not None else 0.0),
        'breath_limit': breath_limit,
        'release_gap_scale': number('release_gap_scale', 1.0, minimum=0.0),
        'accent_scale': number('accent_scale', 1.0, minimum=0.0),
        'attack_boost': number('attack_boost', 0.0),
        'stress_scale': number('stress_scale', 0.0),
        'release_scale': number('release_scale', 1.0, minimum=0.0),
        'legato_lift': number('legato_lift', 1.0, minimum=0.0),
        'phrase_shape': bool(vocal.get('phrase_shape', True)),
        'hum': bool(hum),
        'role_profiles': (vocal.get('role_profiles')
                          if isinstance(vocal.get('role_profiles'), dict)
                          else (cfg.get('role_profiles') if isinstance(cfg.get('role_profiles'), dict) else {})),
    }


def _english_hints(cfg: dict, singer: str, phonemizer: str) -> Optional[dict[str, tuple[str, ...]]]:
    settings = (cfg.get('english_hints') or {}).get(singer)
    if settings and phonemizer == ustx.PHONEMIZER_EN:
        return english.load_hints(Path(render.SINGERS) / singer, settings)
    return None


def _phonemizer_language(phonemizer: str) -> str:

    for code in ('zh', 'ja', 'en', 'es', 'fr', 'de', 'la', 'it', 'ko', 'pt', 'ru', 'yue'):
        if ustx.LANGUAGE_PHONEMIZERS.get(code) == phonemizer:
            return code
    if phonemizer == 'OpenUtau.Core.DiffSinger.DiffSingerGermanPhonemizer':
        return 'de'
    return ''


def _resolve_phonemizer(language: Optional[str], singer: str, cfg: dict, settings: dict,
                         default_phon: str, *, warnings: Optional[List[str]] = None,
                         pid: str = '') -> str:
    from . import language as lyric_language

    code = lyric_language.normalize_language(language)
    scope = pid or singer or 'part'

    def warn(message: str) -> None:
        if warnings is not None:
            warnings.append(message)

    def acceptable(name: str, source: str) -> bool:
        if not name:
            return False
        if name in ustx.BUILTIN_PHONEMIZERS:
            return True
        if name not in ustx.EXTERNAL_PHONEMIZERS.values():
            warn(f'{scope} 语言 {code or "?"} 声库 {singer} 的音素器 {name!r} 不是已知类名，'
                 f'已从{source}回退')
            return False
        if not ustx.phonemizer_available(name):
            warn(f'{scope} 语言 {code or "?"} 声库 {singer} 的第三方插件音素器 {name} 未就位，'
                 f'已从{source}回退')
            return False
        return True

    mapped = ustx.LANGUAGE_PHONEMIZERS.get(code) if code else ''
    if mapped and acceptable(mapped, '语言映射'):
        return mapped
    if code and not mapped:
        warn(f'{scope} 语言 {code}（声库 {singer}）没有内置音素器映射，将回退到配置或默认音素器')

    configured = (settings or {}).get('phonemizers') or {}
    name = configured.get(singer)
    if name and acceptable(name, '逐曲配置'):
        return name

    global_cfg = (cfg or {}).get('phonemizers') or {}
    name = global_cfg.get(singer)
    if name and acceptable(name, '全局配置'):
        return name

    if default_phon and acceptable(default_phon, '默认音素器'):
        return default_phon
    return ustx.PHONEMIZER_ZH


def _words_for_language(entry, language: str):
    if not isinstance(entry, dict) or not entry:
        return None
    from .language import normalize_language

    values = list(entry.values())
    if all(isinstance(value, (list, tuple)) for value in values):
        return entry
    wanted = normalize_language(language)
    for key, value in entry.items():
        if isinstance(value, dict) and normalize_language(str(key)) == wanted:
            return value
    return None


def _word_pronunciations(singer: str, phonemizer: str, words: Optional[dict],
                         language: Optional[str] = None) -> Optional[dict[str, tuple[str, ...]]]:
    if not words:
        return None
    code = _phonemizer_language(phonemizer) or (language or '')
    from .language import LANGUAGE_NAMES, normalize_language

    code = normalize_language(code) or code
    if not code or phonemizer not in ustx.WORD_PHONEMIZERS:
        raise ValueError(f'{singer} 的已校词发音需要词级音素器（当前 {phonemizer or "未知"}）')
    label = LANGUAGE_NAMES.get(code, code)
    bank = Path(render.SINGERS) / singer
    if any(isinstance(value, dict) for value in words.values()):
        groups = english.load_pronunciation_groups(bank, words, language=code, label=label)
        return groups.get(normalize_language(code) or code) or {}
    return english.load_pronunciations(bank, words, code, label=label)


def _english_pronunciations(singer: str, phonemizer: str,
                            words: Optional[dict]) -> Optional[dict[str, tuple[str, ...]]]:
    if not words:
        return None
    if phonemizer != ustx.PHONEMIZER_EN:
        raise ValueError(f'{singer} 的已校词发音需要英语音素器。')
    return _word_pronunciations(singer, phonemizer, words, 'en')


def _g2p_pronunciations(singer: str, phonemizer: str, part: Part,
                        base_words: Optional[dict[str, tuple[str, ...]]], *,
                        enabled: bool = True, warnings: Optional[List[str]] = None,
                        aliases: Optional[dict] = None,
                        path: Optional[str] = None,
                        backend=None, backend_name: Optional[str] = None) -> Optional[dict[str, tuple[str, ...]]]:
    from . import g2p
    from . import language as lyric_language

    result = dict(base_words or {})
    if not enabled or getattr(part, 'wordless', False):
        return result or None
    code = _phonemizer_language(phonemizer)
    if not code or phonemizer not in ustx.WORD_PHONEMIZERS:
        return result or None
    try:
        allowed = english.native_phone_inventory(Path(render.SINGERS) / singer, code)
    except Exception as exc:
        if warnings is not None:
            warnings.append(f'{part.pid} 自动 G2P 无法读取 {singer} 的 {code} 音素集：{exc}')
        return result or None
    seen = set()
    examples = g2p.load_examples(path).get(code, {})
    has_backend = backend is not None or backend_name is not None or bool(g2p.available_backends())
    skipped: list[str] = []
    unmapped: list[tuple[str, list[str]]] = []
    for entries in lyric_language.reconstruct_words(part.notes).values():
        for word, _ in entries:
            if not word or lyric_language.is_nonlexical(word):
                continue
            key = english.word_key(word)
            if not key or key in seen or key in result:
                continue
            seen.add(key)
            if not has_backend and key not in examples:
                skipped.append(word)
                continue
            item = g2p.phonemize(word, code, inventory=allowed, aliases=aliases,
                                 path=path, backend=backend, backend_name=backend_name)
            key = item.get('key') or key
            if item.get('phones') and not item.get('missing') and not item.get('error'):
                result[key] = item['phones']
            elif item.get('missing'):
                unmapped.append((word, item['missing']))
            elif item.get('error') and warnings is not None:
                warnings.append(f'{part.pid} G2P {singer}（{code}）词 {word!r}：{item["error"]}')
    if unmapped and warnings is not None:
        preview = '；'.join(f'{word!r}: {", ".join(missing)}'
                           for word, missing in unmapped[:4])
        more = f' 等 {len(unmapped)} 词' if len(unmapped) > 4 else ''
        warnings.append(f'{part.pid} G2P {singer}（{code}）{len(unmapped)} 个未登录词含声库'
                        f'未映射音素（{preview}{more}），已跳过自动发音')
    if skipped and warnings is not None:
        preview = ', '.join(repr(word) for word in skipped[:6])
        more = f' 等 {len(skipped)} 个词' if len(skipped) > 6 else ''
        hint = '；'.join(g2p.backend_diagnostics()) if hasattr(g2p, 'backend_diagnostics') else ''
        warnings.append(f'{part.pid} 无可用 G2P 后端，{singer}（{code}）未登录词 {preview}{more}'
                        f' 无样例发音，保留音素器内置规则' + (f'（{hint}）' if hint else ''))
    return result or None


def _mandarin_pronunciations(singer: str, phonemizer: str,
                             syllables: Optional[dict]) -> Optional[dict[str, tuple[str, ...]]]:
    if not syllables:
        return None
    if phonemizer != ustx.PHONEMIZER_ZH:
        raise ValueError(f'{singer} 的已校汉字发音需要普通话音素器。')
    allowed = english.native_phone_inventory(Path(render.SINGERS) / singer, 'zh')
    result = {}
    for text, phones in syllables.items():
        valid_text = isinstance(text, str) and re.fullmatch(r'[\u3400-\u9fff]{1,4}|[A-Za-z]{1,12}', text)
        if (not valid_text
                or not isinstance(phones, list) or not phones
                or any(not isinstance(phone, str) or phone not in allowed for phone in phones)):
            raise ValueError(f'{singer} 不支持已登记的普通话音节发音 {text} {phones}')
        result[text] = tuple(phones)
    return result


def load_performance(score_path: str, cfg: dict, log=None) -> Score:
    sc = load(score_path, log=log)
    settings = _performance_settings(score_path, cfg)
    rhythmic_voice.assign(sc, settings.get('rhythmic_voice') or {})
    if settings.get('divisi'):
        from .divisi import apply_divisi

        sc = apply_divisi(sc, settings['divisi'])
    if settings.get('vocal_unison'):
        from .divisi import apply_vocal_unison

        sc = apply_vocal_unison(sc, settings['vocal_unison'])
    if settings.get('spoken_mode') == 'sung-only':
        sc.parts = {pid: replace(part, notes=[note for note in part.notes
                                             if not note.unpitched or note.delivery == 'clap'])
                    for pid, part in sc.parts.items()}
    from .polyphony import apply_polyphony

    configured = {*(settings.get('divisi') or {}),
                  *(settings.get('vocal_unison') or {}),
                  *(settings.get('vocal_languages') or {})}
    sc = apply_polyphony(sc, skip_pids=configured, log=log)
    if settings.get('vocal_languages'):
        from .divisi import apply_vocal_languages

        sc = apply_vocal_languages(sc, settings['vocal_languages'])
    from .divisi import apply_detected_languages, apply_note_language_lanes

    sc = apply_detected_languages(sc, log=log)
    sc = apply_note_language_lanes(sc, log=log, pronunciations=settings)
    instrument = settings.get('piano_measures') or {}
    if not instrument:
        return sc
    if 'P_INSTRUMENTAL' in sc.parts:
        raise ValueError('P_INSTRUMENTAL 已用于谱面声部')
    notes = []
    for pid, measures in instrument.items():
        part = sc.parts[pid]
        selected = set(measures)
        passage = [n for n in part.notes if n.measure in selected]
        if not any(n.midi is not None for n in passage) or any(n.lyric for n in passage):
            raise ValueError(f'{pid} 的钢琴片段必须有旋律且无唱词')
        notes.extend(passage)
        sc.parts[pid] = replace(part, notes=[n for n in part.notes if n.measure not in selected])
    sc.parts['P_INSTRUMENTAL'] = Part('P_INSTRUMENTAL', 'Piano', notes, pedal=False)
    return sc


def _syllable_pronunciations(singer, phonemizer, mapping):
    if not mapping:
        return None
    from .language import LANGUAGE_NAMES, normalize_language

    dictionaries = {
        ustx.PHONEMIZER_EN: 'en',
        ustx.LANGUAGE_PHONEMIZERS['de']: 'de-marzipan',
        ustx.LANGUAGE_PHONEMIZERS['es']: 'es',
        ustx.LANGUAGE_PHONEMIZERS['fr']: 'fr',
        ustx.LANGUAGE_PHONEMIZERS['it']: 'it',
        ustx.LANGUAGE_PHONEMIZERS['pt']: 'pt',
        ustx.LANGUAGE_PHONEMIZERS['ru']: 'ru',
        ustx.LANGUAGE_PHONEMIZERS['la']: 'la',
    }
    if phonemizer not in dictionaries:
        raise ValueError('当前逐音节发音提示需要词级音素器（英/德/西/法/意/葡/俄/拉）')
    lang = dictionaries[phonemizer]
    allowed = english.native_phone_inventory(Path(render.SINGERS) / singer, lang)
    label = LANGUAGE_NAMES.get(normalize_language(lang.split('-', 1)[0]), lang)
    for syllable, phones in mapping.items():
        if not phones or any(phone not in allowed for phone in phones):
            raise ValueError(f'{singer}（{lang}）不支持{label}音节 {syllable} 的指定音素')
    return {syllable.casefold(): tuple(phones) for syllable, phones in mapping.items()}


def _stem_current(project: str, wav: str) -> bool:
    try:
        data = os.stat(wav)
        return data.st_size > 4096 and data.st_mtime_ns >= os.stat(project).st_mtime_ns
    except FileNotFoundError:
        return False


def _retake_banks(cfg, singer, phonemizer):
    if phonemizer != ustx.PHONEMIZER_ZH:
        return []
    from .retake import DEFAULT_BANKS
    banks = (cfg.get('mandarin_retake', DEFAULT_BANKS) or {}).get(singer, [])
    if isinstance(banks, str):
        banks = [banks]
    return [bank for bank in banks if bank != singer and
            (Path(render.SINGERS) / bank / 'dsconfig.yaml').is_file()]


def _signature(windows, banks):
    marks = [f'subharmonics-v1 {windows}'] if windows else []
    if banks:
        marks.append('vocal-retake-v2 ' + ','.join(banks))
    return ' '.join(marks)
