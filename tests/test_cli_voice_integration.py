import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.score2audio import cli, g2p, render, ustx
from app.score2audio.score import Note, Part

XML_TWO_PARTS = '''<score-partwise version="4.0">
  <part-list>
    <score-part id="P1"><part-name>Soprano I</part-name></score-part>
    <score-part id="P2"><part-name>Soprano II</part-name></score-part>
  </part-list>
  <part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration>
      <lyric number="1"><syllabic>single</syllabic><text>啊</text></lyric></note>
    <note><pitch><step>D</step><octave>4</octave></pitch><duration>2</duration>
      <lyric number="1"><syllabic>single</syllabic><text>啊</text></lyric></note>
  </measure></part>
  <part id="P2"><measure number="1"><attributes><divisions>1</divisions></attributes>
    <note><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration>
      <lyric number="1"><syllabic>single</syllabic><text>啊</text></lyric></note>
    <note><pitch><step>F</step><octave>4</octave></pitch><duration>2</duration>
      <lyric number="1"><syllabic>single</syllabic><text>啊</text></lyric></note>
  </measure></part>
</score-partwise>'''


def _write_lang_bank(root: Path, name: str = 'LangBank') -> Path:
    bank = root / name
    dur = bank / 'dsdur'
    dur.mkdir(parents=True)
    (bank / 'dsconfig.yaml').write_text('phonemes: acoustic.json\n', encoding='utf-8')
    (bank / 'acoustic.json').write_text(json.dumps({
        'en/h': 1, 'en/eh': 2, 'en/l': 3, 'en/ou': 4,
        'fr/b': 5, 'fr/on': 6,
    }), encoding='utf-8')
    (dur / 'dsconfig.yaml').write_text('phonemes: duration.txt\n', encoding='utf-8')
    (dur / 'duration.txt').write_text('en/h en/eh en/l en/ou fr/b fr/on', encoding='utf-8')
    (dur / 'dsdict-en.yaml').write_text(
        'symbols: [{symbol: en/h}, {symbol: en/eh}, {symbol: en/l}, {symbol: en/ou}, {symbol: en/zz}]\n',
        encoding='utf-8')
    (dur / 'dsdict-fr.yaml').write_text(
        'symbols: [{symbol: fr/b}, {symbol: fr/on}, {symbol: fr/zz}]\n', encoding='utf-8')
    return bank


