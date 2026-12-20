import tempfile
import unittest
from pathlib import Path

from app.score2audio import cli, ustx, vocal_style
from app.score2audio.score import Note, Part, Score


def simple_score(part):
    return Score({part.pid: part}, [(0, 120)], [(0, 4, 4)], 4, bars=[0], bar_len=[4],
                 order=[0], play_bars=[0])


def default_opts():
    return cli._vocal_options({}, {})


class RoleProfileResolutionTests(unittest.TestCase):

    def test_default_matches_legacy_formula_for_every_role_and_index(self):
        opts = default_opts()
        for role in vocal_style.ROLES:
            for k in range(4):
                result = vocal_style.resolve_voice_vocal(role, k, opts)
                expected_scale = opts['vibrato_scale'] * (1.0 + 0.07 * (k - 1))
                self.assertAlmostEqual(result['vibrato_scale'], expected_scale, places=6)
                self.assertEqual(result['vibrato_period'],
                                 opts['vibrato_periods'][k % len(opts['vibrato_periods'])])
                self.assertEqual(result['tension'], opts['tension'])
                self.assertEqual(result['role'], role)

    def test_default_without_profiles_matches_inline_cli_values(self):
        opts = default_opts()
        for k in range(3):
            result = vocal_style.resolve_voice_vocal('soprano', k, opts)
            self.assertAlmostEqual(
                result['vibrato_scale'],
                opts['vibrato_scale'] * (1.0 + 0.07 * (k - 1)), places=6)
            self.assertEqual(result['vibrato_period'],
                             opts['vibrato_periods'][k % len(opts['vibrato_periods'])])

    def test_role_profile_overrides_multiple_period_and_tension(self):
        opts = default_opts()
        profiles = {
            'soprano': {'vibrato_multiplier': 1.05, 'tension_offset': 0.05,
                        'vibrato_period_preference': 160.0},
        }
        result = vocal_style.resolve_voice_vocal('soprano', 2, opts, profiles)
        expected_scale = opts['vibrato_scale'] * (1.0 + 0.07 * (2 - 1)) * 1.05
        self.assertAlmostEqual(result['vibrato_scale'], expected_scale, places=6)
        self.assertEqual(result['vibrato_period'], 160.0)
        self.assertAlmostEqual(result['tension'], opts['tension'] + 0.05, places=6)

    def test_nested_role_profiles_mapping_accepted(self):
        opts = default_opts()
        nested = {'role_profiles': {'bass': {'tension_offset': -0.1}}}
        result = vocal_style.resolve_voice_vocal('bass', 0, opts, nested)
        self.assertAlmostEqual(result['tension'], opts['tension'] - 0.1, places=6)

    def test_aliases_and_case_normalized(self):
        opts = default_opts()
        profiles = {'sop': {'tension_offset': 0.1}, 'tenor': {'tension_offset': 0.2}}
        self.assertEqual(
            vocal_style.resolve_voice_vocal('Sop', 0, opts, profiles)['role'], 'soprano')
        self.assertAlmostEqual(
            vocal_style.resolve_voice_vocal('TENOR', 0, opts, profiles)['tension'],
            opts['tension'] + 0.2, places=6)

    def test_invalid_profile_values_fall_back_to_neutral(self):
        opts = default_opts()
        profiles = {
            'alto': {'vibrato_multiplier': 'abc', 'tension_offset': None,
                     'vibrato_period_preference': -5},
            'tenor': {'vibrato_multiplier': -3, 'tension_offset': 'nan',
                      'vibrato_period_preference': 0},
        }
        alto = vocal_style.resolve_voice_vocal('alto', 1, opts, profiles)
        self.assertAlmostEqual(alto['vibrato_scale'],
                               opts['vibrato_scale'] * (1.0 + 0.07 * (1 - 1)), places=6)
        self.assertEqual(alto['tension'], opts['tension'])
        self.assertEqual(alto['vibrato_period'],
                         opts['vibrato_periods'][1 % len(opts['vibrato_periods'])])
        tenor = vocal_style.resolve_voice_vocal('tenor', 0, opts, profiles)
        self.assertEqual(tenor['tension'], opts['tension'])
        self.assertEqual(tenor['vibrato_scale'], 0.0)

    def test_non_dict_profiles_and_unknown_role_are_neutral(self):
        opts = default_opts()
        result = vocal_style.resolve_voice_vocal('treble', 0, opts, 'not-a-dict')
        self.assertAlmostEqual(
            result['vibrato_scale'],
            opts['vibrato_scale'] * (1.0 + 0.07 * (0 - 1)), places=6)
        self.assertEqual(result['tension'], opts['tension'])
        self.assertEqual(result['vibrato_period'], opts['vibrato_periods'][0])

    def test_tension_adds_global_and_offset(self):
        opts = default_opts()
        opts['tension'] = 0.2
        result = vocal_style.resolve_voice_vocal('baritone', 3, opts,
                                                 {'baritone': {'tension_offset': 0.05}})
        self.assertAlmostEqual(result['tension'], 0.25, places=6)

    def test_invalid_periods_fall_back_to_default_rotation(self):
        opts = {'vibrato_scale': 1.0, 'vibrato_periods': [], 'tension': 0.0}
        result = vocal_style.resolve_voice_vocal('bass', 1, opts)
        self.assertEqual(result['vibrato_period'], 172.0)


