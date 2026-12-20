import unittest

from app.score2audio import language
from app.score2audio.divisi import apply_detected_languages
from app.score2audio.score import Note, Part, Score


class CodeSwitchingAnnotationTests(unittest.TestCase):
    def test_split_single_syllable_fragments_rejoined_for_detection(self):
        notes = [
            Note(0, 1, 60, lyric='La', syllabic='single', measure=1),
            Note(1, 1, 62, lyric='Llu', syllabic='single', measure=1),
            Note(4, 2, 64, lyric='via', syllabic='single', measure=1),
            Note(7, 1, 65, lyric='dance!', syllabic='single', measure=1),
        ]
        part = Part('P1', 'Soprano', notes)
        score = Score({'P1': part}, [(0, 120)], [(0, 4, 4)], 8, bars=[0], bar_len=[8],
                      order=[0], play_bars=[0])
        dominant = language.annotate_notes(notes)
        self.assertEqual(dominant, 'en')
        self.assertEqual([n.language for n in notes], ['es', 'es', 'es', 'en'])

        split = apply_detected_languages(score)
        by_lang = {p.lyric_language: p for p in split.parts.values()}
        self.assertIn('es', by_lang)
        self.assertEqual([n.lyric for n in by_lang['es'].notes], ['La', 'Llu', 'via'])

    def test_begin_end_syllables_still_detected_without_rejoin(self):
        notes = [
            Note(0, 1, 60, lyric='La', syllabic='single', measure=1),
            Note(1, 1, 62, lyric='Llu', syllabic='begin', measure=1),
            Note(2, 1, 64, lyric='via', syllabic='end', measure=1),
        ]
        language.annotate_notes(notes)
        self.assertEqual([n.language for n in notes], ['es', 'es', 'es'])

    def test_english_song_keeps_english_and_does_not_merge_unknown_fragments(self):
        notes = [
            Note(0, 1, 60, lyric='Bleib', syllabic='single', measure=1),
            Note(1, 1, 62, lyric='bei', syllabic='single', measure=1),
            Note(2, 1, 64, lyric='uns,', syllabic='single', measure=1),
            Note(3, 1, 65, lyric='denn', syllabic='single', measure=1),
        ]
        dominant = language.annotate_notes(notes)
        self.assertEqual(dominant, 'de')
        self.assertEqual({n.language for n in notes}, {'de'})

    def test_explicit_language_is_never_overridden_by_hint(self):
        notes = [
            Note(0, 1, 60, lyric='Llu', syllabic='single', language='en', measure=1),
            Note(1, 1, 62, lyric='via', syllabic='single', measure=1),
        ]
        language.annotate_notes(notes)
        self.assertEqual(notes[0].language, 'en')


if __name__ == '__main__':
    unittest.main()
