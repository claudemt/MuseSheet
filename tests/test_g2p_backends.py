import importlib.util
import unittest
from unittest.mock import patch

from app.score2audio import g2p
from app.score2audio.language import SUPPORTED_LANGUAGES


def _has_backend(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


class BackendReportTests(unittest.TestCase):
    def test_report_partitions_all_optional_backends(self):
        report = g2p.backend_report()
        installed = set(report['installed'])
        missing = set(report['missing'])
        self.assertEqual(installed | missing, {'epitran', 'gruut', 'phonemizer'})
        self.assertFalse(installed & missing)
        self.assertEqual(report['available'], bool(installed))
        if missing:
            self.assertTrue(report['hint'])
            for name in missing:
                self.assertIn(name, report['hint'])

    def test_capabilities_only_list_installed_backends(self):
        report = g2p.backend_report()
        self.assertEqual(set(report['capabilities']), set(report['installed']))
        for name, codes in report['capabilities'].items():
            for code in codes:
                self.assertIn(code, SUPPORTED_LANGUAGES)

    def test_backend_mappings_cover_supported_languages(self):
        for name, mapping in g2p._BACKEND_LANG_MAPS.items():
            for code in mapping:
                self.assertIn(code, SUPPORTED_LANGUAGES)

    def test_no_backend_diagnostics_lists_all_candidates(self):
        with patch.object(g2p, 'available_backends', return_value=[]):
            diagnostics = g2p.backend_diagnostics()
            item = g2p.phonemize('desconocida', 'es')
        self.assertTrue(diagnostics)
        for name in ('epitran', 'gruut', 'phonemizer'):
            self.assertIn(name, diagnostics[0])
        self.assertTrue(item['unknown_backend'])
        self.assertEqual(set(item['suggestions']), {'epitran', 'gruut', 'phonemizer'})


class BackendFallbackTests(unittest.TestCase):
    def _chain(self, callers):
        return [(name, caller) for name, caller in callers]

    def test_exception_falls_back_to_next_backend(self):
        seen = []

        def broken(word, code):
            seen.append(word)
            raise RuntimeError('boom')

        def working(word, code):
            seen.append(word)
            return ['a', 'b']

        chain = self._chain([('broken', broken), ('working', working)])
        with patch.object(g2p, '_iter_backends', return_value=iter(chain)), \
             patch.object(g2p, '_detect_backend', return_value=chain[0]):
            item = g2p.phonemize('nueva', 'es')
        self.assertEqual(seen, ['nueva', 'nueva'])
        self.assertEqual(item['phones'], ('a', 'b'))
        self.assertEqual(item['source'], 'backend:working')
        self.assertIsNone(item['error'])

    def test_empty_result_falls_back_to_next_backend(self):
        def empty(word, code):
            return []

        def working(word, code):
            return ['x']

        chain = self._chain([('empty', empty), ('working', working)])
        with patch.object(g2p, '_iter_backends', return_value=iter(chain)), \
             patch.object(g2p, '_detect_backend', return_value=chain[0]):
            item = g2p.phonemize('nueva', 'es')
        self.assertEqual(item['phones'], ('x',))
        self.assertEqual(item['source'], 'backend:working')
        self.assertIsNone(item['error'])

    def test_all_backends_fail_records_errors(self):
        def broken1(word, code):
            raise RuntimeError('first')

        def broken2(word, code):
            raise RuntimeError('second')

        chain = self._chain([('b1', broken1), ('b2', broken2)])
        with patch.object(g2p, '_iter_backends', return_value=iter(chain)), \
             patch.object(g2p, '_detect_backend', return_value=chain[0]):
            item = g2p.phonemize('nueva', 'es')
        self.assertIsNone(item['phones'])
        self.assertFalse(item['unknown_backend'])
        self.assertIn('first', item['error'])
        self.assertIn('second', item['error'])

    def test_invalid_language_and_empty_word_still_error(self):
        item = g2p.phonemize('hola', 'xx')
        self.assertIsNone(item['phones'])
        self.assertIn('未知语言', item['error'])

        item = g2p.phonemize('!!!', 'es')
        self.assertIsNone(item['phones'])
        self.assertIn('没有可查词形', item['error'])

    def test_backend_ipa_is_aligned_to_prefixed_inventory(self):
        item = g2p.phonemize('Tag', 'de', inventory={'de/t', 'de/a', 'de/k'},
                             backend=lambda word, code: ['t', 'aː', 'k'],
                             backend_name='fake')
        self.assertEqual(item['phones'], ('de/t', 'de/a', 'de/k'))
        self.assertEqual(item['missing'], [])
        self.assertIsNone(item['error'])

        item = g2p.phonemize('Tag', 'de', inventory={'de/t', 'de/a'},
                             backend=lambda word, code: ['t', 'aː', 'ç'],
                             backend_name='fake')
        self.assertEqual(item['phones'], ('de/t', 'de/a', 'ç'))
        self.assertEqual(item['missing'], ['ç'])


class RealBackendSmokeTests(unittest.TestCase):
    @unittest.skipUnless(_has_backend('gruut'), 'gruut 未安装')
    def test_gruut_phonemizes_unknown_word(self):
        item = g2p.phonemize('desconocida', 'es')
        self.assertEqual(item['source'], 'backend:gruut')
        self.assertTrue(item['phones'])
        self.assertIsNone(item['error'])

    @unittest.skipUnless(_has_backend('phonemizer'), 'phonemizer 未安装')
    def test_phonemizer_strips_espeak_language_markup(self):
        caller = g2p._phonemizer_backend('ru')
        phones = list(caller('svet', 'ru'))
        for token in phones:
            self.assertNotRegex(token, r'^\([a-z-]+\)$')
        self.assertTrue(phones)

    @unittest.skipUnless(_has_backend('gruut') or _has_backend('phonemizer'),
                         '无已装 G2P 后端')
    def test_phonemize_notes_collects_g2p_phones(self):
        diagnostics: list[str] = []
        out = g2p.phonemize_notes(
            {'es': ['desconocida']},
            inventories={'es': set()},
            diagnostics=diagnostics)
        self.assertEqual(out, {})
        self.assertTrue(diagnostics)
        self.assertIn('desconocida', diagnostics[0])

        item = g2p.phonemize('desconocida', 'es')
        if item['phones'] and not item['error']:
            out = g2p.phonemize_notes(
                {'es': ['desconocida']},
                inventories={'es': set(item['phones'])})
            self.assertEqual(out, {'es': {'desconocida': list(item['phones'])}})


if __name__ == '__main__':
    unittest.main()