class EnsembleBalanceTests(unittest.TestCase):

    def _info(self, pid, name, role, singer, color, intervals):
        return {pid: {'role': role, 'name': name, 'singer': singer,
                      'color': color, 'intervals': intervals}}

    def test_overlap_same_singer_color_role_warns(self):
        info = {}
        info.update(self._info('P1', 'Soprano I', 'soprano', 'Chiaki', 'Blue',
                               [(0.0, 4.0)]))
        info.update(self._info('P2', 'Soprano II', 'soprano', 'Chiaki', 'Blue',
                               [(2.0, 6.0)]))
        warnings = vocal_style.ensemble_balance_warnings(info)
        self.assertEqual(len(warnings), 1)
        self.assertIn('P1', warnings[0])
        self.assertIn('P2', warnings[0])
        self.assertIn('Chiaki', warnings[0])
        self.assertIn('2.00', warnings[0])

    def test_no_overlap_does_not_warn(self):
        info = {}
        info.update(self._info('P1', 'Soprano I', 'soprano', 'Chiaki', 'Blue',
                               [(0.0, 2.0)]))
        info.update(self._info('P2', 'Soprano II', 'soprano', 'Chiaki', 'Blue',
                               [(2.0, 4.0)]))
        self.assertEqual(vocal_style.ensemble_balance_warnings(info), [])

    def test_different_color_or_singer_does_not_warn(self):
        for pid, role, singer, color in (
                ('P2', 'soprano', 'Chiaki', 'Red'),
                ('P2', 'soprano', 'OtherBank', 'Blue')):
            info = self._info('P1', 'S1', 'soprano', 'Chiaki', 'Blue', [(0.0, 4.0)])
            info.update(self._info(pid, 'S2', role, singer, color, [(1.0, 3.0)]))
            self.assertEqual(vocal_style.ensemble_balance_warnings(info), [])

    def test_different_role_does_not_compare(self):
        info = self._info('P1', 'Soprano', 'soprano', 'Chiaki', 'Blue', [(0.0, 4.0)])
        info.update(self._info('P2', 'Tenor', 'tenor', 'Chiaki', 'Blue', [(1.0, 3.0)]))
        self.assertEqual(vocal_style.ensemble_balance_warnings(info), [])

    def test_empty_singer_skipped(self):
        info = self._info('P1', 'S1', 'soprano', '', 'Blue', [(0.0, 4.0)])
        info.update(self._info('P2', 'S2', 'soprano', 'Chiaki', 'Blue', [(1.0, 3.0)]))
        self.assertEqual(vocal_style.ensemble_balance_warnings(info), [])

    def test_threshold_seconds_gap_tolerance(self):
        info = self._info('P1', 'S1', 'soprano', 'Chiaki', 'Blue', [(0.0, 2.1)])
        info.update(self._info('P2', 'S2', 'soprano', 'Chiaki', 'Blue', [(2.0, 4.0)]))
        self.assertEqual(vocal_style.ensemble_balance_warnings(info, threshold_seconds=0.5), [])
        self.assertEqual(len(vocal_style.ensemble_balance_warnings(info, threshold_seconds=0.0)), 1)

    def test_roles_map_backfills_missing_role(self):
        info = self._info('P1', 'S1', '', 'Chiaki', 'Blue', [(0.0, 4.0)])
        info.update(self._info('P2', 'S2', '', 'Chiaki', 'Blue', [(1.0, 3.0)]))
        warnings = vocal_style.ensemble_balance_warnings(
            info, roles={'P1': 'soprano', 'P2': 'soprano'})
        self.assertEqual(len(warnings), 1)

    def test_extract_part_intervals_skips_rests(self):
        part = Part('P1', 'Soprano', [
            Note(0, 2, 60, lyric='ah', measure=1),
            Note(2, 1, None, lyric='', measure=1),
            Note(3, 1, 62, lyric='oh', measure=1),
        ])
        self.assertEqual(vocal_style.extract_part_intervals(part),
                         [(0.0, 2.0), (3.0, 4.0)])
        self.assertEqual(vocal_style.extract_part_intervals(None), [])


