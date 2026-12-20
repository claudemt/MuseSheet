from base64 import b64decode
from copy import deepcopy
import gzip
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app.editor.audit import inspect_audit
from app.editor.core import apply, inspect
from app.editor.playback import make_preview
from app.server import EditorHTTPServer, Workspace, main
from app.score2audio.cli import _vocal_plan, split_parts
from app.score2audio.config import config_revision, read_config
from app.score2audio.instruments import orchestral
from app.score2audio.midi import score_midi_data
from app.score2audio.score import load
from app.project import config_path, work_dir


def example_score():
    root = ET.Element("score-partwise", version="4.0")
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = "校谱示例"
    defaults = ET.SubElement(root, "defaults")
    scaling = ET.SubElement(defaults, "scaling")
    ET.SubElement(scaling, "millimeters").text = "7"
    ET.SubElement(scaling, "tenths").text = "40"
    parts = ET.SubElement(root, "part-list")
    for identifier, name in (("P1", "Soprano"), ("P2", "Piano")):
        ET.SubElement(ET.SubElement(parts, "score-part", id=identifier), "part-name").text = name
    melodies = (
        ("CDEG", "FEDC", "DEFE", "DCCC"),
        ("CCGE", "AFFC", "GGBD", "GCCC"),
    )
    words = iter("晨光照进窗前清风吹过山间一起歌唱")
    for index, passage in enumerate(melodies, 1):
        part = ET.SubElement(root, "part", id=f"P{index}")
        for measure_index, notes in enumerate(passage, 1):
            measure = ET.SubElement(part, "measure", number=str(measure_index))
            if measure_index == 1:
                attributes = ET.SubElement(measure, "attributes")
                ET.SubElement(attributes, "divisions").text = "4"
                ET.SubElement(ET.SubElement(attributes, "key"), "fifths").text = "0"
                time = ET.SubElement(attributes, "time")
                ET.SubElement(time, "beats").text = "4"
                ET.SubElement(time, "beat-type").text = "4"
                clef = ET.SubElement(attributes, "clef")
                ET.SubElement(clef, "sign").text = "G" if index == 1 else "F"
                ET.SubElement(clef, "line").text = "2" if index == 1 else "4"
                if index == 1:
                    direction = ET.SubElement(measure, "direction")
                    direction_type = ET.SubElement(direction, "direction-type")
                    metronome = ET.SubElement(direction_type, "metronome")
                    ET.SubElement(metronome, "beat-unit").text = "quarter"
                    ET.SubElement(metronome, "per-minute").text = "96"
                    ET.SubElement(direction, "sound", tempo="96")
            for step in notes:
                note = ET.SubElement(measure, "note")
                pitch = ET.SubElement(note, "pitch")
                ET.SubElement(pitch, "step").text = step
                ET.SubElement(pitch, "octave").text = "4" if index == 1 else "3"
                ET.SubElement(note, "duration").text = "4"
                ET.SubElement(note, "type").text = "quarter"
                if index == 1:
                    ET.SubElement(ET.SubElement(note, "lyric", number="1"), "text").text = next(words)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class EditorServiceTests(unittest.TestCase):
    def test_restart_reopens_running_editor_without_reinitializing_exports(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = work_dir(root)
            workspace = Workspace(root, work)
            try:
                with EditorHTTPServer(0, workspace) as server:
                    url = f"http://127.0.0.1:{server.server_port}/"
                    work.mkdir(parents=True)
                    instance = work / "instance.json"
                    instance.write_text(json.dumps(dict(url=url, editorRevision=server.revision)), encoding="utf-8")
                    worker = threading.Thread(target=server.serve_forever)
                    worker.start()
                    try:
                        with patch("app.server.Workspace") as create_workspace, patch("app.server.webbrowser.open") as open_browser:
                            self.assertEqual(main(["--root", str(root), "--open-browser"]), 0)
                            create_workspace.assert_not_called()
                            open_browser.assert_called_once_with(f"{url}?v={server.revision}")
                        self.assertEqual(json.loads(instance.read_text(encoding="utf-8"))["url"], url)
                    finally:
                        server.shutdown()
                        worker.join()
            finally:
                workspace.jobs.close()

    def load(self, xml):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'score.musicxml'
            path.write_bytes(xml)
            return load(str(path))

    def test_config_preserves_song_settings_and_asset_paths(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / 'config/config.yaml'
            private = root / 'content/.performances.yaml'
            runtime = root / 'runtime/assets/synth.exe'
            for directory in (config.parent, private.parent, runtime.parent):
                directory.mkdir(parents=True)
            config.write_text("mix: {target: -1}\n", encoding="utf-8")
            private.write_text(
                "performances:\n"
                "  Fixture:\n"
                "    dotnet_runtime: assets/synth.exe\n",
                encoding="utf-8",
            )
            runtime.touch()

            self.assertEqual(config_path(root), config)
            settings = read_config(config)
            revision = config_revision(config)
            self.assertEqual(settings['performances']['Fixture']['dotnet_runtime'], str(runtime.resolve()))
            self.assertEqual(read_config(config), settings)
            self.assertEqual(config_revision(config), revision)

    def test_local_service_reads_valid_jobs_and_honors_gzip_preferences(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / 'build'
            valid_id, broken_id = 'a' * 32, 'b' * 32
            manifests = {
                valid_id: dict(id=valid_id, song='曲目', kind='pdf', status='running',
                               cancelable=True, message='处理中', outputs=[], created='2026-01-01'),
                broken_id: dict(id=broken_id, song='损坏记录'),
            }
            for job_id, manifest in manifests.items():
                path = work / 'editor' / 'jobs' / job_id / 'job.json'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(manifest), encoding='utf-8')

            workspace = Workspace(root, work)
            try:
                with EditorHTTPServer(0, workspace) as server:
                    worker = threading.Thread(target=server.serve_forever, daemon=True)
                    worker.start()
                    connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                    try:
                        connection.request('GET', '/api/jobs')
                        response = connection.getresponse()
                        job, = json.loads(response.read())['jobs']
                        self.assertEqual((job['id'], job['status']), (valid_id, 'failed'))

                        connection.request('GET', f'/api/job/{broken_id}')
                        response = connection.getresponse()
                        self.assertEqual(response.status, 404)
                        feedback = json.loads(response.read())
                        self.assertFalse(feedback['ok'])
                        self.assertEqual(feedback['message'], feedback['error'])

                        connection.request('GET', '/', headers={'Accept-Encoding': 'gzip;q=0, *;q=1'})
                        response = connection.getresponse()
                        self.assertIsNone(response.getheader('Content-Encoding'))
                        self.assertEqual(response.getheader('Vary'), 'Accept-Encoding')
                        raw = response.read()
                        connection.request('GET', '/', headers={'Accept-Encoding': 'gzip;q=0.5'})
                        response = connection.getresponse()
                        self.assertEqual(response.getheader('Content-Encoding'), 'gzip')
                        self.assertEqual(gzip.decompress(response.read()), raw)
                    finally:
                        connection.close()
                        server.shutdown()
                        worker.join(timeout=5)
            finally:
                workspace.jobs.close()

    def test_editor_midi_export_runs_the_installed_wash_module(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            program = root / 'program'
            source = Path(__file__).resolve().parents[1] / 'app'
            shutil.copytree(source, program / 'app', ignore=shutil.ignore_patterns('__pycache__', 'web'))
            catalog = root / 'catalog'
            assets = catalog / 'runtime' / 'assets'
            assets.mkdir(parents=True)
            (assets / 'config.yaml').write_text('{}\n', encoding='utf-8')
            song = catalog / 'content' / 'Fixture'
            song.mkdir(parents=True)
            score = song / 'Fixture.musicxml'
            original = example_score()
            score.write_bytes(original)
            workspace = Workspace(catalog, root / 'work')
            workspace.jobs.script_root = program
            try:
                opened = workspace.open('Fixture')
                job = workspace.session(opened['session']).export({'formats': ['midi'], 'version': opened['version']},
                                                                  workspace.jobs)
                deadline = time.monotonic() + 20
                while job['status'] in ('queued', 'running') and time.monotonic() < deadline:
                    time.sleep(0.05)
                    job = workspace.jobs.get(job['id'])
                self.assertEqual(job['status'], 'succeeded', job['lines'])
                self.assertTrue((song / 'Fixture.midi').read_bytes().startswith(b'MThd'))
                self.assertEqual(score.read_bytes(), original)
            finally:
                workspace.jobs.close()

    def test_editor_multi_format_export_runs_each_selected_format(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            program = root / 'program'
            source = Path(__file__).resolve().parents[1] / 'app'
            shutil.copytree(source, program / 'app', ignore=shutil.ignore_patterns('__pycache__', 'web'))
            wash = program / 'app' / 'tools' / 'wash.py'
            wash.write_text(
                "from pathlib import Path\nimport os, sys\n"
                "command = sys.argv[1]\n"
                "song = sys.argv[sys.argv.index('--') + 1]\n"
                "extension = {'audio': 'mp3'}.get(command, command)\n"
                "if extension in ('pdf', 'midi', 'mp3', 'mp4'):\n"
                "    directory = Path(os.environ['MUSESHEET_CONTENT_DIR']) / song\n"
                "    directory.mkdir(parents=True, exist_ok=True)\n"
                "    (directory / f'{song}.{extension}').write_bytes(command.encode())\n",
                encoding='utf-8')
            catalog = root / 'catalog'
            assets = catalog / 'runtime' / 'assets'
            assets.mkdir(parents=True)
            (assets / 'config.yaml').write_text('{}\n', encoding='utf-8')
            song = catalog / 'content' / 'Fixture'
            song.mkdir(parents=True)
            score = song / 'Fixture.musicxml'
            score.write_bytes(example_score())
            workspace = Workspace(catalog, root / 'work')
            workspace.jobs.script_root = program
            try:
                opened = workspace.open('Fixture')
                job = workspace.session(opened['session']).export(
                    {'formats': ['mp4', 'pdf', 'midi', 'mp3'], 'version': opened['version']}, workspace.jobs)
                deadline = time.monotonic() + 20
                while job['status'] in ('queued', 'running') and time.monotonic() < deadline:
                    time.sleep(0.05)
                    job = workspace.jobs.get(job['id'])
                self.assertEqual(job['kind'], 'pdf+midi+mp3+mp4')
                self.assertEqual(job['status'], 'succeeded', job['lines'])
                self.assertEqual([item['kind'] for item in job['outputs']], ['pdf', 'midi', 'mp3', 'mp4'])
                for extension in ('pdf', 'midi', 'mp3', 'mp4'):
                    self.assertTrue((song / f'Fixture.{extension}').is_file())
            finally:
                workspace.jobs.close()

    def test_orchestral_assignment_roundtrips_and_does_not_enter_vocal_builder(self):
        original = example_score()
        changes = [{'type': 'instrument', 'part': 'P1', 'program': 40},
                   {'type': 'instrument', 'part': 'P2', 'program': 73}]
        result = apply(original, {'type': 'batch', 'commands': changes})
        self.assertEqual([part['program'] for part in inspect(result)['parts']], [40, 73])
        self.assertEqual(original.split(b'</part-list>')[1], result.split(b'</part-list>')[1])
        score = self.load(result)
        self.assertEqual(split_parts(score), ([], {}, None))
        data = score_midi_data(score)
        self.assertIn(bytes((0xc0, 40)), data)
        self.assertIn(bytes((0xc1, 73)), data)
        self.assertEqual(inspect_audit(result)['issues'], [])

    def two_staves(self, *, lyrics=True):
        root = ET.fromstring(example_score())
        upper, lower = root.findall('part')
        attributes = upper.find('measure/attributes')
        staves = ET.Element('staves')
        staves.text = '2'
        top_clef = attributes.find('clef')
        attributes.insert(list(attributes).index(top_clef), staves)
        top_clef.set('number', '1')
        bottom_clef = deepcopy(lower.find('measure/attributes/clef'))
        bottom_clef.set('number', '2')
        attributes.append(bottom_clef)
        for top, bottom in zip(upper.findall('measure'), lower.findall('measure'), strict=True):
            if not lyrics:
                for note in top.findall('note'):
                    note.remove(note.find('lyric'))
            ET.SubElement(ET.SubElement(top, 'backup'), 'duration').text = '16'
            for note in bottom.findall('note'):
                copied = deepcopy(note)
                ET.SubElement(copied, 'staff').text = '2'
                top.append(copied)
        root.remove(lower)
        part_list = root.find('part-list')
        part_list.remove(part_list.find("score-part[@id='P2']"))
        return ET.tostring(root, encoding='utf-8')

    def test_staff_specific_patches_persist_and_revert_independently(self):
        original = self.two_staves()
        edits = [{'type': 'instrument', 'part': 'P1', 'staff': 1, 'program': 'voice-male'},
                 {'type': 'instrument', 'part': 'P1', 'staff': 2, 'program': 42}]
        changed = apply(original, {'type': 'batch', 'commands': edits})
        part, = inspect(changed)['parts']
        self.assertEqual(part['staffPrograms'], {1: 'voice-male', 2: 42})
        self.assertEqual(part['staffProgramOverrides'], part['staffPrograms'])
        self.assertEqual(original.split(b'</part-list>')[1], changed.split(b'</part-list>')[1])
        score = self.load(changed)
        voices, roles, piano = split_parts(score)
        self.assertIsNone(piano)
        self.assertEqual(voices, ['P1'])
        self.assertEqual(roles, {'P1': 'tenor'})
        self.assertEqual({p.program for p in score.parts.values()}, {'voice-male', 42})
        self.assertEqual({p.voiced()[0].midi for p in score.parts.values()}, {48, 60})
        self.assertEqual(_vocal_plan(score.parts['P1'], 'tenor', {}, {'voices': {'P1': [('old-singer',)]}})[0][0], 'xiao1')
        reverted = apply(changed, {**edits[0], 'program': None})
        self.assertEqual(inspect(reverted)['parts'][0]['staffPrograms'], {1: None, 2: 42})
        with self.assertRaisesRegex(ValueError, '谱表乐器'):
            apply(changed, {**edits[0], 'staff': 3})

    def test_gender_presets_have_distinct_midi_preview_and_lyricless_rendering(self):
        original = self.two_staves(lyrics=False)
        edits = [{'type': 'instrument', 'part': 'P1', 'staff': number, 'program': program}
                 for number, program in enumerate(('voice-female', 'voice-male'), 1)]
        changed = apply(original, {'type': 'batch', 'commands': edits})
        score = self.load(changed)
        self.assertEqual(split_parts(score), ([], {}, None))
        self.assertTrue(all(orchestral(part) for part in score.parts.values()))
        midi = score_midi_data(score, title='StaffPatches', programs={'P1': 73})
        self.assertIn(bytes((0xc0, 52)), midi)
        self.assertIn(bytes((0xc1, 53)), midi)
        self.assertNotIn(bytes((0xc0, 73)), midi)
        root = Path(__file__).resolve().parents[1]
        build = root / 'runtime' / 'editor' / 'test-build'
        build.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=build) as folder:
            preview = make_preview(changed, 'StaffPatches', Path(folder), config_path(root))
        self.assertEqual(preview['samplePrograms'], [52, 53])
        self.assertEqual(b64decode(preview['midi']), midi)

    def test_repeat_range_creates_full_score_barlines_and_repeats_playback(self):
        result = apply(example_score(), {'type': 'structure', 'mark': 'repeat', 'start': 1, 'end': 2})
        self.assertEqual(self.load(result).order, [0, 1, 2, 1, 2, 3])
        for part in ET.fromstring(result).findall('part'):
            self.assertIsNotNone(part.findall('measure')[1].find("barline/repeat[@direction='forward']"))
            self.assertIsNotNone(part.findall('measure')[2].find("barline/repeat[@direction='backward']"))

    def test_dal_segno_al_fine_and_audit(self):
        original = example_score()
        edits = [{'type': 'structure', 'mark': mark, 'start': bar}
                 for mark, bar in [('segno', 1), ('fine', 2), ('ds-fine', 3)]]
        incomplete = apply(original, edits[-1])
        issue, = inspect_audit(incomplete)['issues']
        self.assertEqual((issue['code'], issue['severity'], issue['bars']), ('navigation', 'error', [3]))
        complete = apply(original, {'type': 'batch', 'commands': edits})
        self.assertEqual(self.load(complete).order, [0, 1, 2, 3, 1, 2])
        self.assertEqual(inspect_audit(complete)['issues'], [])

    def test_da_capo_al_coda_and_clear_structure(self):
        edits = [{'type': 'structure', 'mark': mark, 'start': bar}
                 for mark, bar in [('to-coda', 0), ('dc-coda', 1), ('coda', 3)]]
        complete = apply(example_score(), {'type': 'batch', 'commands': edits})
        self.assertEqual(self.load(complete).order, [0, 1, 0, 3])
        cleared = apply(complete, {'type': 'structure', 'mark': 'clear', 'start': 0, 'end': 3})
        self.assertEqual(self.load(cleared).order, [0, 1, 2, 3])

    def test_score_header_is_editable_and_keeps_the_playback_model(self):
        original = example_score()
        result = apply(original, {'type': 'metadata', 'composer': '作曲试填', 'openingWords': '轻快地'})
        self.assertEqual(inspect(result)['header'], {'title': '校谱示例', 'composer': '作曲试填',
                                                     'openingWords': '轻快地', 'openingBpm': '96'})
        self.assertEqual(self.load(result), self.load(original))
        self.assertEqual(apply(result, {'type': 'metadata', 'composer': '作曲试填', 'openingWords': '轻快地'}), result)

    def test_metronome_keeps_written_range_and_caption_order(self):
        root = ET.fromstring(example_score())
        metro = root.find('part/measure/direction/direction-type/metronome')
        metro.find('per-minute').text = '72-80'
        bar = root.find('part/measure')
        direction = next(node for node in bar.findall('direction') if node.find('direction-type/metronome') is not None)
        caption = ET.Element('direction-type')
        ET.SubElement(caption, 'words').text = 'Andante molto,'
        direction.insert(0, caption)
        tempo = inspect(ET.tostring(root))['tempos'][0]
        self.assertEqual((tempo['perMinute'], tempo['beforeMetronome'], tempo['bpm']), ('72-80', ['Andante molto,'], 96))

    def test_scoped_meter_pads_voices_and_restores_the_following_meter(self):
        original = example_score()
        command = {'type': 'attribute', 'mark': 'time', 'id': '0:1:0', 'beats': 5, 'beatType': 4, 'scope': 'selection'}
        result = apply(original, command)
        for part in inspect(result)['parts']:
            second, third = part['measures'][1:3]
            self.assertEqual(second['duration'], '5')
            self.assertTrue(second['notes'][-1]['rest'])
            self.assertEqual(third['meter'], {'beats': '4', 'beatType': '4'})
        self.assertEqual([issue for issue in inspect_audit(result)['issues'] if issue['severity'] == 'error'], [])
        with self.assertRaisesRegex(ValueError, '越过新小节线'):
            apply(original, {**command, 'beats': 3})

    def test_clef_octave_conversion_preserves_pitch_and_keeps_a_global_tempo(self):
        original = example_score()
        result = apply(original, {'type': 'attribute', 'mark': 'clef', 'id': '0:1:0', 'sign': 'G',
                                  'line': 2, 'octaveChange': -1, 'preservePitch': True})
        self.assertEqual(self.load(result), self.load(original))
        result = apply(result, {'type': 'mark', 'mark': 'tempo', 'id': '1:2:1', 'bpm': 112})
        self.assertEqual(self.load(result).tempos, [(0.0, 96.0), (9.0, 112.0)])

    def test_mid_measure_clef_uses_score_order_for_voices_after_backup(self):
        from copy import deepcopy

        root = ET.fromstring(example_score())
        bar = root.find('part/measure')
        ET.SubElement(ET.SubElement(bar, 'backup'), 'duration').text = '16'
        for note in bar.findall('note'):
            other = deepcopy(note)
            other.remove(other.find('lyric'))
            ET.SubElement(other, 'voice').text = '2'
            bar.append(other)
        source = ET.tostring(root)
        command = {'type': 'attribute', 'mark': 'clef', 'id': '0:0:2', 'at': '2', 'sign': 'G',
                   'line': 2, 'octaveChange': -1, 'preservePitch': True}
        edited = apply(source, command)
        updated = inspect(edited)['parts'][0]['measures'][0]
        self.assertEqual([n['clefOctave'] for n in updated['notes']], [0, 0, -1, -1, 0, 0, -1, -1])
        self.assertEqual(self.load(edited), self.load(source))
        revised = apply(edited, {**command, 'sign': 'F', 'line': 4, 'octaveChange': 0})
        self.assertEqual(self.load(revised), self.load(source))
        self.assertEqual(inspect(revised)['parts'][0]['measures'][0]['clefEvents'][-1]['sign'], 'F')
