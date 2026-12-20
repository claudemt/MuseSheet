import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.score2audio import english, g2p


def make_bank(directory: Path, phones_by_lang: dict[str, list[str]]) -> Path:
    bank = Path(directory) / 'LangBank'
    dur = bank / 'dsdur'
    dur.mkdir(parents=True)
    acoustic: dict[str, int] = {}
    duration: list[str] = []
    for phones in phones_by_lang.values():
        for phone in phones:
            acoustic[phone] = 1
            duration.append(phone)
    (bank / 'dsconfig.yaml').write_text('phonemes: acoustic.json\n', encoding='utf-8')
    (bank / 'acoustic.json').write_text(json.dumps(acoustic), encoding='utf-8')
    (dur / 'dsconfig.yaml').write_text('phonemes: duration.txt\n', encoding='utf-8')
    (dur / 'duration.txt').write_text(' '.join(duration), encoding='utf-8')
    for lang, phones in phones_by_lang.items():
        symbols = ', '.join(f'{{symbol: {phone}}}' for phone in phones)
        (dur / f'dsdict-{lang}.yaml').write_text(f'symbols: [{symbols}]\n', encoding='utf-8')
    return bank


class PronunciationInventoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bank = make_bank(self._tmp.name, {
            'es': ['es/eh', 'es/aa'],
            'fr': ['fr/eh', 'fr/on'],
            'pt': ['pt/a', 'pt/o'],
        })

    def test_inventory_normalizes_language_aliases(self):
        self.assertEqual(english.native_phone_inventory(self.bank, 'es'),
                         {'es/eh', 'es/aa'})
        self.assertEqual(english.native_phone_inventory(self.bank, 'fr-FR'),
                         {'fr/eh', 'fr/on'})
        self.assertEqual(english.native_phone_inventory(self.bank, 'pt_BR'),
                         {'pt/a', 'pt/o'})

    def test_valid_pronunciation_round_trip(self):
        result = english.load_pronunciations(
            self.bank, {'Hola': ['es/eh', 'es/aa']}, 'es')
        self.assertEqual(result, {'hola': ('es/eh', 'es/aa')})

    def test_validation_error_includes_bank_language_word_and_phone(self):
        with self.assertRaisesRegex(ValueError, 'LangBank.*es.*es/zz') as ctx:
            english.load_pronunciations(self.bank, {'hola': ['es/zz']}, 'es')
        message = str(ctx.exception)
        self.assertIn('hola', message)
        self.assertIn('es', message)

        with self.assertRaisesRegex(ValueError, 'LangBank.*你好'):
            english.load_pronunciations(self.bank, {'你好': ['es/eh']}, 'es')

        with self.assertRaisesRegex(ValueError, 'LangBank.*it'):
            english.native_phone_inventory(self.bank, 'it')

    def test_default_label_uses_language_name_not_hardcoded_english(self):
        with self.assertRaisesRegex(ValueError, '法语') as ctx:
            english.load_pronunciations(self.bank, {'merci': ['fr/zz']}, 'fr')
        self.assertNotIn('英文', str(ctx.exception))
        self.assertIn('fr/zz', str(ctx.exception))
        self.assertIn('merci', str(ctx.exception))

    def test_missing_dictionary_error_reports_relative_path(self):
        with self.assertRaisesRegex(ValueError, 'LangBank.*it.*dsdict-it.yaml'):
            english.native_phone_inventory(self.bank, 'it')


class PronunciationMapTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bank = make_bank(self._tmp.name, {
            'fr': ['fr/b', 'fr/eh'],
            'es': ['es/a', 'es/o'],
        })

    def test_flat_map_resolves_under_given_language(self):
        parsed = english.parse_pronunciation_map({'merci': ['fr/m', 'fr/eh']}, 'fr')
        self.assertEqual(parsed, {'fr': {'merci': ('fr/m', 'fr/eh')}})

    def test_grouped_map_parses_per_language(self):
        entry = {'fr': {'bonjour': ['fr/b']}, 'es': {'hola': ['es/a']}}
        parsed = english.parse_pronunciation_map(entry)
        self.assertEqual(parsed, {'fr': {'bonjour': ('fr/b',)},
                                  'es': {'hola': ('es/a',)}})

    def test_invalid_structure_raises_with_bank_and_language(self):
        with self.assertRaises(ValueError):
            english.parse_pronunciation_map('not-a-dict')
        with self.assertRaisesRegex(ValueError, '词条'):
            english.parse_pronunciation_map({'x': 1})
        with self.assertRaisesRegex(ValueError, '分组语言'):
            english.parse_pronunciation_map({'xx': {'a': ['x/y']}})
        with self.assertRaisesRegex(ValueError, '词条'):
            english.parse_pronunciation_map({'': ['fr/a']})

    def test_load_groups_validates_each_language_against_inventory(self):
        entry = {'fr': {'bonjour': ['fr/b']}, 'es': {'hola': ['es/a']}}
        result = english.load_pronunciation_groups(self.bank, entry)
        self.assertEqual(result, {'fr': {'bonjour': ('fr/b',)},
                                  'es': {'hola': ('es/a',)}})

        with self.assertRaisesRegex(ValueError, 'LangBank.*fr.*bonjour.*fr/zz') as ctx:
            english.load_pronunciation_groups(self.bank, {'fr': {'bonjour': ['fr/zz']}})
        self.assertIn('法语', str(ctx.exception))

    def test_load_groups_flat_entry(self):
        result = english.load_pronunciation_groups(
            self.bank, {'hola': ['es/a', 'es/o']}, language='es')
        self.assertEqual(result, {'es': {'hola': ('es/a', 'es/o')}})