class CliVoiceIntegrationTests(unittest.TestCase):
    def test_build_applies_role_profiles_and_completes_vocal_settings(self):
        import yaml

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            xml = root / 'scale.musicxml'
            xml.write_text(XML_TWO_PARTS, encoding='utf-8')
            outdir = root / 'out'
            cfg = {
                'singers': {'SopTest': {'colors': ['Chiaki']}},
                'voices': {
                    'soprano': [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]],
                    'alto': [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]],
                    'tenor': [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]],
                    'baritone': [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]],
                    'bass': [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]],
                },
                'vocal': {
                    'vibrato_scale': 1.0,
                    'tension': 0.2,
                    'role_profiles': {
                        'soprano': {'vibrato_multiplier': 1.1, 'tension_offset': 0.1},
                    },
                },
                'g2p': False,
            }
            cfg_path = root / 'config.yaml'
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding='utf-8')
            with patch('app.score2audio.render.render_all', return_value=[]):
                info = cli.build(str(xml), str(outdir), str(cfg_path), voices_per_part=1)

            entry = info['vocal_settings']['P1_v0']
            self.assertAlmostEqual(entry['vibrato_scale'], 1.0 * 0.93 * 1.1, places=4)
            self.assertAlmostEqual(entry['tension'], 0.3, places=4)
            self.assertIn('hum', entry)
            self.assertIn('breath', entry)
            self.assertIn('vibrato_period', entry)
            self.assertTrue(any('合唱同质化' in w for w in info.get('warnings', [])),
                            info.get('warnings'))
            ustx_text = (outdir / 'projects' / 'P1_v0.ustx').read_text(encoding='utf-8')
            data = yaml.safe_load(ustx_text)
            self.assertEqual(data['tracks'][0]['phonemizer'], ustx.PHONEMIZER_ZH)

    def test_build_default_role_profiles_match_legacy_formula(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            xml = root / 'scale.musicxml'
            xml.write_text(XML_TWO_PARTS, encoding='utf-8')
            cfg = {
                'singers': {'SopTest': {'colors': ['Chiaki']}},
                'voices': {role: [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]]
                           for role in ('soprano', 'alto', 'tenor', 'baritone', 'bass')},
                'vocal': {'vibrato_scale': 0.8, 'tension': 0.15},
                'g2p': False,
            }
            cfg_path = root / 'config.yaml'
            import yaml
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding='utf-8')
            with patch('app.score2audio.render.render_all', return_value=[]):
                info = cli.build(str(xml), str(root / 'out'), str(cfg_path), voices_per_part=1)
            entry = info['vocal_settings']['P1_v0']
            self.assertAlmostEqual(entry['vibrato_scale'], 0.8 * 0.93, places=4)
            self.assertAlmostEqual(entry['tension'], 0.15, places=4)

    def test_word_pronunciations_accepts_language_grouped_map_and_validates_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            singers = Path(directory)
            _write_lang_bank(singers)
            grouped = {
                'en': {'Hello': ['en/h', 'en/eh', 'en/l', 'en/ou']},
                'fr': {'Bonjour': ['fr/b', 'fr/on']},
            }
            with patch.object(render, 'SINGERS', str(singers)):
                got = cli._word_pronunciations(
                    'LangBank', ustx.PHONEMIZER_EN, grouped, 'en')
                self.assertEqual(got, {'hello': ('en/h', 'en/eh', 'en/l', 'en/ou')})
                self.assertEqual(
                    cli._words_for_language(grouped, 'fr'),
                    {'Bonjour': ['fr/b', 'fr/on']})
                with self.assertRaisesRegex(ValueError, 'LangBank.*en.*en/zz'):
                    cli._word_pronunciations(
                        'LangBank', ustx.PHONEMIZER_EN,
                        {'en': {'bad': ['en/zz']}}, 'en')

    def test_g2p_no_backend_warning_lists_optional_backends(self):
        part = Part('P1', 'Soprano', [Note(0, 1, 60, lyric='Zzyzx', measure=1)],
                    lyric_language='en')
        with tempfile.TemporaryDirectory() as directory:
            singers = Path(directory)
            _write_lang_bank(singers)
            warnings = []
            with patch.object(render, 'SINGERS', str(singers)), \
                    patch.object(g2p, 'available_backends', return_value=[]):
                cli._g2p_pronunciations(
                    'LangBank', ustx.PHONEMIZER_EN, part, None,
                    enabled=True, warnings=warnings,
                    path=str(Path(directory) / 'missing-examples.yaml'))
        joined = '\n'.join(warnings)
        self.assertIn('无可用 G2P 后端', joined)
        self.assertIn('epitran', joined)
        self.assertIn('gruut', joined)
        self.assertIn('phonemizer', joined)

    def test_end_to_end_mixed_part_uses_per_lane_phonemizer(self):
        xml = '''<score-partwise version="4.0">
          <part-list><score-part id="P1"><part-name>Soprano</part-name></score-part></part-list>
          <part id="P1"><measure number="1"><attributes><divisions>1</divisions></attributes>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>
              <lyric number="1" xml:lang="en"><syllabic>single</syllabic><text>Hello</text></lyric></note>
            <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration>
              <lyric number="1" xml:lang="fr"><syllabic>single</syllabic><text>Bonjour</text></lyric></note>
          </measure></part></score-partwise>'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            xml_path = root / 'mixed.musicxml'
            xml_path.write_text(xml, encoding='utf-8')
            import yaml
            cfg = {
                'singers': {'SopTest': {'colors': ['Chiaki']}},
                'voices': {role: [['SopTest', 0.0, 1.0, 0.0, 0.0, 0.0]]
                           for role in ('soprano', 'alto', 'tenor', 'baritone', 'bass')},
                'g2p': False,
            }
            cfg_path = root / 'config.yaml'
            cfg_path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding='utf-8')
            with patch('app.score2audio.render.render_all', return_value=[]):
                info = cli.build(str(xml_path), str(root / 'out'), str(cfg_path))
            by_lang = {}
            for pid, meta in info['parts'].items():
                for voice in meta['voices']:
                    data = yaml.safe_load(Path(
                        root / 'out' / 'projects' /
                        voice['stem'].replace('.wav', '.ustx')).read_text(encoding='utf-8'))
                    by_lang[meta['role'] + ':' + pid] = (
                        data['tracks'][0]['phonemizer'], data['voice_parts'][0]['notes'])
            self.assertEqual(len(by_lang), 2, by_lang.keys())
            phonemizers = {phon for phon, _ in by_lang.values()}
            self.assertEqual(phonemizers, {ustx.PHONEMIZER_EN,
                                           ustx.LANGUAGE_PHONEMIZERS['fr']})
            for phon, notes in by_lang.values():
                expected = ('en' if phon == ustx.PHONEMIZER_EN else 'fr')
                self.assertEqual([n['lyric'] for n in notes],
                                 {'en': ['Hello'], 'fr': ['Bonjour']}[expected])


if __name__ == '__main__':
    unittest.main()
