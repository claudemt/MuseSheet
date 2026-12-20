import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET

import numpy as np
import soundfile as sf

from app.score2audio import cli, rhythmic_voice, ustx
from app.score2audio.midi import _rhythmic_track
from app.score2audio.score import Note, Part, Score, load
from app.tools.check_compat import percussion_roundtrip
from app.tools.render_spoken_voice import slot_boundaries


class RhythmicVoiceTest(unittest.TestCase):
    def test_pitched_crossheads_speak_one_syllable_per_note_and_leave_the_following_sung_note(self):
        xml = '''<score-partwise><part-list><score-part id="V"><part-name>Soprano</part-name></score-part></part-list>
          <part id="V"><measure number="1"><attributes><divisions>1</divisions></attributes>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><notehead>x</notehead>
            <lyric><syllabic>begin</syllabic><text>Hel</text></lyric></note>
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><notehead>cross</notehead>
            <lyric><syllabic>end</syllabic><text>lo</text></lyric></note>
          <note><unpitched/><duration>1</duration><notehead>x</notehead><lyric><text>there.</text></lyric></note>
          <note><pitch><step>D</step><octave>4</octave></pitch><duration>1</duration><notehead>x</notehead>
            <lyric><text>Ah</text></lyric><play><other-play type="musesheet-delivery">sung</other-play></play></note>
          </measure></part></score-partwise>'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'dialogue.musicxml'
            path.write_text(xml, encoding='utf-8')
            score = load(str(path))
        self.assertEqual([(n.on, n.midi) for n in score.parts['V'].voiced()], [(3, 62)])
        events = rhythmic_voice.attacks(score, 'V')
        self.assertEqual([(e.lyric, e.on, e.end, e.delivery) for e in events],
                         [('Hel', 0, 1, 'spoken'), ('lo', 1, 2, 'spoken'), ('there.', 2, 3, 'spoken')])
        self.assertEqual([(e.sample, e.stop) for e in events],
                         [(round(score.q2s(0) * 44100), round(score.q2s(1) * 44100)),
                          (round(score.q2s(1) * 44100), round(score.q2s(2) * 44100)),
                          (round(score.q2s(2) * 44100), round(score.q2s(3) * 44100))])
        self.assertTrue(all(e.sample <= e.stop for e in events))
        midi = _rhythmic_track('Soprano', events)
        self.assertIn(b'Hel', midi)
        self.assertIn(b'lo', midi)
        self.assertIn(b'there.', midi)
        self.assertNotIn(b'\x99\x45', midi)
        self.assertFalse(rhythmic_voice.missing(score))

    def test_spoken_syllables_in_a_rhythmic_stem_keep_their_note_onsets_and_gaps(self):
        score = Score({'V': Part('V', 'Soprano', [
            Note(0, .5, None, measure=1, lyric='Hel', unpitched=True, delivery='spoken'),
            Note(.5, .5, None, measure=1),
            Note(1, .5, None, measure=1, lyric='lo', unpitched=True, delivery='spoken'),
        ])}, [(0, 60)], [], 1)
        events = rhythmic_voice.attacks(score, 'V')
        self.assertEqual([(e.lyric, e.sample, e.stop) for e in events],
                         [('Hel', 0, 22050), ('lo', 44100, 66150)])

        def fake_synthesize(items, scratch):
            return [(np.full(4000, .1, dtype=np.float32), rhythmic_voice.SR) for _ in items]

        with tempfile.TemporaryDirectory() as temp:
            wave = Path(temp) / 'spoken.wav'
            with patch('app.score2audio.dialogue.synthesize', side_effect=fake_synthesize):
                rhythmic_voice.write(events, str(wave))
            data, rate = sf.read(wave, dtype='float32')
            self.assertEqual(rate, rhythmic_voice.SR)
            self.assertEqual(len(data), events[-1].stop)
            self.assertTrue(np.any(np.abs(data[events[0].sample:events[0].stop]) > 0))
            self.assertTrue(np.all(data[events[0].stop:events[1].sample] == 0))
            self.assertTrue(np.any(np.abs(data[events[1].sample:events[1].stop]) > 0))
            windows, failures = rhythmic_voice.check(events, wave)
        self.assertEqual(failures, 0)
        self.assertTrue(all(window['onset_delay_ms'] < 1.0 for window in windows))

    def test_handclap_has_its_own_channel_sound_and_is_available_for_selection(self):
        from app.score2audio import audio_selection

        clap = Part('CL', 'Claps', [Note(0, .5, None, unpitched=True, delivery='clap')])
        score = Score({'CL': clap}, [(0, 120)], [], .5)
        self.assertEqual(cli.split_parts(score)[0], [])
        self.assertEqual([lane.id for lane in audio_selection.lanes(score, [], None)], ['CL:1'])
        hit, = rhythmic_voice.attacks(score, 'CL')
        self.assertEqual(hit.delivery, 'clap')
        self.assertIn(b'\x99\x27', _rhythmic_track('Claps', [hit]))
        with tempfile.TemporaryDirectory() as temp:
            wav = Path(temp) / 'claps.wav'
            rhythmic_voice.write([hit], str(wav))
            self.assertEqual(rhythmic_voice.check([hit], wav)[1], 0)

    def test_musescore_roundtrip_checks_unpitched_instrument_notehead_and_timing(self):
        def score(instrument, midi, head, duration, offset=0):
            return ET.fromstring(f"""
                <score-partwise>
                  <part-list><score-part id="P1"><part-name>Claps</part-name>
                    <midi-instrument id="{instrument}"><midi-unpitched>{midi}</midi-unpitched></midi-instrument>
                  </score-part></part-list>
                  <part id="P1"><measure number="5">
                    <attributes><divisions>4</divisions></attributes>
                    <forward><duration>{offset}</duration></forward>
                    <note><unpitched/><duration>{duration}</duration>
                      <instrument id="{instrument}"/><notehead>{head}</notehead>
                    </note>
                  </measure></part>
                </score-partwise>""")

        source = score("Clap", 40, "x", 2)
        self.assertEqual(percussion_roundtrip(source, score("P1-I40", 40, "x", 2)), [])
        combined = percussion_roundtrip(source, score("P1-I38", 38, "normal", 4, offset=2))
        self.assertEqual(len(combined), 1)
        self.assertEqual(combined[0]["part"], "Claps")
        self.assertEqual(combined[0]["only_in_src"], [("1", "0", "1/2", ("40",), "x")])
        self.assertEqual(combined[0]["only_in_rt"], [("1", "1/2", "1", ("38",), "normal")])

    def test_spoken_alignment_uses_json_serializable_sample_positions(self):
        slots = [{'tick': 0}, {'tick': 240}]
        group = {'text': 'ab', 'expected_phones': {'voice': ['a', 'b']},
                 'word_phones': {'voice': ['ab']},
                 'words': [{'slots': slots, 'split_before_phonemes': ['b']}]}
        chunk = SimpleNamespace(
            phonemes=['a', 'b'], audio_float_array=np.zeros(18),
            phoneme_alignments=[
                SimpleNamespace(phoneme=phone, num_samples=np.int64(samples))
                for phone, samples in [('^', 3), ('a', 5), ('b', 7), ('$', 3)]
            ])
        windows = slot_boundaries(group, 'voice', chunk)
        self.assertEqual(json.loads(json.dumps(windows)),
                         [[slots[0], [3, 8]], [slots[1], [8, 15]]])

    def test_attack_keeps_a_written_rest_and_tempo_change(self):
        score = Score({'P4': Part('P4', 'Bass', [
            Note(1.5, .5, None, measure=57, lyric='哈', unpitched=True),
            Note(2, 1, None, measure=57),
            Note(3, 1, None, measure=57, unpitched=True),
        ])}, [(0, 120), (2, 60)], [], 4)
        self.assertEqual(len(rhythmic_voice.missing(score)), 1)
        rhythmic_voice.assign(score, {'P4': {'measures': [57], 'syllable': '哈'}})
        events = rhythmic_voice.attacks(score, 'P4')
        self.assertEqual([(n.sample, n.stop, n.lyric) for n in events],
                         [(33_075, 44_100, '哈'), (88_200, 132_300, '哈')])
        self.assertEqual(score.parts['P4'].voiced(), [])
        build = Path(__file__).resolve().parents[1] / 'runtime' / 'editor' / 'qa'
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as temp:
            wave = Path(temp) / 'rhythmic.wav'
            rhythmic_voice.write(events, str(wave))
            data, _ = sf.read(wave)
            self.assertTrue(np.all(data[44_100:88_200] == 0))
            measured, failures = rhythmic_voice.check(events, wave)
            self.assertEqual(failures, 0)
            self.assertEqual(len(measured), 2)
        track = _rhythmic_track('Bass', events)
        self.assertEqual(track.count(b'\xff\x05\x03' + '哈'.encode()), 2)
        self.assertEqual(track.count(b'\x99\x45'), 2)

    def test_rejects_a_text_mismatch(self):
        score = Score({'P4': Part('P4', 'Bass', [
            Note(0, 1, None, measure=1, lyric='哦', unpitched=True),
        ])}, [(0, 120)], [], 1)
        with self.assertRaisesRegex(ValueError, '无定音记谱'):
            rhythmic_voice.assign(score, {'P4': {'measures': [1], 'syllable': '哈'}})

    def test_verify_requires_the_rhythm_stem_in_the_mix_manifest(self):
        part = Part('P4', 'Bass', [Note(0, 1, 60, measure=1, lyric='我'),
                                   Note(1, 1, None, measure=1, unpitched=True, rhythmic_lyric='哈')])
        score = Score({'P4': part}, [(0, 120)], [(0, 4, 4)], 4)
        events = rhythmic_voice.attacks(score, 'P4')
        build = Path(__file__).resolve().parents[1] / 'runtime' / 'editor' / 'qa'
        build.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=build) as temp, patch.object(cli, 'load_performance', return_value=score):
            root = Path(temp)
            projects, stems = root / 'projects', root / 'stems'
            projects.mkdir()
            stems.mkdir()
            project = ustx.build(part, score, ustx.VoiceCfg('test-singer'), staff=1)
            (projects / 'P4_v0.ustx').write_text(project, encoding='utf-8')
            sf.write(stems / 'P4_v0.wav', np.zeros(44100), 44100)
            (projects / 'P4_rhythmic.json').write_text(rhythmic_voice.project_data(events), encoding='utf-8')
            rhythmic_voice.write(events, str(stems / 'P4_rhythmic.wav'))
            manifest = {'parts': {'P4': {'voices': [{'stem': 'P4_v0.wav'}]}},
                        'rhythmic': {'P4': 'P4_rhythmic.wav'}}
            (root / 'info.json').write_text(json.dumps(manifest), encoding='utf-8')
            self.assertEqual(cli.verification_failures(cli.verify(temp, 'fixture.musicxml')), [])
            del manifest['rhythmic']
            (root / 'info.json').write_text(json.dumps(manifest), encoding='utf-8')
            self.assertEqual(cli.verification_failures(cli.verify(temp, 'fixture.musicxml')), ['P4_rhythmic.wav'])
