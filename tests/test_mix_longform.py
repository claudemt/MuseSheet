import json

import numpy as np
import soundfile as sf

from app.score2audio import mix, post as P


def _fixture(tmp_path):
    sr = P.SR
    stems = tmp_path / 'stems'
    stems.mkdir()
    t = np.arange(int(sr * 1.5)) / sr
    sf.write(stems / 'a.wav', (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr)
    sf.write(stems / 'b.wav', (0.4 * np.sin(2 * np.pi * 330 * t)).astype(np.float32), sr)
    sf.write(stems / 'p.wav', (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), sr)
    info = {
        'parts': {
            'A': {'role': 'alto', 'voices': [{'stem': 'a.wav'}],
                  'activity': [[0, 1.5, 'lyric']]},
            'B': {'role': 'bass', 'voices': [{'stem': 'b.wav'}],
                  'activity': [[0, 0.75, 'lyric'], [0.75, 1.5, 'solo']]},
        },
        'piano_rows': [{'stem': 'p.wav', 'fader_db': 0}],
    }
    (tmp_path / 'info.json').write_text(json.dumps(info), encoding='utf-8')
    return info


def test_longform_mix_matches_in_memory_path(tmp_path, monkeypatch):
    info = _fixture(tmp_path)
    from app.score2audio.mix import _needs_streaming
    assert not _needs_streaming(info, str(tmp_path / 'stems'), 10 ** 15)
    assert _needs_streaming(info, str(tmp_path / 'stems'), 10)

    monkeypatch.setenv('MUSESHEET_MIX_LONGFORM_BYTES', str(10 ** 15))
    monkeypatch.delenv('MUSESHEET_MIX_LONGFORM', raising=False)
    normal, _ = sf.read(mix.mix(str(tmp_path), {}, speech={}))
    monkeypatch.setenv('MUSESHEET_MIX_LONGFORM', '1')
    streamed, _ = sf.read(mix.mix(str(tmp_path), {}, speech={}))

    assert normal.shape == streamed.shape
    rms = float(np.sqrt((normal ** 2).mean()))
    assert np.abs(normal - streamed).max() < rms * 0.25
    assert float(np.sqrt((streamed ** 2).mean())) > 0.01


def test_pre_roll_default_and_configurable(tmp_path, monkeypatch):
    _fixture(tmp_path)
    monkeypatch.setenv('MUSESHEET_MIX_LONGFORM_BYTES', str(10 ** 15))
    monkeypatch.delenv('MUSESHEET_MIX_LONGFORM', raising=False)
    default, sr = sf.read(mix.mix(str(tmp_path), {}, speech={}))
    lead = int(round(sr * mix.DEFAULTS['pre_roll']))
    assert float(np.abs(default[:lead - 500]).max()) == 0.0
    assert float(np.abs(default[lead:lead + 4000]).max()) > 0.001

    custom, _ = sf.read(mix.mix(str(tmp_path), {'pre_roll': 0.25}, speech={}))
    short = int(round(sr * 0.25))
    assert float(np.abs(custom[:short - 500]).max()) == 0.0
    assert np.array_equal(custom[short:], default[lead:])

    monkeypatch.setenv('MUSESHEET_MIX_LONGFORM', '1')
    streamed, _ = sf.read(mix.mix(str(tmp_path), {'pre_roll': 0}, speech={}))
    assert float(np.abs(streamed[:4000]).max()) > 0.001
    assert abs(len(streamed) - (len(default) - lead)) <= 1
