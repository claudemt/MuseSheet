import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.score2audio import cli, language, ustx
from app.score2audio.divisi import apply_note_language_lanes
from app.score2audio.score import Note, Part, Score


def _score(parts):
    return Score(parts, [(0, 120)], [(0, 4, 4)], 4, bars=[0], bar_len=[4],
                 order=[0], play_bars=[0])


class NoteLanguageLaneTests(unittest.TestCase):
    def test_mixed_language_part_splits_into_lanes_keeping_source_pid(self):
        notes = [
            Note(0, 1, 60, lyric='Hello', language='en', measure=1),
            Note(1, 1, 62, lyric='world', language='en', measure=1),
            Note(2, 1, 64, lyric='Bonjour', language='fr', measure=1),
        ]
        part = Part('P1', 'Choir', notes, lyric_language='en', source_pid='SRC')
        score = _score({'P1': part})

        out = apply_note_language_lanes(score)

        self.assertEqual(set(out.parts), {'P1', 'P1_fr'})
        main = out.parts['P1']
        foreign = out.parts['P1_fr']
        self.assertEqual(main.lyric_language, 'en')
        self.assertEqual(main.source_pid, 'SRC')
        self.assertEqual([n.lyric for n in main.notes], ['Hello', 'world'])
        self.assertEqual(foreign.lyric_language, 'fr')
        self.assertEqual(foreign.source_pid, 'SRC')
        self.assertEqual([n.lyric for n in foreign.notes], ['Bonjour'])

        self.assertEqual(len(score.parts['P1'].notes), 3)
        self.assertEqual([n.language for n in score.parts['P1'].notes],
                         ['en', 'en', 'fr'])

    def test_single_language_part_is_not_split(self):
        notes = [
            Note(0, 1, 60, lyric='Hello', language='en', measure=1),
            Note(1, 1, 62, lyric='world', language='en', measure=1),
        ]
        part = Part('P1', 'Choir', notes, lyric_language='en')
        score = _score({'P1': part})

        out = apply_note_language_lanes(score)

        self.assertEqual(set(out.parts), {'P1'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes], ['Hello', 'world'])

    def test_humming_and_untagged_notes_fall_back_to_dominant_lane(self):
        notes = [
            Note(0, 1, 60, lyric='Hello', language='en', measure=1),
            Note(1, 1, 62, lyric='Bonjour', language='fr', measure=1),
            Note(2, 1, 64, lyric='Oo', humming=True, measure=1),
            Note(3, 1, 65, lyric='la', measure=1),
        ]
        part = Part('P1', 'Choir', notes, lyric_language='en')
        score = _score({'P1': part})

        out = apply_note_language_lanes(score)

        self.assertEqual(set(out.parts), {'P1', 'P1_fr'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes],
                         ['Hello', 'Oo', 'la'])
        self.assertEqual([n.lyric for n in out.parts['P1_fr'].notes], ['Bonjour'])

    def test_unknown_language_does_not_block_split(self):
        notes = [
            Note(0, 1, 60, lyric='Hello', language='en', measure=1),
            Note(1, 1, 62, lyric='Xyz', language='xx', measure=1),
        ]
        part = Part('P1', 'Choir', notes, lyric_language='en')
        logs = []
        out = apply_note_language_lanes(_score({'P1': part}), log=logs.append)
        self.assertEqual(set(out.parts), {'P1', 'P1_xx'})
        self.assertTrue(any('xx' in row and '音素器' in row for row in logs))

    def test_load_performance_path_produces_language_lanes(self):
        xml = '''<score-partwise xmlns:xml="http://www.w3.org/XML/1998/namespace">
          <part-list><score-part id="P1"><part-name>Soprano</part-name></score-part></part-list>
          <part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>
              <lyric xml:lang="en"><text>Hello</text></lyric></note>
            <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration>
              <lyric xml:lang="fr"><text>Bonjour</text></lyric></note>
          </measure></part></score-partwise>'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lanes.musicxml'
            path.write_text(xml, encoding='utf-8')
            sc = cli.load_performance(str(path), {})

        by_language = {p.lyric_language: p for p in sc.parts.values()}
        self.assertEqual(set(by_language), {'en', 'fr'})
        self.assertEqual([n.lyric for n in by_language['en'].notes], ['Hello'])
        self.assertEqual([n.lyric for n in by_language['fr'].notes], ['Bonjour'])

    def test_existing_language_sibling_lanes_are_authoritative(self):
        main_notes = [
            Note(0, 1, 60, lyric='Hello', language='en', measure=1),
            Note(1, 1, 62, lyric='Bonjour', language='fr', measure=1),
        ]
        fr_notes = [
            Note(2, 1, 64, lyric='Bonjour', language='en', measure=1),
        ]
        main = Part('P1', 'Soprano', main_notes, lyric_language='en', source_pid='P1')
        fr = Part('P1_fr', 'Soprano', fr_notes, lyric_language='fr', source_pid='P1')
        out = apply_note_language_lanes(_score({'P1': main, 'P1_fr': fr}))
        self.assertEqual(set(out.parts), {'P1', 'P1_fr'})
        self.assertEqual([n.lyric for n in out.parts['P1'].notes], ['Hello', 'Bonjour'])
        self.assertEqual([n.lyric for n in out.parts['P1_fr'].notes], ['Bonjour'])


class ResolvePhonemizerTests(unittest.TestCase):
    def test_priority_language_then_settings_then_cfg_then_default(self):
        zh = ustx.PHONEMIZER_ZH
        en = ustx.PHONEMIZER_EN

        self.assertEqual(
            cli._resolve_phonemizer('fr', 'Singer', {}, {}, zh),
            ustx.LANGUAGE_PHONEMIZERS['fr'])

        settings = {'phonemizers': {'Singer': ustx.LANGUAGE_PHONEMIZERS['ja']}}
        self.assertEqual(
            cli._resolve_phonemizer('xx', 'Singer', {}, settings, zh),
            ustx.LANGUAGE_PHONEMIZERS['ja'])

        cfg = {'phonemizers': {'Singer': ustx.LANGUAGE_PHONEMIZERS['ko']}}
        self.assertEqual(
            cli._resolve_phonemizer('xx', 'Singer', cfg, {}, zh),
            ustx.LANGUAGE_PHONEMIZERS['ko'])

        self.assertEqual(
            cli._resolve_phonemizer('xx', 'Singer', {}, {}, en), en)

    def test_unknown_language_warns_and_falls_back(self):
        warnings = []
        result = cli._resolve_phonemizer('xx', 'Singer', {}, {},
                                         ustx.PHONEMIZER_ZH,
                                         warnings=warnings, pid='P1')
        self.assertEqual(result, ustx.PHONEMIZER_ZH)
        self.assertTrue(any('xx' in row and '音素器映射' in row for row in warnings))
        self.assertTrue(any('P1' in row and 'Singer' in row for row in warnings))

    def test_unknown_configured_phonemizer_warns_and_falls_back(self):
        settings = {'phonemizers': {'Singer': 'Some.Unknown.Phonemizer'}}
        warnings = []
        result = cli._resolve_phonemizer('xx', 'Singer', {}, settings,
                                         ustx.PHONEMIZER_ZH, warnings=warnings, pid='P1')
        self.assertEqual(result, ustx.PHONEMIZER_ZH)
        self.assertTrue(any('Unknown.Phonemizer' in row and '已知类名' in row
                            for row in warnings))

    def test_external_plugin_missing_falls_back_and_present_is_used(self):
        la = ustx.EXTERNAL_PHONEMIZERS['la']

        with patch.object(ustx, 'phonemizer_available', return_value=False):
            warnings = []
            result = cli._resolve_phonemizer('la', 'Singer', {}, {},
                                             ustx.PHONEMIZER_ZH,
                                             warnings=warnings, pid='P1')
        self.assertEqual(result, ustx.PHONEMIZER_ZH)
        self.assertTrue(any(la in row and '未就位' in row for row in warnings))

        with patch.object(ustx, 'phonemizer_available', return_value=True):
            result = cli._resolve_phonemizer('la', 'Singer', {}, {},
                                             ustx.PHONEMIZER_ZH)
        self.assertEqual(result, la)

    def test_config_override_for_external_plugin_missing_falls_through(self):
        settings = {'phonemizers': {'Singer': ustx.EXTERNAL_PHONEMIZERS['la']}}
        with patch.object(ustx, 'phonemizer_available', return_value=False):
            warnings = []
            result = cli._resolve_phonemizer('xx', 'Singer', {}, settings,
                                             ustx.PHONEMIZER_EN, warnings=warnings)
        self.assertEqual(result, ustx.PHONEMIZER_EN)
        self.assertTrue(any('未就位' in row for row in warnings))


class LanguageMapTests(unittest.TestCase):
    def test_map_covers_all_supported_languages(self):
        for code in language.SUPPORTED_LANGUAGES:
            with self.subTest(code=code):
                self.assertIn(code, ustx.LANGUAGE_PHONEMIZERS)

    def test_builtin_names_are_declared_and_latin_is_external(self):
        for code in ('zh', 'ja', 'en', 'es', 'fr', 'de', 'it', 'ko', 'pt', 'ru', 'yue'):
            with self.subTest(code=code):
                self.assertIn(ustx.LANGUAGE_PHONEMIZERS[code], ustx.BUILTIN_PHONEMIZERS)
        self.assertEqual(ustx.LANGUAGE_PHONEMIZERS['la'],
                         ustx.EXTERNAL_PHONEMIZERS['la'])
        self.assertNotIn(ustx.LANGUAGE_PHONEMIZERS['la'], ustx.BUILTIN_PHONEMIZERS)

    def test_german_fallback_is_a_declared_builtin(self):
        self.assertIn(ustx.DE_FALLBACK_PHONEMIZER, ustx.BUILTIN_PHONEMIZERS)
        self.assertNotEqual(ustx.DE_FALLBACK_PHONEMIZER,
                            ustx.LANGUAGE_PHONEMIZERS['de'])

    def test_phonemizer_available_recognizes_builtin_without_disk_scan(self):
        self.assertTrue(ustx.phonemizer_available(ustx.LANGUAGE_PHONEMIZERS['fr']))
        self.assertFalse(ustx.phonemizer_available(''))


if __name__ == '__main__':
    unittest.main()
