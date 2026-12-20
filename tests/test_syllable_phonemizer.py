import json
import unittest

from app.score2audio.score import Note, Part
from app.score2audio import syllable_phonemizer as sp


PHONEMIZERS = {
    'en': 'EnWordPhonemizer',
    'es': 'EsWordPhonemizer',
    'zh': 'ZhSyllablePhonemizer',
    'ja': 'JaSyllablePhonemizer',
    'fr': 'FrWordPhonemizer',
}
WORD_LEVEL = {'EnWordPhonemizer', 'EsWordPhonemizer', 'FrWordPhonemizer'}


def resolver(code):
    return PHONEMIZERS.get(code)


def word_level(phonemizer):
    return phonemizer in WORD_LEVEL


def make_note(lyric, on=0.0, *, language='', syllabic='single', measure=1,
              grace=False, tie_start=False, tie_stop=False, humming=False,
              staff=1, voice=1, midi=60, dur=1.0):
    return Note(on=on, dur=dur, midi=midi, staff=staff, voice=voice, measure=measure,
                lyric=lyric, syllabic=syllabic, language=language, grace=grace,
                tie_start=tie_start, tie_stop=tie_stop, humming=humming)


def _has(diagnostics, tag):
    return any(tag in d for d in diagnostics)


class SplitWordByLanguageTests(unittest.TestCase):

    def test_empty_word_and_rest_notes_are_skipped(self):
        notes = [make_note('', on=0.0), make_note('', on=1.0)]
        notes[0].midi = None
        seg = sp.split_word_by_language(notes, default_language='en',
                                         language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(seg.segments, [])
        self.assertTrue(seg.mixed is False)
        self.assertTrue(_has(seg.diagnostics, 'empty-word'))

    def test_single_syllable_forms_one_segment(self):
        notes = [make_note('amen', on=0.0, language='en')]
        seg = sp.split_word_by_language(notes, language_resolver=resolver,
                                        is_word_level=word_level)
        self.assertEqual(len(seg.segments), 1)
        self.assertEqual(seg.segments[0].language, 'en')
        self.assertEqual(seg.segments[0].syllables, ['amen'])
        self.assertFalse(seg.mixed)

    def test_same_language_multi_syllable_word_uses_word_level(self):
        notes = [make_note('Beau', on=0.0, language='en'),
                 make_note('ty', on=1.0, language='en')]
        seg = sp.split_word_by_language(notes, word_text='Beauty',
                                        language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(len(seg.segments), 1)
        self.assertEqual(seg.segments[0].strategy, 'word-level')
        self.assertTrue(seg.segments[0].word_level)
        self.assertEqual(''.join(seg.segments[0].syllables), 'Beauty')

    def test_two_language_mixed_word_split_in_order(self):
        notes = [make_note('mu', on=0.0, language='en'),
                 make_note('sic', on=1.0, language='ja')]
        seg = sp.split_word_by_language(notes, word_text='music',
                                        language_resolver=resolver, is_word_level=word_level)
        self.assertTrue(seg.mixed)
        self.assertEqual([s.language for s in seg.segments], ['en', 'ja'])
        self.assertEqual([s.syllables for s in seg.segments], [['mu'], ['sic']])
        self.assertEqual(''.join(s.lyric for s in seg.syllables), 'music')
        self.assertTrue(_has(seg.diagnostics, 'mixed-language-word'))

    def test_three_language_word_split_into_three_segments(self):
        notes = [make_note('a', on=0.0, language='zh'),
                 make_note('b', on=1.0, language='en'),
                 make_note('c', on=2.0, language='ja')]
        seg = sp.split_word_by_language(notes, language_resolver=resolver,
                                        is_word_level=word_level)
        self.assertEqual([s.language for s in seg.segments], ['zh', 'en', 'ja'])
        self.assertTrue(_has(seg.diagnostics, 'multi-language-word'))

    def test_registered_pronunciation_keeps_whole_word(self):
        notes = [make_note('mu', on=0.0, language='en'),
                 make_note('sic', on=1.0, language='ja')]
        seg = sp.split_word_by_language(
            notes, word_text='music',
            pronunciations={'music': ['m', 'y', 'z', 'k']},
            language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(len(seg.segments), 1)
        self.assertEqual(seg.segments[0].strategy, 'registered-whole')
        self.assertEqual(len(seg.segments[0].notes), 2)
        self.assertTrue(seg.mixed)

    def test_unresolved_language_falls_back_to_part_default(self):
        notes = [make_note('la', on=0.0, language='')]
        seg = sp.split_word_by_language(notes, default_language='en',
                                        language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(seg.segments[0].language, 'en')
        self.assertIn('unresolved-language', seg.syllables[0].flags)

    def test_non_word_level_phonemizer_uses_syllable_strategy(self):
        notes = [make_note('春', on=0.0, language='zh'),
                 make_note('色', on=1.0, language='zh')]
        seg = sp.split_word_by_language(notes, language_resolver=resolver,
                                        is_word_level=word_level)
        self.assertEqual(seg.segments[0].strategy, 'syllable-level')
        self.assertFalse(seg.segments[0].word_level)

    def test_grace_note_attached_to_next_attack(self):
        grace = make_note('re', on=-0.5, grace=True, language='zh')
        attack = make_note('mi', on=0.0, language='zh')
        seg = sp.split_word_by_language([grace, attack], language_resolver=resolver,
                                       is_word_level=word_level)
        self.assertEqual(len(seg.syllables), 1)
        self.assertEqual(seg.syllables[0].attached, [grace])
        self.assertIn('grace-attached', seg.syllables[0].flags)
        self.assertIn(id(grace), [id(n) for n in seg.segments[0].notes])

    def test_tie_continuation_merges_into_previous_syllable(self):
        head = make_note('ma', on=0.0, tie_start=True, language='en')
        continuation = make_note('-', on=1.0, tie_stop=True, language='en')
        seg = sp.split_word_by_language([head, continuation], language_resolver=resolver,
                                       is_word_level=word_level)
        self.assertEqual(len(seg.syllables), 1)
        self.assertEqual(seg.syllables[0].attached, [continuation])

    def test_word_level_segment_in_mixed_word_flagged_cross_lingual(self):
        notes = [make_note('Wa', on=0.0, language='en'),
                 make_note('ter', on=1.0, language='ja')]
        seg = sp.split_word_by_language(notes, language_resolver=resolver,
                                       is_word_level=word_level)
        en_seg, ja_seg = seg.segments
        self.assertEqual(en_seg.strategy, 'cross-lingual-fallback')
        self.assertTrue(any('cross-lingual-fallback' in d for d in en_seg.diagnostics))
        self.assertEqual(ja_seg.strategy, 'syllable-level')

    def test_grouped_pronunciation_registration_hits(self):
        notes = [make_note('Bon', on=0.0, language='fr'),
                 make_note('jour', on=1.0, language='fr')]
        seg = sp.split_word_by_language(
            notes, word_text='Bonjour',
            pronunciations={'fr': {'bonjour': ['b', 'ɔ̃', 'ʒ', 'u', 'ʁ']}},
            language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(seg.segments[0].strategy, 'registered-whole')

    def test_missing_phonemizer_mapping_reports_diagnostic(self):
        notes = [make_note('а', on=0.0, language='ru')]
        seg = sp.split_word_by_language(notes, language_resolver=resolver,
                                       is_word_level=word_level)
        self.assertEqual(seg.segments[0].phonemizer, '')
        self.assertTrue(any('no-phonemizer' in d for d in seg.segments[0].diagnostics))


class PlanPartTests(unittest.TestCase):

    def _part(self):
        notes = [
            make_note('mu', on=0.0, language='en', syllabic='begin'),
            make_note('sic', on=1.0, language='ja', syllabic='end'),
            make_note('dance', on=2.0, language='en'),
        ]
        return Part('P1', 'Soprano', notes, lyric_language='en')

    def test_summary_counts_and_segment_map(self):
        part = self._part()
        report = sp.plan_part_syllable_languages(
            part, language_resolver=resolver, is_word_level=word_level)
        summary = report.summary
        self.assertEqual(summary['words'], 2)
        self.assertEqual(summary['mixed_words'], 1)
        self.assertEqual(summary['segments'], 3)
        self.assertEqual(summary['registered'], 0)

        mapping = sp.segment_map(report)
        first, second, third = part.notes
        self.assertEqual(mapping[id(first)]['language'], 'en')
        self.assertEqual(mapping[id(second)]['language'], 'ja')
        self.assertEqual(mapping[id(third)]['language'], 'en')
        self.assertEqual(mapping[id(first)]['word'], 'music')

    def test_report_is_json_friendly(self):
        report = sp.plan_part_syllable_languages(
            self._part(), language_resolver=resolver, is_word_level=word_level)
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        restored = json.loads(payload)
        self.assertEqual(restored['summary']['words'], 2)
        self.assertEqual(restored['plans'][0]['segments'][0]['language'], 'en')

    def test_plan_part_falls_back_to_part_language_for_unresolved(self):
        notes = [make_note('lu', on=0.0, language=''),
                 make_note('lu', on=1.0, language='')]
        part = Part('P2', 'Alto', notes, lyric_language='zh')
        report = sp.plan_part_syllable_languages(
            part, language_resolver=resolver, is_word_level=word_level)
        self.assertEqual(report.summary['unresolved'], 2)
        self.assertTrue(all(s.language == 'zh' for p in report.plans for s in p.segments))


if __name__ == '__main__':
    unittest.main()