class G2PDiagnosticsTests(unittest.TestCase):
    def test_backend_report_lists_all_optional_backends(self):
        report = g2p.backend_report()
        names = set(report['installed']) | set(report['missing'])
        self.assertEqual(names, {'epitran', 'gruut', 'phonemizer'})
        diagnostics = g2p.backend_diagnostics()
        if report['missing']:
            self.assertTrue(diagnostics)
            for backend in ('epitran', 'gruut', 'phonemizer'):
                self.assertIn(backend, diagnostics[0])

    def test_no_backend_error_names_word_language_and_backends(self):
        with patch.object(g2p, '_detect_backend', return_value=(None, None)), \
             patch.object(g2p, 'available_backends', return_value=[]):
            item = g2p.phonemize('desconocida', 'es')
        self.assertIsNone(item['phones'])
        self.assertIn('未安装可选 G2P 后端', item['error'])
        self.assertIn('desconocida', item['error'])
        self.assertIn('es', item['error'])
        self.assertTrue(item['unknown_backend'])
        self.assertEqual(set(item['suggestions']), {'epitran', 'gruut', 'phonemizer'})

    def test_custom_backend_success_empty_and_exception(self):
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

        item = g2p.phonemize('nueva', 'es', backend=lambda w, c: [], backend_name='empty')
        self.assertIsNone(item['phones'])
        self.assertIn('未返回', item['error'])
        self.assertIn('nueva', item['error'])

        def broken(word, code):
            raise RuntimeError('boom')

        item = g2p.phonemize('nueva', 'es', backend=broken, backend_name='broken')
        self.assertIn('失败', item['error'])
        self.assertIn('boom', item['error'])

    def test_missing_inventory_phones_are_recorded(self):
        item = g2p.phonemize('Bonjour', 'fr', inventory={'fr/b'})
        self.assertEqual(item['missing'], ['fr/j', 'fr/on', 'fr/ou', 'fr/r'])
        self.assertIsNone(item['error'])

    def test_phonemize_notes_collects_diagnostics(self):
        diagnostics: list[str] = []
        out = g2p.phonemize_notes(
            {'es': ['lluvia', 'desconocida']},
            inventories={'es': {'es/lh', 'es/u', 'es/b', 'es/y', 'es/a'}},
            diagnostics=diagnostics)
        self.assertEqual(out, {'es': {'lluvia': ['es/lh', 'es/u', 'es/b', 'es/y', 'es/a']}})
        self.assertEqual(len(diagnostics), 1)
        self.assertIn('es', diagnostics[0])
        self.assertIn('desconocida', diagnostics[0])

        diagnostics.clear()
        out = g2p.phonemize_notes(
            {'fr': ['bonjour']}, inventories={'fr': {'fr/b'}}, diagnostics=diagnostics)
        self.assertEqual(out, {})
        self.assertTrue(any('fr/j' in entry and 'bonjour' in entry for entry in diagnostics))

    def test_phonemize_notes_without_diagnostics_keeps_old_behavior(self):
        out = g2p.phonemize_notes({'es': ['lluvia']},
                                   inventories={'es': {'es/lh', 'es/u', 'es/b', 'es/y', 'es/a'}})
        self.assertEqual(out, {'es': {'lluvia': ['es/lh', 'es/u', 'es/b', 'es/y', 'es/a']}})


class ExamplesConfigTests(unittest.TestCase):
    def test_bonjour_entry_unchanged(self):
        self.assertEqual(g2p.lookup_example('Bonjour!', 'fr'),
                         ('fr/b', 'fr/on', 'fr/j', 'fr/ou', 'fr/r'))

    def test_new_high_frequency_entries_lookup(self):
        expected = {
            ('merci', 'fr'): ('fr/m', 'fr/eh', 'fr/r', 'fr/s', 'fr/i'),
            ('agua', 'es'): ('es/a', 'es/g', 'es/w', 'es/a'),
            ('liebe', 'de'): ('de/l', 'de/i', 'de/b', 'de/e'),
            ('notte', 'it'): ('it/n', 'it/o', 'it/t', 'it/e'),
            ('cielo', 'it'): ('it/ch', 'it/e', 'it/l', 'it/o'),
            ('saudade', 'pt'): ('pt/s', 'pt/aw', 'pt/d', 'pt/a', 'pt/d', 'pt/e'),
            ('amor', 'pt'): ('pt/a', 'pt/m', 'pt/o', 'pt/r'),
            ('beauty', 'en'): ('en/b', 'en/iy', 'en/y', 'en/uw', 'en/t', 'en/iy'),
            ('music', 'en'): ('en/m', 'en/y', 'en/uw', 'en/z', 'en/ih', 'en/k'),
            ('pax', 'la'): ('la/p', 'la/a', 'la/ks'),
        }
        for (word, lang), phones in expected.items():
            with self.subTest(word=word, lang=lang):
                self.assertEqual(g2p.lookup_example(word, lang), phones)

    def test_new_entry_phonemizes_with_matching_inventory(self):
        item = g2p.phonemize('Merci', 'fr-FR',
                             inventory={'fr/m', 'fr/eh', 'fr/r', 'fr/s', 'fr/i'})
        self.assertEqual(item['language'], 'fr')
        self.assertEqual(item['source'], 'examples')
        self.assertEqual(item['phones'], ('fr/m', 'fr/eh', 'fr/r', 'fr/s', 'fr/i'))
        self.assertEqual(item['missing'], [])


if __name__ == '__main__':
    unittest.main()
