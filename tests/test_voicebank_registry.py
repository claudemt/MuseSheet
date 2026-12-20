from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml

from app.score2audio import voicebanks

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config'
CATALOG = CONFIG / 'voicebanks.yaml'
CONFIG_YAML = CONFIG / 'config.yaml'
CONFIG_EXAMPLE = CONFIG / 'config.example.yaml'

LEGACY_SINGERS = {
    'Alemon', 'ning2_guang1', 'wen1_di2', 'xiao1', 'bai2_zhu2',
    'di2_lu2_ke4', 'zhong1_li2', 'na4_wei2_lai2_te4', 'jiu3_tiao2_sha1_luo2',
}

TRAINED_LANGS = ['en', 'ja', 'es', 'fr', 'de', 'it', 'ko', 'pt', 'ru']
ROLES = ['soprano', 'alto', 'tenor', 'baritone', 'bass']


class _DuplicateKeyLoader(yaml.SafeLoader):
    pass


def _no_dup_constructor(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f'YAML 存在重复键：{key!r}')
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_DuplicateKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_dup_constructor)


def load_yaml(path: Path) -> dict:
    return yaml.load(path.read_text(encoding='utf-8'), Loader=_DuplicateKeyLoader)


class VoicebankRegistryTests(unittest.TestCase):
    def test_catalog_has_eleven_banks_and_complete_fields(self):
        catalog = voicebanks.banks(CATALOG)
        self.assertEqual(len(catalog), 11)

        for name, entry in catalog.items():
            with self.subTest(bank=name):
                self.assertIsInstance(entry.get('languages'), list)
                self.assertTrue(entry['languages'])
                self.assertIsInstance(entry.get('roles'), list)
                self.assertTrue(entry['roles'])
                self.assertTrue(
                    entry.get('trained_languages') or entry.get('experimental_languages')
                    or entry.get('untrained_languages'),
                    f'{name} 缺少 trained/experimental/untrained_languages 登记')
                self.assertFalse(entry.get('redistributable'))
                self.assertIn(entry.get('release_policy'), ('link_only', 'local_only'))
                self.assertTrue(str(entry.get('credit', '')).strip())
                self.assertTrue(str(entry.get('license', '')).strip())
                self.assertTrue(str(entry.get('notes', '')).strip())

                bounds = entry.get('recommended_range_midi')
                self.assertIsInstance(bounds, (list, tuple))
                self.assertEqual(len(bounds), 2)
                self.assertIsInstance(bounds[0], int)
                self.assertIsInstance(bounds[1], int)
                self.assertLess(bounds[0], bounds[1])

    def test_config_files_parse_without_duplicate_or_empty_fields(self):
        for path in (CATALOG, CONFIG_YAML, CONFIG_EXAMPLE):
            with self.subTest(file=path.name):
                data = load_yaml(path)
                self.assertIsInstance(data, dict)
                self.assertTrue(data)

        local = load_yaml(CONFIG_YAML)
        example = load_yaml(CONFIG_EXAMPLE)
        for data in (local, example):
            self.assertIn('voices', data)
            self.assertIn('voices_by_language', data)
            self.assertEqual(set(data['voices']), set(ROLES))

    def test_chiaki_registered_in_both_configs(self):
        local = load_yaml(CONFIG_YAML)
        example = load_yaml(CONFIG_EXAMPLE)
        self.assertIn('Chiaki', local['singers'])
        self.assertIn('Chiaki', example['singers'])

    def test_voices_by_language_covers_trained_languages_with_role_presets(self):
        for path in (CONFIG_YAML, CONFIG_EXAMPLE):
            with self.subTest(file=path.name):
                data = load_yaml(path)
                plans = data['voices_by_language']
                for lang in TRAINED_LANGS:
                    self.assertIn(lang, plans)
                    self.assertEqual(set(plans[lang]), set(ROLES))
                    for role in ROLES:
                        plan = plans[lang][role]
                        self.assertEqual(len(plan), 1)
                        spec = plan[0]
                        self.assertEqual(len(spec), 6)
                        singer, detune, formant, delay, gen, gain = spec
                        self.assertEqual(singer, 'Chiaki')
                        for value in (detune, formant, delay, gen, gain):
                            self.assertIsInstance(value, (int, float))
                        preset = voicebanks.ROLE_PRESETS[role]
                        self.assertEqual((detune, formant, delay, gen, gain), preset)

    def test_legacy_chinese_voices_and_singers_preserved(self):
        local = load_yaml(CONFIG_YAML)
        for singer in LEGACY_SINGERS:
            self.assertIn(singer, local['singers'])
        for role in ROLES:
            plan = local['voices'][role]
            self.assertTrue(plan)
            for spec in plan:
                self.assertIn(spec[0], LEGACY_SINGERS)

    def test_resolve_default_prefers_chiaki_for_trained_languages(self):
        for lang in TRAINED_LANGS:
            for role in ROLES:
                with self.subTest(lang=lang, role=role):
                    plan, chosen, warnings = voicebanks.resolve_default(
                        lang, role, CATALOG, check_installed=False)
                    self.assertEqual(chosen, 'Chiaki')
                    self.assertEqual(plan[0][0], 'Chiaki')
                    self.assertTrue(any('link_only' in item for item in warnings))

    def test_resolve_default_warns_for_untrained_latin_and_has_no_cantonese_bank(self):
        for role in ROLES:
            with self.subTest(role=role):
                plan, chosen, warnings = voicebanks.resolve_default(
                    'la', role, CATALOG, check_installed=False)
                self.assertEqual(chosen, 'Chiaki')
                self.assertTrue(any('非训练/实验性支持' in item for item in warnings))

        for role in ROLES:
            with self.subTest(role=role):
                plan, chosen, warnings = voicebanks.resolve_default(
                    'yue', role, CATALOG, check_installed=False)
                self.assertIsNone(plan)
                self.assertEqual(chosen, '')
                self.assertTrue(warnings)

    def test_custom_catalog_loads_and_resolves(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog = Path(directory) / 'banks.yaml'
            catalog.write_text('''version: 1
banks:
  Multi:
    languages: [es, en]
    trained_languages: [es]
    untrained_languages: [en]
    roles: [soprano]
    status: verified
    preferred_default: true
    redistributable: false
    release_policy: link_only
    recommended_range_midi: [60, 72]
    credit: "Voicebank: Multi"
    license: 未附授权文件，条款未核实
    notes: 自定义测试 catalog。
''', encoding='utf-8')
            banks = voicebanks.banks(catalog)
            self.assertEqual(list(banks), ['Multi'])
            self.assertTrue(voicebanks.supports(banks['Multi'], 'es-ES'))

            plan, chosen, warnings = voicebanks.resolve_default(
                'es', 'soprano', catalog, check_installed=False)
            self.assertEqual(chosen, 'Multi')
            self.assertEqual(plan[0][0], 'Multi')
            self.assertTrue(any('link_only' in item for item in warnings))

            plan, chosen, warnings = voicebanks.resolve_default(
                'en', 'soprano', catalog, check_installed=False)
            self.assertEqual(chosen, 'Multi')
            self.assertTrue(any('非训练/实验性支持' in item for item in warnings))

            plan, chosen, warnings = voicebanks.resolve_default(
                'es', 'alto', catalog, check_installed=False)
            self.assertIsNone(plan)
            self.assertTrue(any('alto' in item and 'Multi' in item for item in warnings))


if __name__ == '__main__':
    unittest.main()
