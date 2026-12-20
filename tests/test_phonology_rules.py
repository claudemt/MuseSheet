import json
import unittest

from app.score2audio import phonology


class PhonologyRegressionTests(unittest.TestCase):

    def test_stress_index_regression(self):
        self.assertEqual(phonology.stress_index('Hábilmente', 'es'), 0)
        self.assertEqual(phonology.stress_index('corazón', 'es'), 2)
        self.assertEqual(phonology.stress_index('corazon', 'es'), 1)
        self.assertEqual(phonology.stress_index('amore', 'it'), 1)
        self.assertEqual(phonology.stress_index('belle', 'fr'), 1)

    def test_long_vowel_and_liaison_regression(self):
        self.assertTrue(phonology.has_long_vowel('こう', 'ja'))
        self.assertTrue(phonology.has_long_vowel('see', 'de'))
        self.assertFalse(phonology.has_long_vowel('see', 'en'))
        self.assertTrue(phonology.liaison_candidate('les', 'amours', 'fr'))
        self.assertFalse(phonology.liaison_candidate('les', 'amours', 'en'))

    def test_word_phonology_regression(self):
        profile = phonology.word_phonology('corazón', 'es')
        self.assertEqual(profile['stressed'], 'on')
        self.assertEqual(profile['profile']['stress'], 'penultimate')


class StressRulesTests(unittest.TestCase):
    def _valid_profile(self, word, language):
        profile = phonology.stress_profile(word, language)
        parts = profile['syllables']
        self.assertIsInstance(profile['primary'], int)
        self.assertIsInstance(profile['secondary'], list)
        self.assertIsInstance(profile['rule'], str)
        self.assertTrue(0 <= profile['primary'] < len(parts))
        self.assertTrue(all(0 <= s < len(parts) for s in profile['secondary']))
        return profile

    def test_stress_marks_types_and_range(self):
        for word, language in [('strength', 'en'), ('nation', 'en'), ('corazón', 'es'),
                               ('amore', 'it'), ('bonjour', 'fr'), ('notte', 'it'),
                               ('aurumque', 'la'), ('Abendlied', 'de'), ('せんせい', 'ja')]:
            with self.subTest(word=word, language=language):
                marks = phonology.stress_marks(word, language)
                self.assertIsInstance(marks, list)
                self.assertTrue(marks)
                parts = phonology.syllables(word, language)
                self.assertTrue(all(0 <= m < len(parts) for m in marks))

    def test_spanish_marked_and_unmarked(self):
        marked = self._valid_profile('corazón', 'es')
        self.assertEqual(marked['primary'], 2)
        self.assertEqual(marked['rule'], 'marked-accent')
        plain = self._valid_profile('corazon', 'es')
        self.assertEqual(plain['primary'], 1)
        self.assertEqual(plain['rule'], 'penultimate')

    def test_french_final_stress(self):
        profile = self._valid_profile('beauté', 'fr')
        self.assertEqual(profile['primary'], len(profile['syllables']) - 1)
        self.assertEqual(profile['rule'], 'final')

    def test_italian_penultimate(self):
        profile = self._valid_profile('amore', 'it')
        self.assertEqual(profile['primary'], 1)
        self.assertEqual(profile['rule'], 'penultimate')

    def test_english_suffix_rules(self):
        nation = self._valid_profile('nation', 'en')
        self.assertEqual(nation['rule'], 'suffix:tion')
        self.assertEqual(nation['primary'], 0)
        happy = self._valid_profile('happiness', 'en')
        self.assertIn(happy['rule'], ('en-lexical-heuristic',))
        beautiful = self._valid_profile('beautiful', 'en')
        self.assertTrue(0 <= beautiful['primary'] < len(beautiful['syllables']))

    def test_latin_penultimate_or_antepenultimate(self):
        aurum = self._valid_profile('aurumque', 'la')
        self.assertIn(aurum['rule'], ('penultimate-long', 'antepenultimate'))
        domine = self._valid_profile('domine', 'la')
        self.assertEqual(domine['rule'], 'antepenultimate')

    def test_german_initial_and_weak_prefix(self):
        lied = self._valid_profile('Abendlied', 'de')
        self.assertEqual(lied['primary'], 0)
        self.assertEqual(lied['rule'], 'initial')
        geliebt = self._valid_profile('geliebt', 'de')
        self.assertEqual(geliebt['rule'], 'weak-prefix')
        self.assertEqual(geliebt['primary'], 1)


