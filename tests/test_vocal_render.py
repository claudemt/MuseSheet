import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from app.score2audio import cli, english, pipeline, render, ustx
from app.score2audio.score import gliss_spans
from app.score2audio.score import Note, Part, Score, load


class VocalRenderTest(unittest.TestCase):
    def test_opted_in_english_hints_use_first_supported_entry_and_keep_extensions(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = Path(directory)
            (bank / 'native.yaml').write_text('''entries:
- {grapheme: hear, phonemes: [h, iy]}
- {grapheme: river, phonemes: [r, ax]}
- {grapheme: on, phonemes: [on]}
''', encoding='utf-8')
            (bank / 'symbols.yaml').write_text('''symbols:
- {symbol: hh}
- {symbol: iy}
- {symbol: r}
- {symbol: ax}
- {symbol: er}
- {symbol: on}
''', encoding='utf-8')
            (bank / 'dur.txt').write_text('hh iy r ax er on', encoding='utf-8')
            (bank / 'acoustic.txt').write_text('hh iy r er on', encoding='utf-8')
            (bank / 'fallback.txt').write_text('hear\tr iy\nriver\tr iy r er\n', encoding='utf-8')
            hints = english.load_hints(bank, {
                'lexicons': ['native.yaml', 'fallback.txt'], 'symbols': 'symbols.yaml',
                'phonemes': ['dur.txt', 'acoustic.txt'], 'aliases': {'h': 'hh'},
            })
        self.assertEqual(english.render_hints(['Hear', 'river', '+', '+~', 'on'], hints),
                         ['Hear[hh iy]', 'river[r iy r er]', '+', '+~', 'on[on]'])
        with self.assertRaisesRegex(ValueError, 'worlds'):
            english.render_hints(['worlds'], hints)

    def test_melisma_uses_milliseconds_and_tenth_semitones(self):
        notes = [Note(1, 1, 60, lyric='啊'), Note(2, 1, 62)]
        part = Part('P1', 'Soprano', notes)
        score = Score({'P1': part}, [(0, 100), (1.5, 200)], [(0, 4, 4)], 3)
        voice = ustx.VoiceCfg('test', hum=False)
        data = yaml.safe_load(ustx.build(part, score, voice))
        note, = data['voice_parts'][0]['notes']
        self.assertEqual(note['duration'], 960)
        self.assertEqual(note['lyric'], '啊')
        self.assertEqual(note['vibrato']['length'], 0)
        points = note['pitch']['data']
        self.assertEqual([p['x'] for p in points], [0, 449.375, 450, 750])
        self.assertEqual([p['y'] for p in points], [0, 0, 20, 20])
        self.assertTrue(cli._pitch_matches(score, 480, 960, notes, note['pitch']))
        points[2].update(x=480, y=200)
        self.assertFalse(cli._pitch_matches(score, 480, 960, notes, note['pitch']))

    def test_reviewed_word_pronunciation_keeps_native_fallback_for_other_words(self):
        with tempfile.TemporaryDirectory() as directory:
            bank = Path(directory)
            dur = bank / 'dsdur'
            dur.mkdir()
            (bank / 'dsconfig.yaml').write_text('phonemes: acoustic.json\n', encoding='utf-8')
            (bank / 'acoustic.json').write_text('{"en/eh": 1, "en/v": 2}', encoding='utf-8')
            (dur / 'dsconfig.yaml').write_text('phonemes: duration.txt\n', encoding='utf-8')
            (dur / 'duration.txt').write_text('en/eh en/v en/x', encoding='utf-8')
            (dur / 'dsdict-en.yaml').write_text('symbols: [{symbol: en/eh}, {symbol: en/v}]\n',
                                               encoding='utf-8')
            overrides = english.load_pronunciations(bank, {'evry': ['en/eh', 'en/v']})
            self.assertEqual(english.render_hints(['Evry', '+', 'word'], overrides, strict=False),
                             ['Evry[en/eh en/v]', '+', 'word'])
            with self.assertRaisesRegex(ValueError, 'en/x'):
                english.load_pronunciations(bank, {'evry': ['en/x']})

    def test_written_glissando_spans_only_the_marked_note(self):
        notes = [Note(0, 1, 77, lyric='via'),
                 Note(1, 1, 76, glissandi=(('glissando', '1', 'start'),)),
                 Note(2, 1, 64, lyric='La', glissandi=(('glissando', '1', 'stop'),)),
                 Note(3, 1, 72)]
        part = Part('P1', 'Soprano', notes)
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 4)
        curve = yaml.safe_load(ustx.build(part, score, ustx.VoiceCfg('test')))
        via, la = curve['voice_parts'][0]['notes']
        self.assertEqual([p['x'] for p in via['pitch']['data']], [0, 498.958333, 500, 1000])
        self.assertEqual([p['y'] for p in via['pitch']['data']], [0, 0, -10, -130])
        self.assertEqual([p['x'] for p in la['pitch']['data']], [0, 498.958333, 500, 1000])
        self.assertEqual([p['y'] for p in la['pitch']['data']], [0, 0, 80, 80])
        self.assertTrue(cli._pitch_matches(score, 0, 960, notes[:2], via['pitch'],
                                           gliss_spans(notes)))
        self.assertFalse(cli._pitch_matches(score, 0, 960, notes[:2], via['pitch']))
        with self.assertRaisesRegex(ValueError, '缺终点'):
            gliss_spans(notes[:2])

    def test_midi_glissando_can_use_a_tied_continuation_and_independent_target(self):
        notes = [Note(0, 1, 65, lyric='flight.', tie_start=True),
                 Note(1, 1, 65, tie_stop=True, glissandi=(('slide', '1', 'start'),)),
                 Note(2, 1, 77, tie_start=True, glissandi=(('slide', '1', 'stop'),)),
                 Note(3, 1, 77, tie_stop=True)]
        part = Part('P1', 'Soprano', notes)
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 4)
        from app.score2audio import midi

        data = midi.score_midi_data(score, 'TiedSlide')
        self.assertTrue(data.startswith(b'MThd'))
        with self.assertRaisesRegex(ValueError, '滑音端点'):
            gliss_spans(notes)

    def test_midi_glissando_channels_stay_exclusive_when_parts_overflow(self):
        from app.score2audio import midi

        parts = {}
        for i in range(18):
            notes = [Note(0, 1, 60 + i % 12, lyric='ah')]
            if i == 0:
                notes = [Note(0, 1, 60, lyric='ah', glissandi=(('slide', '1', 'start'),)),
                         Note(1, 1, 67, glissandi=(('slide', '1', 'stop'),))]
            parts[f'P{i + 1}'] = Part(f'P{i + 1}', ('Soprano', 'Alto', 'Tenor', 'Bass')[i % 4], notes)
        score = Score(parts, [(0, 120)], [(0, 4, 4)], 2)
        data = midi.score_midi_data(score, 'Overflow Slide')
        self.assertTrue(data.startswith(b'MThd'))

    def test_mandarin_hint_preserves_printed_character_and_melisma(self):
        notes = [Note(0, 1, 63, lyric='愽，'), Note(1, 1, 64), Note(2, 1, 63, lyric='博！')]
        part = Part('P1', 'Tenor', notes)
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 3)
        with patch.object(english, 'native_phone_inventory', return_value={'zh/b', 'zh/o'}):
            phones = cli._mandarin_pronunciations('test', ustx.PHONEMIZER_ZH, {'愽': ['zh/b', 'zh/o']})
            with self.assertRaisesRegex(ValueError, 'zh/x'):
                cli._mandarin_pronunciations('test', ustx.PHONEMIZER_ZH, {'愽': ['zh/x']})
        voice = ustx.VoiceCfg('test', mandarin_pronunciations=phones)
        data = yaml.safe_load(ustx.build(part, score, voice))
        rendered = data['voice_parts'][0]['notes']
        self.assertEqual([(n['lyric'], n['duration']) for n in rendered],
                         [('愽[zh/b zh/o]', 960), ('博', 480)])
        self.assertEqual([notes[0].lyric, notes[2].lyric], ['愽，', '博！'])
        settings = {'mandarin_pronunciations': {'P1': {'愽': ['zh/b', 'zh/o']}}}
        self.assertEqual(pipeline.pronunciation_problems(score, ['P1'], settings), [])
        settings = {'mandarin_pronunciations': {'P1': {'搏': ['zh/b', 'zh/o']}}}
        self.assertIn('搏', pipeline.pronunciation_problems(score, ['P1'], settings)[0])

    def test_staccato_remains_short_after_melisma_duration_calculation(self):
        part = Part('P1', 'Soprano', [Note(0, 1, 60, lyric='啊', arts=['staccato'])])
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 1)
        data = yaml.safe_load(ustx.build(part, score, ustx.VoiceCfg('test', hum=False)))
        note, = data['voice_parts'][0]['notes']
        self.assertEqual(note['duration'], 249)
        self.assertEqual(note['pitch']['data'][-1]['x'], 259.375)

    def test_phrase_shape_preserves_syllables_pitch_articulation_and_rests(self):
        notes = [Note(0, 1, 60, lyric='wis-', syllabic='begin', slur_start='1'),
                 Note(1, 1, 62, lyric='dom,', syllabic='end', slur_stop='1'),
                 Note(2.5, 1, 63, lyric='we', arts=['staccato'])]
        part = Part('P1', 'Soprano', notes)
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 3.5)
        voice = ustx.VoiceCfg('test', phonemizer=english.PHONEMIZER)
        rendered = yaml.safe_load(ustx.build(part, score, voice))['voice_parts'][0]
        self.assertEqual([(n['position'], n['duration'], n['lyric']) for n in rendered['notes']],
                         [(0, 480, 'wisdom'), (480, 480, '+'), (1200, 249, 'we')])
        self.assertTrue(all(n['pitch']['data'][0]['x'] == 0 and not n['pitch']['snap_first']
                            for n in rendered['notes']))
        dyn, = [curve for curve in rendered['curves'] if curve['abbr'] == 'dyn']
        curve = dict(zip(dyn['xs'], dyn['ys']))
        self.assertEqual(curve[480], 6)
        self.assertEqual(curve[960], -24)
        self.assertEqual(curve[1200], 0)

    def test_chord_ties_and_single_note_slur_fallback(self):
        chord = [Note(0, 1, 60, tie_start=True), Note(0, 1, 64, slur_start='1'),
                 Note(1, 1, 60, tie_stop=True), Note(1, 1, 64, slur_stop='1')]
        vocal = [Note(0, 1, 60, lyric='啊', slur_start='1'), Note(1, 1, 60, slur_stop='1')]
        self.assertEqual([(n.on, n.dur, n.midi) for n in ustx.merge_ties(chord)],
                         [(0, 2, 60), (0, 1, 64), (1, 1, 64)])
        self.assertEqual([(n.on, n.dur, n.lyric) for n in ustx.merge_ties(vocal)], [(0, 2, '啊')])
        self.assertEqual(chord[0].dur, 1)

    def test_two_printed_identical_lyrics_under_a_phrase_slur_keep_both_attacks(self):
        notes = [Note(0, 1, 60, lyric='啦', slur_start='1'),
                 Note(1, 1, 60, lyric='啦', slur_stop='1')]
        self.assertEqual(len(ustx.merge_ties(notes)), 2)

    def test_melisma_does_not_bridge_a_rest_or_switch_voice(self):
        start = Note(0, 1, 60, lyric='啊')
        for continuation in (Note(1.005, 1, 62), Note(1, 1, 62, voice=2), Note(1, 1, 62, staff=2)):
            with self.subTest(continuation=continuation):
                self.assertEqual(len(ustx._merge_melisma([start, continuation])), 2)
        self.assertEqual(len(ustx._merge_melisma([start, Note(1, 1, 62)])), 1)

    def test_repeated_measure_selects_second_lyric_only_on_second_visit(self):
        xml = '''<score-partwise>
          <part-list><score-part id="P1"><part-name>Soprano</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <barline location="left"><repeat direction="forward"/></barline>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration>
              <lyric number="2"><syllabic>end</syllabic><text>星</text></lyric>
              <lyric number="1"><text>天</text></lyric>
            </note>
          </measure><measure number="2">
            <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration>
              <lyric number="1"><text>空</text></lyric>
            </note>
            <barline location="right"><repeat direction="backward"/></barline>
          </measure></part>
        </score-partwise>'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'verses.musicxml'
            path.write_text(xml, encoding='utf-8')
            written = load(str(path), unfold=False).parts['P1'].voiced()
            played = load(str(path)).parts['P1'].voiced()
        self.assertEqual([n.lyric for n in written], ['天', '空'])
        self.assertEqual([n.lyric for n in played], ['天', '空', '星', '空'])
        self.assertEqual(played[2].syllabic, 'end')

    def test_failed_render_cannot_replace_valid_stem(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'test.ustx'
            project.write_text('tempo changed', encoding='utf-8')
            wav = root / 'test.wav'
            old = b'O' * 5000
            wav.write_bytes(old)
            old_ns = project.stat().st_mtime_ns - 1_000_000_000
            os.utime(wav, ns=(old_ns, old_ns))
            self.assertFalse(cli._stem_current(str(project), str(wav)))

            def fake_run(command, **kwargs):
                fresh = Path(command[command.index('--output') + 1])
                fresh.write_bytes(b'N' * 6000)
                return SimpleNamespace(returncode=1)

            with patch.object(render.subprocess, 'run', side_effect=fake_run):
                self.assertFalse(render.render_vocal(str(project), str(wav)))
            self.assertEqual(wav.read_bytes(), old)
            self.assertFalse(cli._stem_current(str(project), str(wav)))
