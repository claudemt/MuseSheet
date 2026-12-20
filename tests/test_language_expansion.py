import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from app.score2audio import cli, english, g2p, language, phonology, render, ustx, voicebanks
from app.score2audio.divisi import apply_detected_languages
from app.score2audio.score import Note, Part, Score


def simple_score(part):
    return Score(part, [(0, 120)], [(0, 4, 4)], 4, bars=[0], bar_len=[4],
                 order=[0], play_bars=[0])


def parse_ustx(part, cfg, *, name='test'):
    score = simple_score({part.pid: part})
    return yaml.safe_load(ustx.build(part, score, cfg, name=name))


def curve_points(data, abbr='dyn'):
    curve, = [item for item in data['voice_parts'][0]['curves'] if item['abbr'] == abbr]
    return list(zip(curve['xs'], curve['ys']))


def curve_value(points, position):
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= position <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (position - x0) / (x1 - x0)
    if position <= points[0][0]:
        return points[0][1]
    return points[-1][1]


class LanguageExpansionTests(unittest.TestCase):
    def test_language_normalization_and_detection(self):
        self.assertEqual(language.normalize_language('zh-CN'), 'zh')
        self.assertEqual(language.normalize_language('zh-HK'), 'yue')
        self.assertEqual(language.normalize_language('fr-FR'), 'fr')
        self.assertEqual(language.normalize_language('pt_BR'), 'pt')
        expected = {
            'Bonjour!': 'fr', 'Lluvia': 'es', 'Hábilmente': 'es', 'Abendlied': 'de',
            '群青': 'zh', 'きらきら': 'ja', '안녕': 'ko', 'привет': 'ru',
            'Aurumque': 'la', 'Firenze': 'it', 'Sarang': 'ko',
        }
        for text, code in expected.items():
            with self.subTest(text=text):
                self.assertEqual(language.detect_language(text), code)
        self.assertEqual(language.detect_language('群青', context='ja'), 'ja')
        self.assertEqual(language.detect_language('群青', context='yue'), 'yue')

    def test_humming_trill_and_romaji_normalization(self):
        for text in ('Oo', 'lu', 'ah', '啊', '嗯', 'lala', 'tralala', 'noo'):
            self.assertTrue(language.is_nonlexical(text), text)
        for text in ('La', 'la', 'Du', 'du', 'No', 'no', 'da', 'na'):
            self.assertFalse(language.is_humming(text), text)
        self.assertTrue(language.is_nonlexical('得儿'))
        self.assertTrue(language.is_trill('rr'))
        self.assertEqual(language.romaji_to_kana('no ma chi de'), 'のまちで')
        self.assertEqual(language.romaji_to_kana('ki ra ki ra'), 'きらきら')
        self.assertEqual(language.japanese_lyric('U'), 'う')
        self.assertEqual(language.humming_lyric('Oo', ustx.PHONEMIZER_ZH), '乌')
        self.assertEqual(language.humming_lyric('lu', english.PHONEMIZER), 'lu')

    def test_reconstruct_words_and_annotate_language_switch_and_humming(self):
        notes = [
            Note(0, 1, 60, lyric='wis', syllabic='begin', measure=1, language='en'),
            Note(1, 1, 62, lyric='dom', syllabic='end', measure=1, language='en'),
            Note(2, 1, 64, lyric='the beauty and the beast', measure=1),
            Note(3, 1, 65, lyric='Oo', measure=1),
        ]
        words = language.reconstruct_words(notes)
        self.assertEqual(words[(1, 1)][0][0], 'wisdom')
        self.assertEqual(words[(1, 1)][0][1], notes[:2])
        dominant = language.annotate_notes(notes, default='fr')
        self.assertIn(dominant, ('en', 'fr'))
        self.assertEqual(notes[0].language, 'en')
        self.assertEqual(notes[1].language, 'en')
        self.assertEqual(notes[2].language, 'en')
        self.assertTrue(notes[3].humming)
        self.assertEqual(notes[3].language, 'en')

        french = [Note(0, 1, 60, lyric='bonjour', measure=1)]
        self.assertEqual(language.annotate_notes(french), 'fr')
        self.assertEqual(french[0].language, 'fr')

    def test_common_cognates_and_vocalise_do_not_hijack_language(self):
        notes = [
            Note(0, 1, 60, lyric='There', measure=1),
            Note(1, 1, 62, lyric='still', measure=1),
            Note(2, 1, 64, lyric='come', measure=1),
            Note(3, 1, 65, lyric='me', measure=1),
            Note(4, 1, 67, lyric='die', measure=1),
        ]
        dominant = language.annotate_notes(notes)
        self.assertEqual(dominant, 'en')
        self.assertEqual({note.language for note in notes}, {'en'})
        vocalise = [Note(i, 1, 60, lyric=text, measure=1)
                    for i, text in enumerate(['na'] * 8 + ['ta', 'ti', 'ke', 'wo'])]
        self.assertEqual(language.annotate_notes(vocalise), 'en')
        self.assertEqual({note.language for note in vocalise}, {'en'})
        mixed = [Note(0, 1, 60, lyric='There', measure=1),
                 Note(1, 1, 62, lyric='goes', measure=1),
                 Note(2, 1, 64, lyric='a', measure=1),
                 Note(3, 1, 65, lyric='Bonjour', measure=1),
                 Note(4, 1, 67, lyric='why', measure=1),
                 Note(5, 1, 69, lyric='we', measure=1),
                 Note(6, 1, 71, lyric='live', measure=1)]
        language.annotate_notes(mixed)
        self.assertEqual([note.language for note in mixed],
                         ['en', 'en', 'en', 'fr', 'en', 'en', 'en'])

    def test_render_words_infers_missing_syllabic_and_records_diagnostics(self):
        diagnostics = []
        lyrics = english.render_words([
            ('be', '?', 0, 480), ('lie', '?', 480, 960), ('ve', '?', 960, 1440),
        ], diagnostics=diagnostics)
        self.assertEqual(lyrics, ['believe', '+', '+'])
        self.assertTrue(any('推断为 begin' in item for item in diagnostics))
        self.assertTrue(any('推断为 middle' in item for item in diagnostics))
        self.assertTrue(any('推断为 end' in item for item in diagnostics))

        diagnostics.clear()
        lyrics = english.render_words([
            ('a', '?', 0, 480), ('b', '?', 960, 1440),
        ], diagnostics=diagnostics)
        self.assertEqual(lyrics, ['a', 'b'])
        self.assertEqual(sum('按单音节处理' in item for item in diagnostics), 2)

        self.assertEqual(english.render_words([("don't", 'single', 0, 480)]), ["don't"])
        self.assertEqual(english.render_words([
            ('b', 'begin', 0, 1), ('e', 'middle', 1, 2),
            ('lie', 'middle', 2, 3), ('ved', 'end', 3, 4),
        ]), ['believed', '+~', '+', '+~'])

    def test_render_hints_skips_nonlexical_and_names_language_on_missing(self):
        hints = {'word': ('w', 'er')}
        self.assertEqual(
            english.render_hints(['Oo', 'lu', '+', 'word'], hints, strict=True, language='en'),
            ['Oo', 'lu', '+', 'word[w er]'])
        with self.assertRaisesRegex(ValueError, '西班牙语.*desconocida'):
            english.render_hints(['desconocida'], {}, strict=True, language='es')

    def test_native_inventory_and_pronunciations_are_language_parameterized(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = Path(directory) / 'LangBank'
            dur = bank / 'dsdur'
            dur.mkdir(parents=True)
            (bank / 'dsconfig.yaml').write_text('phonemes: acoustic.json\n', encoding='utf-8')
            (bank / 'acoustic.json').write_text(
                '{"es/eh": 1, "es/aa": 2, "de/eh": 3}', encoding='utf-8')
            (dur / 'dsconfig.yaml').write_text('phonemes: duration.txt\n', encoding='utf-8')
            (dur / 'duration.txt').write_text('es/eh es/aa de/eh', encoding='utf-8')
            (dur / 'dsdict-es.yaml').write_text(
                'symbols: [{symbol: es/eh}, {symbol: es/aa}, {symbol: es/zz}]\n', encoding='utf-8')
            (dur / 'dsdict-de.yaml').write_text(
                'symbols: [{symbol: de/eh}]\n', encoding='utf-8')
            (dur / 'dsdict-fr.yaml').write_text(
                'symbols: [{symbol: fr/eh}]\n', encoding='utf-8')

            self.assertEqual(english.native_phone_inventory(bank, 'es'), {'es/eh', 'es/aa'})
            self.assertEqual(english.native_phone_inventory(bank, 'de'), {'de/eh'})
            self.assertEqual(english.native_phone_inventory(bank, 'fr'), set())
            self.assertEqual(english.load_pronunciations(
                bank, {'Hola': ['es/eh', 'es/aa']}, 'es'), {'hola': ('es/eh', 'es/aa')})
            with self.assertRaisesRegex(ValueError, 'LangBank.*es.*es/zz'):
                english.load_pronunciations(bank, {'hola': ['es/zz']}, 'es')
            with self.assertRaisesRegex(ValueError, 'LangBank.*it'):
                english.native_phone_inventory(bank, 'it')

    def test_phonemizer_map_and_word_phonemizer_set(self):
        required = {'zh', 'ja', 'en', 'es', 'fr', 'de', 'la', 'it', 'ko', 'pt', 'ru', 'yue'}
        self.assertTrue(required <= set(ustx.LANGUAGE_PHONEMIZERS))
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['it'],
                         'OpenUtau.Core.DiffSinger.DiffSingerItalianPhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['ko'],
                         'OpenUtau.Core.DiffSinger.DiffSingerKoreanPhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['pt'],
                         'OpenUtau.Core.DiffSinger.DiffSingerPortuguesePhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['ru'],
                         'OpenUtau.Core.DiffSinger.DiffSingerRussianPhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['yue'],
                         'OpenUtau.Core.DiffSinger.DiffSingerJyutpingPhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['fr'],
                         'OpenUtau.Core.DiffSinger.DiffSingerFrenchMillfeuillePhonemizer')
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['de'],
                         'OpenUtau.Core.DiffSinger.DiDiffSingerGermanMarzipanPhonemizerr')
        self.assertTrue({ustx.LANGUAGE_PHONEMIZERS[code]
                         for code in ('en', 'es', 'fr', 'de', 'la', 'it', 'pt', 'ru')}
                        <= ustx.WORD_PHONEMIZERS)

    def test_auto_language_split_and_explicit_lanes(self):
        notes = [
            Note(0, 1, 60, lyric='Bonjour', language='fr', measure=1),
            Note(1, 1, 62, lyric='Hello', language='en', measure=1),
            Note(2, 1, 64, lyric='world', language='en', measure=1),
        ]
        score = simple_score({'P1': Part('P1', 'Choir', notes, lyric_language='en')})
        logs = []
        split = apply_detected_languages(score, log=logs.append)
        self.assertEqual(set(split.parts), {'P1', 'P1_fr'})
        self.assertEqual(split.parts['P1'].lyric_language, 'en')
        self.assertEqual([n.lyric for n in split.parts['P1'].notes], ['Hello', 'world'])
        self.assertEqual(split.parts['P1_fr'].lyric_language, 'fr')
        self.assertEqual([n.lyric for n in split.parts['P1_fr'].notes], ['Bonjour'])
        self.assertEqual(split.parts['P1_fr'].source_pid, 'P1')
        self.assertTrue(any('自动语言分轨 P1 -> P1(en), P1_fr(fr)' in row for row in logs))
        self.assertEqual(len(score.parts['P1'].notes), 3)

        explicit = Part('P2', 'Solo', [
            Note(0, 1, 65, lyric='Bonjour', language='fr', measure=1),
            Note(1, 1, 67, lyric='Hello', language='en', measure=1),
        ], lyric_language='fr', source_pid='SRC')
        score = simple_score({'P1': Part('P1', 'Choir', notes, lyric_language='en'),
                              'P2': explicit})
        kept = apply_detected_languages(score)
        self.assertEqual(set(kept.parts), {'P1', 'P1_fr', 'P2'})
        self.assertEqual(kept.parts['P2'].source_pid, 'SRC')
        self.assertEqual(kept.parts['P2'].lyric_language, 'fr')
        self.assertEqual([n.language for n in kept.parts['P2'].notes], ['fr', 'en'])

    def test_voicebank_catalog_and_language_role_matching(self):
        real = voicebanks.banks()
        self.assertIn('Chiaki', real)
        self.assertEqual(real['Chiaki']['num_lang'], 14)
        self.assertEqual(real['Chiaki']['release_policy'], 'link_only')
        self.assertFalse(any(meta['redistributable'] for meta in real.values()))

        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / 'banks.yaml'
            catalog.write_text('''version: 1
banks:
  Multi:
    languages: [es, en]
    trained_languages: [es]
    untrained_languages: [en]
    roles: [soprano]
    status: verified
    preferred_default: true
    redistributable: false
    release_policy: link_only
    recommended_range_midi: [60, 72]
''', encoding='utf-8')
            self.assertTrue(voicebanks.supports(voicebanks.bank('Multi', catalog), 'es-ES'))
            eligible = voicebanks.eligible_banks('es', 'soprano', catalog, check_installed=False)
            self.assertEqual([name for name, _ in eligible], ['Multi'])
            plan, chosen, warnings = voicebanks.resolve_default(
                'es', 'soprano', catalog, check_installed=False)
            self.assertEqual(chosen, 'Multi')
            self.assertEqual(plan[0][0], 'Multi')
            self.assertTrue(any('link_only' in item for item in warnings))

            plan, chosen, warnings = voicebanks.resolve_default(
                'en', 'soprano', catalog, check_installed=False)
            self.assertEqual(chosen, 'Multi')
            self.assertTrue(any('非训练/实验性支持' in item for item in warnings))

            plan, chosen, warnings = voicebanks.resolve_default(
                'es', 'alto', catalog, check_installed=False)
            self.assertIsNone(plan)
            self.assertTrue(any('alto' in item and 'Multi' in item for item in warnings))

            part = Part('P1', 'Soprano', [Note(0, 1, 59, measure=1)])
            out = voicebanks.range_warnings([('Multi',)], part, path=catalog, language='es')
            self.assertTrue(any('超出 Multi 的登记范围 60~72' in item for item in out))
            unknown = voicebanks.range_warnings([('Mystery',)], part, path=catalog, language='es')
            self.assertTrue(any('未在 config/voicebanks.yaml 登记' in item for item in unknown))

    def test_vocal_plan_precedence_and_pre_render_warnings(self):
        part = Part('P1', 'Soprano', [Note(0, 1, 64, lyric='Bonjour', measure=1)],
                    lyric_language='fr')
        with patch.object(voicebanks, 'resolve_default',
                          return_value=([('Chiaki',)], 'Chiaki', ['bank-warning'])) as resolver:
            warnings = []
            plan = cli._vocal_plan(part, 'soprano', {}, {}, warnings=warnings)
            self.assertEqual(plan, [('Chiaki',)])
            self.assertIn('bank-warning', warnings)
            resolver.assert_called_once()

        settings = {'voices': {'P1': [('Custom',)]}}
        with patch.object(voicebanks, 'resolve_default') as resolver:
            plan = cli._vocal_plan(part, 'soprano', {}, settings, warnings=[])
            self.assertEqual(plan, [('Custom',)])
            resolver.assert_not_called()

        settings = {'voices_by_language': {'fr': {'soprano': [('LangBank',)]}}}
        with patch.object(voicebanks, 'resolve_default') as resolver:
            plan = cli._vocal_plan(part, 'soprano', {}, settings, warnings=[])
            self.assertEqual(plan, [('LangBank',)])
            resolver.assert_not_called()

        cfg = {'voices': {'soprano': [('Fallback',)]}}
        with patch.object(voicebanks, 'resolve_default', return_value=(None, '', [])):
            warnings = []
            plan = cli._vocal_plan(part, 'soprano', cfg, {}, warnings=warnings)
            self.assertEqual(plan, [('Fallback',)])
            self.assertTrue(any('回退配置声部默认计划' in item for item in warnings))

        with patch.object(voicebanks, 'resolve_default', return_value=(None, '', [])):
            warnings = []
            plan = cli._vocal_plan(part, 'soprano', {}, {}, warnings=warnings)
            self.assertEqual(plan, cli.DEFAULT_PLAN['soprano'])
            self.assertTrue(any('回退内置声部兜底计划' in item for item in warnings))

    def test_g2p_examples_aliases_inventory_and_backends(self):
        self.assertEqual(g2p.lookup_example('Bonjour!', 'fr'),
                         ('fr/b', 'fr/on', 'fr/j', 'fr/ou', 'fr/r'))
        item = g2p.phonemize('Bonjour!', 'fr-FR', inventory={'fr/b', 'fr/on', 'fr/j', 'fr/ou', 'fr/r'})
        self.assertEqual(item['language'], 'fr')
        self.assertEqual(item['source'], 'examples')
        self.assertEqual(item['phones'], ('fr/b', 'fr/on', 'fr/j', 'fr/ou', 'fr/r'))
        self.assertEqual(item['missing'], [])
        self.assertIsNone(item['error'])

        item = g2p.phonemize('Bonjour', 'fr', inventory={'fr/b'})
        self.assertEqual(item['missing'], ['fr/j', 'fr/on', 'fr/ou', 'fr/r'])

        seen = []

        def fake(word, code):
            seen.append((word, code))
            return 'es/a es/b'

        item = g2p.phonemize('nueva', 'es', inventory={'es/a', 'es/p'},
                             aliases={'es/b': 'es/p'}, backend=fake, backend_name='fake')
        self.assertEqual(seen, [('nueva', 'es')])
        self.assertEqual(item['phones'], ('es/a', 'es/p'))
        self.assertEqual(item['source'], 'backend:fake')
        self.assertEqual(item['missing'], [])

        with patch.object(g2p, 'available_backends', return_value=[]):
            with patch.object(g2p, '_detect_backend', return_value=(None, None)):
                missing = g2p.phonemize('desconocida', 'es')
            self.assertIsNone(missing['phones'])
            self.assertIn('未安装可选 G2P 后端', missing['error'])
            self.assertIn('desconocida', missing['error'])

        bad = g2p.phonemize('bonjour', 'xx')
        self.assertIn('未知语言', bad['error'])

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'examples.yaml'
            path.write_text('''languages:
  es:
    lluvia: [es/lh, es/ua]
''', encoding='utf-8')
            self.assertEqual(g2p.phonemize('Lluvia', 'es', path=path)['phones'],
                             ('es/lh', 'es/ua'))
            with patch.object(g2p, 'available_backends', return_value=[]):
                out = g2p.phonemize_notes({'es': ['lluvia'], 'fr': ['bonjour']},
                                          inventories={'es': {'es/lh', 'es/ua'}}, path=path)
            self.assertEqual(out, {'es': {'lluvia': ['es/lh', 'es/ua']}})

    def test_cli_g2p_pronunciations_uses_bank_inventory_and_warns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            singers = root / 'Singers'
            bank = singers / 'TestBank'
            dur = bank / 'dsdur'
            dur.mkdir(parents=True)
            (bank / 'dsconfig.yaml').write_text('phonemes: acoustic.json\n', encoding='utf-8')
            (bank / 'acoustic.json').write_text(
                '{"es/r": 1, "es/i": 2, "es/t": 3, "es/m": 4, "es/o": 5, "es/a": 6}',
                encoding='utf-8')
            (dur / 'dsconfig.yaml').write_text('phonemes: duration.txt\n', encoding='utf-8')
            (dur / 'duration.txt').write_text('es/r es/i es/t es/m es/o es/a', encoding='utf-8')
            (dur / 'dsdict-es.yaml').write_text(
                'symbols: [{symbol: es/r}, {symbol: es/i}, {symbol: es/t}, '
                '{symbol: es/m}, {symbol: es/o}, {symbol: es/a}]\n', encoding='utf-8')
            part = Part('P1', 'Soprano', [
                Note(0, 1, 60, lyric='rit', syllabic='begin', measure=1),
                Note(1, 1, 62, lyric='mo', syllabic='end', measure=1),
                Note(2, 1, 64, lyric='Oo', measure=1),
                Note(3, 1, 65, lyric='desconocida', measure=1),
            ], lyric_language='es')
            with patch.object(render, 'SINGERS', str(singers)), \
                    patch.object(g2p, 'available_backends', return_value=[]):
                warnings = []
                result = cli._g2p_pronunciations(
                    'TestBank', ustx.LANGUAGE_PHONEMIZERS['es'], part,
                    {'keep': ('x',)}, warnings=warnings)
                self.assertEqual(result['keep'], ('x',))
                self.assertEqual(result['ritmo'], ('es/r', 'es/i', 'es/t', 'es/m', 'es/o'))
                self.assertNotIn('oo', result)
                self.assertEqual(len(warnings), 1)
                self.assertIn('无可用 G2P 后端', warnings[0])
                self.assertIn('desconocida', warnings[0])

                example = root / 'examples.yaml'
                example.write_text('''languages:
  es:
    desconocida: [es/zz]
''', encoding='utf-8')
                warnings = []
                result = cli._g2p_pronunciations(
                    'TestBank', ustx.LANGUAGE_PHONEMIZERS['es'], part, None,
                    warnings=warnings, path=example)
                result = result or {}
                self.assertNotIn('desconocida', result)
                self.assertTrue(any('含声库未映射音素' in item and 'es/zz' in item
                                    for item in warnings))

                warnings = []
                nueva = Part('P1', 'Soprano', [
                    Note(0, 1, 60, lyric='nueva', measure=1)], lyric_language='es')
                cli._g2p_pronunciations(
                    'TestBank', ustx.LANGUAGE_PHONEMIZERS['es'], nueva, None,
                    warnings=warnings, path=example,
                    backend=lambda word, code: [], backend_name='fake')
                self.assertTrue(any('fake' in item or '未返回' in item for item in warnings))

            with patch.object(render, 'SINGERS', str(root / 'missing')):
                warnings = []
                result = cli._g2p_pronunciations(
                    'TestBank', ustx.LANGUAGE_PHONEMIZERS['es'], part, None,
                    warnings=warnings)
                self.assertIsNone(result)
                self.assertTrue(any('无法读取 TestBank 的 es 音素集' in item
                                    for item in warnings))

    def test_vocal_options_defaults_and_overrides(self):
        defaults = cli._vocal_options({}, {})
        self.assertEqual(defaults['vibrato_scale'], 1.0)
        self.assertEqual(defaults['vibrato_periods'], [150.0, 172.0, 192.0])
        self.assertEqual(defaults['dyn_offsets'], [-2.5, 1.0, 3.0])
        self.assertEqual(defaults['vibrato_min_beats'], 3.0)
        self.assertEqual(defaults['vibrato_length'], 72)
        self.assertEqual(defaults['vibrato_in'], 35)
        self.assertEqual(defaults['vibrato_out'], 25)
        self.assertEqual(defaults['vibrato_depth_base'], 11.0)
        self.assertEqual(defaults['vibrato_depth_slope'], 0.22)
        self.assertIsNone(defaults['vibrato_max_depth'])
        self.assertIsNone(defaults['breath_limit'])
        self.assertEqual(defaults['release_gap_scale'], 1.0)
        self.assertEqual(defaults['accent_scale'], 1.0)
        self.assertEqual(defaults['attack_boost'], 0.0)
        self.assertEqual(defaults['stress_scale'], 0.0)
        self.assertEqual(defaults['release_scale'], 1.0)
        self.assertEqual(defaults['legato_lift'], 1.0)
        self.assertTrue(defaults['phrase_shape'])

        cfg = {'vocal': {
            'vibrato_min_beats': 4.0, 'vibrato_length': 90, 'vibrato_max_depth': 18.4,
            'breath_limit': [50, -10], 'phrase_shape': False, 'release_gap_scale': -2,
            'vibrato_periods': [160, 180],
        }, 'vibrato_scale': 0.5, 'breathiness': 12.0}
        settings = {'vocal': {'vibrato_min_beats': 2.5, 'legato_lift': 1.5},
                    'vibrato_scale': 0.8}
        options = cli._vocal_options(cfg, settings)
        self.assertEqual(options['vibrato_min_beats'], 2.5)
        self.assertEqual(options['vibrato_length'], 90)
        self.assertEqual(options['vibrato_max_depth'], 18)
        self.assertEqual(options['breath_limit'], (-10.0, 50.0))
        self.assertFalse(options['phrase_shape'])
        self.assertEqual(options['release_gap_scale'], 0.0)
        self.assertEqual(options['legato_lift'], 1.5)
        self.assertEqual(options['vibrato_scale'], 0.8)
        self.assertEqual(options['breathiness'], 12.0)
        self.assertEqual(options['vibrato_periods'], [160.0, 180.0])
        self.assertIsNone(cli._vocal_options({'vocal': {'breath_limit': [1]}}, {})['breath_limit'])

    def test_vibrato_controls_threshold_length_depth_and_defaults(self):
        default = ustx._vibrato(1920, 60, 1.0)
        self.assertIn('length: 72', default)
        self.assertIn('period: 168', default)
        self.assertIn('depth: 11', default)
        self.assertIn('in: 35', default)
        self.assertIn('out: 25', default)
        self.assertIn('length: 0', ustx._vibrato(480, 60, 1.0))
        self.assertEqual(
            ustx._vibrato(1920, 60, 1.0),
            ustx._vibrato(1920, 60, 1.0, min_beats=3.0, length=72, vin=35, vout=25,
                          depth_base=11.0, depth_slope=0.22))

        short = Note(0, 2, 72, lyric='ah', measure=1)
        cfg = ustx.VoiceCfg('test', vibrato_scale=1.0, vibrato_min_beats=1.5,
                            vibrato_length=120, vibrato_in=20, vibrato_out=15,
                            vibrato_depth_base=6.0, vibrato_depth_slope=0.5,
                            vibrato_max_depth=10)
        data = parse_ustx(Part('P1', 'Soprano', [short]), cfg)
        note, = data['voice_parts'][0]['notes']
        self.assertEqual(note['vibrato']['length'], 120)
        self.assertEqual(note['vibrato']['in'], 20)
        self.assertEqual(note['vibrato']['out'], 15)
        self.assertEqual(note['vibrato']['depth'], 10)

        default_note = parse_ustx(Part('P1', 'Soprano', [short]),
                                  ustx.VoiceCfg('test'))['voice_parts'][0]['notes'][0]
        self.assertEqual(default_note['vibrato']['length'], 0)

    def test_breath_limit_clamps_follow_curve_and_keeps_default(self):
        notes = [
            Note(0, 1, 60, lyric='soft', dyn_val=-80, measure=1),
            Note(1, 1, 62, lyric='loud', dyn_val=90, measure=1),
        ]
        part = Part('P1', 'Soprano', notes)
        cfg = ustx.VoiceCfg('test', breathiness=20.0, bre_follow=0.5,
                            breath_limit=(0.0, 10.0), phrase_shape=False)
        points = curve_points(parse_ustx(part, cfg), 'bre')
        self.assertTrue(all(0.0 <= y <= 10.0 for _, y in points))
        self.assertEqual(max(y for _, y in points), 10.0)
        self.assertEqual(min(y for _, y in points), 0.0)

        unclamped = ustx.VoiceCfg('test', breathiness=20.0, bre_follow=0.5,
                                  phrase_shape=False)
        points = curve_points(parse_ustx(part, unclamped), 'bre')
        self.assertGreater(max(y for _, y in points), 10.0)
        self.assertLess(min(y for _, y in points), 0.0)

        fixed = ustx.VoiceCfg('test', breathiness=25.0, breath_limit=(0.0, 10.0))
        points = curve_points(parse_ustx(part, fixed), 'bre')
        self.assertEqual({y for _, y in points}, {10.0})

    def test_release_gap_scale_controls_breath_cut(self):
        notes = [
            Note(0, 1, 60, lyric='Hello.', arts=['breath-mark'], measure=1),
            Note(1, 1, 62, lyric='world', measure=1),
        ]
        part = Part('P1', 'Soprano', notes)
        for scale, expected in ((1.0, 320), (0.5, 398), (0.0, 480)):
            with self.subTest(scale=scale):
                cfg = ustx.VoiceCfg('test', release_gap_scale=scale, phrase_shape=False)
                data = parse_ustx(part, cfg)
                first = data['voice_parts'][0]['notes'][0]
                self.assertEqual(first['duration'], expected)

    def test_accent_attack_and_stress_dynamics_controls(self):
        accent = Part('P1', 'Soprano', [Note(0, 1, 60, lyric='ah', accent=1.0, measure=1)])
        default = curve_value(curve_points(parse_ustx(
            accent, ustx.VoiceCfg('test', phrase_shape=False))), 6)
        self.assertEqual(default, 26.0)
        scaled = curve_value(curve_points(parse_ustx(
            accent, ustx.VoiceCfg('test', phrase_shape=False, accent_scale=0.5,
                                  attack_boost=4.0))), 6)
        self.assertEqual(scaled, 17.0)

        plain = Part('P1', 'Soprano', [Note(0, 1, 60, lyric='ah', measure=1)])
        self.assertEqual(curve_value(curve_points(parse_ustx(
            plain, ustx.VoiceCfg('test', phrase_shape=False, attack_boost=8.0))), 6), 8.0)
        self.assertEqual(curve_value(curve_points(parse_ustx(
            plain, ustx.VoiceCfg('test', phrase_shape=False, attack_boost=8.0))), 48), 0.0)

        spanish = Part('P1', 'Soprano', [
            Note(0, 1, 60, lyric='co', syllabic='begin', language='es', measure=1),
            Note(1, 1, 62, lyric='ra', syllabic='middle', language='es', measure=1),
            Note(2, 1, 64, lyric='zón', syllabic='end', language='es', measure=1),
        ], lyric_language='es')
        cfg = ustx.VoiceCfg('test', phonemizer=ustx.LANGUAGE_PHONEMIZERS['es'],
                            phrase_shape=False, stress_scale=12.0)
        points = curve_points(parse_ustx(spanish, cfg))
        self.assertEqual(curve_value(points, 966), 12.0)
        self.assertEqual(curve_value(points, 1030), 3.0)
        unstressed = curve_points(parse_ustx(
            spanish, ustx.VoiceCfg('test', phonemizer=ustx.LANGUAGE_PHONEMIZERS['es'],
                                   phrase_shape=False)))
        self.assertEqual(curve_value(unstressed, 966), 0.0)
        self.assertIn((1, 960, 64), ustx._stressed_keys(spanish))

    def test_phrase_shape_release_scale_and_legato_lift(self):
        phrase = Part('P1', 'Soprano', [
            Note(0, 1, 60, lyric='one', measure=1),
            Note(1, 1, 62, lyric='two', measure=1),
        ])
        default = curve_value(curve_points(parse_ustx(phrase, ustx.VoiceCfg('test'))), 480)
        self.assertEqual(default, 3.0)
        lifted = curve_value(curve_points(parse_ustx(
            phrase, ustx.VoiceCfg('test', legato_lift=2.0))), 480)
        self.assertEqual(lifted, 6.0)
        flat = curve_value(curve_points(parse_ustx(
            phrase, ustx.VoiceCfg('test', phrase_shape=False))), 480)
        self.assertEqual(flat, 0.0)

        final = Part('P1', 'Soprano', [Note(0, 1, 60, lyric='end.', measure=1)])
        self.assertEqual(curve_value(curve_points(parse_ustx(
            final, ustx.VoiceCfg('test'))), 480), -24.0)
        self.assertEqual(curve_value(curve_points(parse_ustx(
            final, ustx.VoiceCfg('test', release_scale=0.5))), 480), -12.0)
        self.assertEqual(curve_value(curve_points(parse_ustx(
            final, ustx.VoiceCfg('test', phrase_shape=False))), 480), 0.0)

    def test_phonology_profiles_and_stress_rules(self):
        self.assertEqual(phonology.stress_index('Hábilmente', 'es'), 0)
        self.assertEqual(phonology.stress_index('corazón', 'es'), 2)
        self.assertEqual(phonology.stress_index('corazon', 'es'), 1)
        self.assertEqual(phonology.stress_index('amore', 'it'), 1)
        self.assertEqual(phonology.stress_index('belle', 'fr'), 1)
        self.assertTrue(phonology.has_long_vowel('こう', 'ja'))
        self.assertTrue(phonology.has_long_vowel('see', 'de'))
        self.assertFalse(phonology.has_long_vowel('see', 'en'))
        self.assertTrue(phonology.liaison_candidate('les', 'amours', 'fr'))
        self.assertFalse(phonology.liaison_candidate('les', 'amours', 'en'))
        profile = phonology.word_phonology('corazón', 'es')
        self.assertEqual(profile['stressed'], 'on')
        self.assertEqual(profile['profile']['stress'], 'penultimate')

    def test_foreign_place_name_does_not_leak_into_following_english_or_humming(self):
        notes = [
            Note(0, 1, 60, lyric='Return', measure=1),
            Note(1, 1, 62, lyric='to', measure=1),
            Note(2, 1, 64, lyric='a', measure=1),
            Note(3, 1, 64, lyric='land', measure=1),
            Note(4, 1, 64, lyric='called', measure=1),
            Note(5, 0.25, 64, lyric='PA', syllabic='begin', measure=1),
            Note(5.25, 0.25, 64, lyric='RA', syllabic='middle', measure=1),
            Note(5.5, 0.25, 64, lyric='I', syllabic='middle', measure=1),
            Note(5.75, 0.5, 64, lyric='SO.', syllabic='end', measure=1),
            Note(6.25, 0.5, 65, lyric='No', measure=1),
            Note(6.75, 0.5, 67, lyric='space', measure=1),
            Note(7.25, 0.5, 69, lyric='allows', measure=1),
            Note(7.75, 0.5, 69, lyric='them', measure=1),
            Note(8.25, 0.5, 69, lyric='to', measure=1),
            Note(8.75, 1, 69, lyric='Doo', measure=1),
            Note(9.75, 1, 69, lyric='world.', measure=1),
        ]
        self.assertEqual(language.annotate_notes(notes), 'en')
        self.assertEqual([note.language for note in notes],
                         ['en', 'en', 'en', 'en', 'en',
                          'es', 'es', 'es', 'es',
                          'en', 'en', 'en', 'en', 'en', 'en', 'en'])
        self.assertTrue(notes[-2].humming)

    def test_example_config_documents_multilingual_vocal_controls(self):
        root = Path(__file__).resolve().parents[1]
        template = yaml.safe_load((root / 'config' / 'config.example.yaml').read_text(encoding='utf-8'))
        for key in ('voices', 'voices_by_language', 'g2p', 'vocal', 'voicebanks'):
            self.assertIn(key, template)
        for key in ('vibrato_min_beats', 'vibrato_length', 'vibrato_in', 'vibrato_out',
                    'vibrato_depth_base', 'vibrato_depth_slope', 'vibrato_max_depth',
                    'breath_limit', 'release_gap_scale', 'accent_scale', 'attack_boost',
                    'stress_scale', 'release_scale', 'legato_lift', 'phrase_shape'):
            self.assertIn(key, template['vocal'])
        self.assertEqual(template['voicebanks'], 'config/voicebanks.yaml')

    def test_release_compliance_manifest_and_attribution_docs(self):
        root = Path(__file__).resolve().parents[1]
        manifest = yaml.safe_load((root / 'config' / 'asset-sources.json').read_text(encoding='utf-8'))
        components = manifest.get('components') or []
        names = [item.get('name', '') for item in components]
        self.assertTrue(names)
        self.assertFalse([name for name in names if name.startswith('singer-')])
        for item in components:
            self.assertTrue(item.get('url') or item.get('file'))
            self.assertTrue(item.get('marker'))
        catalog = voicebanks.banks()
        self.assertEqual(len(catalog), 11)
        for name, entry in catalog.items():
            self.assertFalse(entry.get('redistributable'))
            self.assertIn(entry.get('release_policy'), ('link_only', 'local_only'))
            self.assertTrue(entry.get('author'))
            self.assertTrue(entry.get('license'))
            self.assertTrue(entry.get('credit'))
        doc = (root / 'docs' / 'THIRD-PARTY-VOICEBANKS.md').read_text(encoding='utf-8')
        for token in ('Chiaki', 'Vocal: Chiaki', 'Apache-2.0', 'shONe', 'tigermeat',
                      'Alemon', '红血球AE3803', 'link_only', 'local_only', 'WikiPron'):
            self.assertIn(token, doc)
        vocal_doc = (root / 'docs' / '声乐表现与试听基准.md').read_text(encoding='utf-8')
        for token in ('V1', 'V4', 'V9', 'vocal_settings', 'release_gap_scale', '已知限制'):
            self.assertIn(token, vocal_doc)


if __name__ == '__main__':
    unittest.main()
