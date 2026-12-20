from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
import yaml

from app.score2audio import ensemble, retake, ustx, vocal_qa
from app.score2audio.score import Note, Part, Score, load


def test_vowel_anchors_and_original_cutoff():
    part = Part('A', 'Alto', [Note(0, 1, 60, lyric='啊。'), Note(1, 1, 64),
                              Note(2, 2, 62), Note(4, 1, 60, lyric='山')])
    sc = Score({'A': part}, [(0, 90), (2, 60)], [(0, 4, 4)], 5)
    project = yaml.safe_load(ustx.build(part, sc, ustx.VoiceCfg('test')))
    ns = project['voice_parts'][0]['notes']
    assert [n['tone'] for n in ns] == [60, 64, 62, 60]
    assert [n['lyric'] for n in ns] == ['啊', '啊', '啊', '山']
    assert [n['duration'] for n in ns] == [480, 480, 895, 480]
    targets = vocal_qa.score_targets(part, sc, 1)
    assert targets[2].continuation and targets[2].end == sc.q2s((960+895)/480)
    part.notes[0].lyric = '山'
    assert len(ustx.synthesis_groups(part.notes, sc, {})) == 2


def test_ensemble_lead_balance_and_divisi():
    parts = {'A': {'activity': [[0, 8, 'lyric']]},
             'Au': {'activity': [[0, 8, 'lyric']], 'source_pid': 'A'},
             'B': {'activity': [[2, 4, 'vowel'], [4, 6, 'lyric'], [6, 8, 'solo']]}}
    p = np.full(160, .001)
    gains = ensemble.envelopes(parts, {'A': p, 'Au': p, 'B': p*8}, {})
    assert np.allclose(gains['A'], gains['Au'])
    assert gains['A'][20] > 3.9 and gains['A'][60] > 3.9
    assert 0 < gains['A'][100] < 3 and -3 < gains['B'][100] < 0
    assert gains['B'][140] > 3.9 and abs(gains['A'][140]) < .01
    assert np.max(abs(np.diff(gains['A']))) < .6
    parts['B']['activity'] = [[0, 4, 'lyric'], [4.2, 8, 'lyric']]
    gains = ensemble.envelopes(parts, {'A': p, 'B': p}, {})
    assert np.max(abs(gains['A'])) < .01
    assert not ensemble.envelopes({'A': parts['A']}, {'A': p}, {})['A'].any()


def test_solo_and_tutti(tmp_path):
    xml = tmp_path/'example.musicxml'
    xml.write_text('''<score-partwise><part-list><score-part id="A"><part-name>Alto</part-name>
    </score-part></part-list><part id="A"><measure number="1">
    <attributes><divisions>1</divisions></attributes>''' + ''.join(
        f'<direction><direction-type><words>{mark}</words></direction-type></direction>'
        '<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration>'
        '<lyric><text>天</text></lyric></note>' for mark in ['Solo', 'Tutti'])
        + '</measure></part></score-partwise>', encoding='utf8')
    score = load(str(xml))
    assert [n.solo for n in score.parts['A'].notes] == [True, False]


def test_retake_preserves_speech_onset_rest_and_good_notes():
    sr = 16000
    good = .08*np.sin(2*np.pi*220*np.arange(sr)/sr)
    air = np.random.default_rng(40).normal(0, .004, sr)
    targets = [vocal_qa.PitchTarget(i, i+1, 57, 1, '声', '声') for i in (0, 2, 3)]
    with TemporaryDirectory() as tmp:
        src, dst = Path(tmp)/'original.wav', Path(tmp)/'alternative.wav'
        sf.write(src, np.r_[air, np.zeros(sr), good, air], sr)
        sf.write(dst, np.r_[good, good, -good, np.zeros(sr)], sr)
        before, _ = sf.read(src)
        rows, ref = retake.assess(src, targets)
        assert retake.blend(src, dst, rows, ref, targets) == 1
        after, _ = sf.read(src)
        assert len(before) == len(after) and before[0] == after[0]
        assert np.array_equal(before[sr:], after[sr:])
        assert retake.assess(src, targets)[0][0]['status'] == 'match'


def test_isolated_take_uses_final_and_keeps_tempo_map(tmp_path, monkeypatch):
    from app.score2audio import render
    monkeypatch.setattr(render, 'SINGERS', str(tmp_path))
    (tmp_path/'test').mkdir()
    (tmp_path/'test/dictionary-zh.txt').write_text('xin\tx in\n', encoding='utf8')
    part = Part('A', 'Alto', [Note(0, 1, 60, lyric='心'), Note(1, 1, 62), Note(2, 1, 65, lyric='海')])
    sc = Score({'A': part}, [(0, 120), (1, 60)], [(0, 4, 4)], 3)
    src, dst = tmp_path/'src.ustx', tmp_path/'out.ustx'
    src.write_text(ustx.build(part, sc, ustx.VoiceCfg('original')), encoding='utf8')
    missing = [dict(start_s=.5, end_s=1.5, continuation=True, midi=62),
               dict(start_s=1.5, end_s=2.5, continuation=False, midi=65)]
    assert retake.make_take(src, dst, 'test', missing, isolated=True)
    doc = yaml.safe_load(dst.read_text(encoding='utf8'))
    first, second = doc['voice_parts'][0]['notes']
    assert first['lyric'] == 'a[in]' and first['tone'] == 62
    assert first['vibrato']['length'] == 0
    assert first['position'] + first['duration'] == second['position'] == 960
    assert second['lyric'] == '海'
    assert doc['tempos'] == yaml.safe_load(src.read_text(encoding='utf8'))['tempos']


def test_failed_take_is_never_substituted(tmp_path):
    path = tmp_path/'dry.wav'
    sf.write(path, np.zeros(16000), 16000)
    original = path.read_bytes()
    target = vocal_qa.PitchTarget(0, 1, 57, 1, '啊', '啊')
    part = Part('T', 'T', [Note(0, 1, 57, lyric='啊')])
    project = tmp_path/'song.ustx'
    project.write_text(ustx.build(part, Score({'T': part}, [(0, 60)], [(0, 4, 4)], 1),
                                  ustx.VoiceCfg('test')), encoding='utf8')
    retake.repair(project, path, dict(targets=[vars(target)], banks=['other']), lambda *_: False)
    assert path.read_bytes() == original


def test_lyric_audit_follows_extensions_and_open_slurs_only_until_release():
    from xml.etree import ElementTree as ET
    from app.tools.check_compat import sanity
    root = ET.fromstring('<score-partwise><part-list><score-part id="P1"><part-name>Tenor</part-name>'
                         '</score-part></part-list><part id="P1"><measure number="1">'
                         '<attributes><divisions>1</divisions></attributes></measure></part></score-partwise>')
    measure = root.find('part/measure')
    for extra in ('<notations><slur type="start"/></notations><lyric><text>啊</text></lyric>',
                  '', '<notations><slur type="stop"/></notations>', '',
                  '<lyric><text>声</text><extend/></lyric>', ''):
        measure.append(ET.fromstring('<note><pitch><step>D</step><octave>3</octave></pitch>'
                                     f'<duration>1</duration>{extra}</note>'))
    measure.append(ET.fromstring('<note><rest/><duration>1</duration></note>'))
    measure.append(ET.fromstring('<note><pitch><step>A</step><octave>3</octave></pitch><duration>1</duration></note>'))
    assert [r['count'] for r in sanity(root) if r['kind']=='lyric_gap'] == [2]