class VowelLengthTests(unittest.TestCase):
    def test_japanese_long_vowels(self):
        self.assertEqual(phonology.long_vowel_positions('せんせい', 'ja'), [0])
        self.assertEqual(phonology.long_vowel_positions('コーヒー', 'ja'), [0])
        self.assertEqual(phonology.long_vowel_positions('きょう', 'ja'), [0])
        self.assertTrue(phonology.has_long_vowel('がっこう', 'ja'))

    def test_german_long_vowels(self):
        self.assertEqual(phonology.long_vowel_positions('see', 'de'), [0])
        self.assertEqual(phonology.long_vowel_positions('liebe', 'de'), [0])

    def test_english_not_default_long(self):
        self.assertEqual(phonology.long_vowel_positions('see', 'en'), [])

    def test_italian_double_consonant_not_long_vowel(self):
        self.assertEqual(phonology.long_vowel_positions('notte', 'it'), [])

    def test_has_long_vowel_reuses_positions(self):
        self.assertEqual(phonology.has_long_vowel('see', 'de'),
                         bool(phonology.long_vowel_positions('see', 'de')))
        self.assertEqual(phonology.has_long_vowel('see', 'en'),
                         bool(phonology.long_vowel_positions('see', 'en')))


class ConsonantClusterTests(unittest.TestCase):
    def test_english_onset_clusters(self):
        self.assertEqual(phonology.initial_consonant_cluster('strength', 'en'), 'str')
        self.assertEqual(phonology.initial_consonant_cluster('spring', 'en'), 'spr')
        self.assertTrue(phonology.has_consonant_cluster('strength', 'en'))
        self.assertTrue(phonology.has_consonant_cluster('spring', 'en'))

    def test_digraphs_not_clusters(self):
        self.assertEqual(phonology.initial_consonant_cluster('thick', 'en'), 'th')
        self.assertFalse(phonology.has_consonant_cluster('thick', 'en'))
        self.assertEqual(phonology.initial_consonant_cluster('lluvia', 'es'), 'll')
        self.assertFalse(phonology.has_consonant_cluster('lluvia', 'es'))

    def test_medial_cluster_recognized(self):
        self.assertTrue(phonology.has_consonant_cluster('events', 'en'))

    def test_double_consonants(self):
        notte = phonology.double_consonants('notte', 'it')
        self.assertEqual(notte, [(0, 't')])
        bella = phonology.double_consonants('bella', 'it')
        self.assertEqual(bella, [(0, 'l')])
        self.assertEqual(phonology.double_consonants('perro', 'es'), [])
        self.assertEqual(phonology.double_consonants('lluvia', 'es'), [])
        self.assertEqual(phonology.double_consonants('domine', 'la'), [])

    def test_double_consonant_entries_are_valid(self):
        for word, language in [('notte', 'it'), ('bella', 'it'), ('Straße', 'de')]:
            with self.subTest(word=word):
                parts = phonology.syllables(word, language)
                for index, letter in phonology.double_consonants(word, language):
                    self.assertTrue(0 <= index < len(parts))
                    self.assertIsInstance(letter, str)


class MoraCountTests(unittest.TestCase):
    def test_japanese_mora(self):
        self.assertEqual(phonology.mora_count('がっこう', 'ja'), 4)
        self.assertEqual(phonology.mora_count('きょう', 'ja'), 2)
        self.assertEqual(phonology.mora_count('コーヒー', 'ja'), 4)

    def test_other_languages_fallback_to_syllables(self):
        self.assertEqual(phonology.mora_count('spring', 'en'), 1)
        self.assertEqual(phonology.mora_count('amore', 'it'), 3)
        self.assertEqual(phonology.mora_count('corazón', 'es'), 3)