class VocalSettingsAndBenchmarkTests(unittest.TestCase):

    def test_complete_vocal_settings_fills_missing_keeps_existing(self):
        opts = default_opts()
        opts['tension'] = 0.3
        opts['hum'] = True
        existing = {'vibrato_period': 168.0, 'breathiness': 5.0}
        completed = vocal_style.complete_vocal_settings(
            existing, opts, {'voice_color': 2})
        self.assertEqual(completed['tension'], 0.3)
        self.assertTrue(completed['hum'])
        self.assertTrue(completed['breath'])
        self.assertEqual(completed['voice_color'], 2)
        self.assertEqual(completed['vibrato_period'], 168.0)
        self.assertEqual(completed['breathiness'], 5.0)
        self.assertNotIn('tension', existing)

    def test_complete_vocal_settings_without_opts(self):
        completed = vocal_style.complete_vocal_settings({}, {})
        self.assertEqual(completed['tension'], 0.0)
        self.assertFalse(completed['hum'])
        self.assertFalse(completed['breath'])

    def test_valid_record_passes_validation(self):
        record = vocal_style.build_benchmark_record(
            'Abendlied', {'vibrato_scale': 1.0}, verdict='通过',
            artifacts=[], notes='长音稳定', singer='Chiaki', language='de')
        self.assertEqual(vocal_style.validate_benchmark_record(record), [])

    def test_missing_fields_reported(self):
        errors = vocal_style.validate_benchmark_record({})
        for key in vocal_style.REQUIRED_BENCHMARK_FIELDS:
            self.assertTrue(any(key in e for e in errors), key)

    def test_invalid_verdict_and_types_reported(self):
        bad = {
            'song': 'Song', 'singer': '', 'language': '',
            'vocal_settings': [], 'verdict': '不错', 'artifacts': '爆音',
        }
        errors = vocal_style.validate_benchmark_record(bad)
        self.assertTrue(any('verdict 非法' in e for e in errors))
        self.assertTrue(any('artifacts' for e in errors))
        self.assertTrue(any('vocal_settings' for e in errors))
        ok = vocal_style.build_benchmark_record('Song', {})
        self.assertEqual(vocal_style.validate_benchmark_record(ok), [])

    def test_save_and_load_benchmark_record_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'benchmarks.yaml'
            record = vocal_style.build_benchmark_record(
                'Lluvia', {'breathiness': 2.0}, verdict='降级',
                artifacts=['快音节咬字偏糊'], singer='Chiaki', language='es')
            vocal_style.save_benchmark_record(str(path), 'Lluvia', record)
            data = vocal_style.load_benchmarks(str(path))
            self.assertEqual(data['records']['Lluvia']['verdict'], '降级')
            self.assertEqual(data['records']['Lluvia']['artifacts'], ['快音节咬字偏糊'])

    def test_save_without_path_does_not_write(self):
        record = vocal_style.build_benchmark_record('Song', {})
        self.assertEqual(vocal_style.save_benchmark_record(None, 'Song', record), record)
        self.assertEqual(vocal_style.load_benchmarks(None), {})

    def test_load_missing_file_returns_empty(self):
        self.assertEqual(vocal_style.load_benchmarks('no-such-file.yaml'), {})
        self.assertEqual(vocal_style.validate_benchmark_record('not-a-dict'), ['基准记录不是 dict'])


class LegacyRegressionTests(unittest.TestCase):

    def test_vocal_options_defaults_unchanged(self):
        opts = default_opts()
        self.assertEqual(opts['vibrato_scale'], 1.0)
        self.assertEqual(opts['vibrato_periods'], [150.0, 172.0, 192.0])
        self.assertEqual(opts['release_gap_scale'], 1.0)
        self.assertEqual(opts['phrase_shape'], True)
        self.assertEqual(opts['tension'], 0.0)
        self.assertFalse(opts['hum'])

    def test_voicecfg_defaults_unchanged(self):
        cfg = ustx.VoiceCfg('test')
        self.assertEqual(cfg.tension, 0.0)
        self.assertEqual(cfg.vibrato_period, 168.0)
        self.assertEqual(cfg.release_gap_scale, 1.0)
        self.assertTrue(cfg.phrase_shape)
        self.assertEqual(cfg.vibrato_min_beats, 3.0)

    def test_short_note_default_keeps_vibrato_off(self):
        part = Part('P1', 'Soprano', [Note(0, 2, 72, lyric='ah', measure=1)])
        data = __import__('yaml').safe_load(
            ustx.build(part, simple_score(part), ustx.VoiceCfg('test'), name='t'))
        note = data['voice_parts'][0]['notes'][0]
        self.assertEqual(note['vibrato']['length'], 0)

    def test_long_note_default_vibrato_profile_unchanged(self):
        part = Part('P1', 'Soprano', [Note(0, 4, 60, lyric='ah', measure=1)])
        data = __import__('yaml').safe_load(
            ustx.build(part, simple_score(part), ustx.VoiceCfg('test'), name='t'))
        note = data['voice_parts'][0]['notes'][0]
        self.assertEqual(note['vibrato']['length'], 72)
        self.assertEqual(note['vibrato']['in'], 35)
        self.assertEqual(note['vibrato']['out'], 25)

    def test_release_gap_scale_default_one_keeps_timing(self):
        notes = [
            Note(0, 1, 60, lyric='Hello.', arts=['breath-mark'], measure=1),
            Note(1, 1, 62, lyric='world', measure=1),
        ]
        part = Part('P1', 'Soprano', notes)
        data = __import__('yaml').safe_load(
            ustx.build(part, simple_score(part),
                        ustx.VoiceCfg('test', phrase_shape=False), name='t'))
        first = data['voice_parts'][0]['notes'][0]
        self.assertEqual(first['duration'], 320)


if __name__ == '__main__':
    unittest.main()