class LiaisonAndElisionTests(unittest.TestCase):
    def test_liaison_candidate_preserved(self):
        self.assertTrue(phonology.liaison_candidate('les', 'amours', 'fr'))
        self.assertFalse(phonology.liaison_candidate('les', 'amours', 'en'))
        self.assertFalse(phonology.liaison_candidate('vous', 'parlez', 'fr'))

    def test_liaison_target_mapping(self):
        self.assertEqual(phonology.liaison_target('les', 'amours', 'fr'), 'z')
        self.assertEqual(phonology.liaison_target('un', 'ami', 'fr'), 'n')
        self.assertEqual(phonology.liaison_target('petit', 'ami', 'fr'), 't')
        self.assertIsNone(phonology.liaison_target('les', 'amours', 'en'))

    def test_elision_candidate(self):
        self.assertTrue(phonology.elision_candidate('que', 'il', 'fr'))
        self.assertTrue(phonology.elision_candidate('je', 'ai', 'fr'))
        self.assertFalse(phonology.elision_candidate('le', 'chat', 'fr'))
        self.assertFalse(phonology.elision_candidate('que', 'il', 'en'))


class ErhuaAndNeutralToneTests(unittest.TestCase):
    def test_chinese_erhua(self):
        forms = phonology.erhua_forms('花儿')
        self.assertEqual(forms['base'], '花')
        self.assertEqual(forms['split_form'], '花 儿')
        hutong = phonology.erhua_forms('胡同儿')
        self.assertEqual(hutong['base'], '胡同')

    def test_pinyin_erhua_roundtrip(self):
        forms = phonology.erhua_forms('huar')
        self.assertEqual(forms['base'], 'hua')
        self.assertEqual(forms['r_form'], 'huar')
        self.assertEqual(forms['split_form'], 'hua er')

    def test_neutral_tone_particles(self):
        self.assertEqual(phonology.neutral_tone_candidates('好了'), ['了'])
        self.assertEqual(phonology.neutral_tone_candidates('慢慢的'), ['的'])
        self.assertTrue(phonology.is_neutral_tone_syllable('的'))
        self.assertTrue(phonology.is_neutral_tone_syllable('了', context='好了'))
        self.assertFalse(phonology.is_neutral_tone_syllable('花'))

    def test_empty_and_whitespace_inputs(self):
        self.assertEqual(phonology.erhua_forms('')['rule'], 'empty')
        self.assertEqual(phonology.neutral_tone_candidates(''), [])
        self.assertEqual(phonology.long_vowel_positions('', 'en'), [])
        self.assertEqual(phonology.mora_count('', 'en'), 1)


class ProsodyHintsTests(unittest.TestCase):
    def test_hints_structure_and_json_friendly(self):
        hints = phonology.prosody_hints('corazón', 'es', next_word='lluvia')
        for key in ('language', 'syllables', 'mora_count', 'stress_profile',
                    'long_vowel_positions', 'initial_cluster', 'has_consonant_cluster',
                    'double_consonants', 'erhua', 'neutral_tone', 'liaison'):
            self.assertIn(key, hints)
        self.assertIn('candidate', hints['liaison'])
        self.assertIn('target', hints['liaison'])
        self.assertIn('elision', hints['liaison'])
        json.dumps(hints, ensure_ascii=False)

    def test_hints_without_next_word(self):
        hints = phonology.prosody_hints('amore', 'it')
        self.assertNotIn('liaison', hints)
        self.assertEqual(hints['neutral_tone'], [])

    def test_hints_consistency_with_individual_functions(self):
        hints = phonology.prosody_hints('notte', 'it')
        self.assertEqual(hints['syllables'], phonology.syllables('notte', 'it'))
        self.assertEqual(hints['mora_count'], phonology.mora_count('notte', 'it'))
        self.assertEqual(hints['double_consonants'],
                         phonology.double_consonants('notte', 'it'))
        self.assertEqual(hints['long_vowel_positions'],
                         phonology.long_vowel_positions('notte', 'it'))

    def test_chinese_hints_collect_erhua_and_neutral(self):
        hints = phonology.prosody_hints('慢慢的', 'zh')
        self.assertEqual(hints['neutral_tone'], ['的'])
        self.assertIsNotNone(hints['erhua'])


if __name__ == '__main__':
    unittest.main()
