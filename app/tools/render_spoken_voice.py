import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave


ROOT = Path(__file__).resolve().parents[2]
from app.score2audio.spoken import LANE_ID, SAMPLE_RATE, digest, identity, load_plan, need, sample

SPEECH = ROOT / 'runtime/assets/runtime/speech'
FFMPEG = os.environ.get('SCORE2AUDIO_FFMPEG', str(ROOT / 'runtime/assets/ffmpeg/ffmpeg.exe'))


def voice_mapping(specs):
    models = {}
    for spec in specs:
        key, sep, voice = spec.partition('=')
        lang, colon, part = key.partition(':')
        need(sep and colon and lang and LANE_ID.fullmatch(part) and LANE_ID.fullmatch(voice),
             f'Invalid --voice {spec!r}; expected LANGUAGE:PART=MODEL')
        need((lang, part) not in models, f'Voice specified twice for {key}')
        models[lang, part] = voice
    return models


def slot_boundaries(group, model, chunk):
    phones = group['expected_phones'][model]
    alignment = chunk.phoneme_alignments
    need(chunk.phonemes == phones and alignment, f"Piper phones/alignment changed for {group['text']!r}")
    need([item.phoneme for item in alignment][1:-1] == phones,
         f"Unexpected alignment phones for {group['text']!r}")
    positions = {}
    char_pos = 0
    offset = int(alignment[0].num_samples)
    for phone, item in zip(phones, alignment[1:-1]):
        positions[char_pos] = offset
        char_pos += len(phone)
        need(item.num_samples >= 0, f"Negative phoneme duration for {group['text']!r}")
        offset += int(item.num_samples)
    positions[char_pos] = offset
    need(offset <= len(chunk.audio_float_array), 'Aligned phones extend beyond the waveform')
    phrase = ''.join(phones)
    matches = list(re.finditer(r'\S+', phrase))
    need([m.group() for m in matches] == group['word_phones'][model], 'Phonetic word landmarks changed')
    boundaries = []
    slots = []
    for match, word in zip(matches, group['words'], strict=True):
        boundaries.append(positions[match.start()])
        for anchor in word['split_before_phonemes']:
            need(match.group().count(anchor) == 1, f'Ambiguous phoneme anchor {anchor!r}')
            boundaries.append(positions[match.start() + match.group().index(anchor)])
        slots.extend(word['slots'])
    boundaries.append(positions[len(phrase.rstrip(' \t.,!?;:'))])
    windows = list(zip(boundaries, boundaries[1:]))
    need(all(start < stop for start, stop in windows), 'A score syllable lacks active aligned phones')
    return list(zip(slots, windows, strict=True))


def fit_audio(audio, source_rate, frames, ffmpeg, np):
    ratio = (len(audio) / source_rate) / (frames / SAMPLE_RATE)
    need(math.isfinite(ratio) and ratio > 0, 'Invalid speech stretch ratio')
    guard = round(source_rate * max(.09, ratio * .09))
    output_guard = round(guard * SAMPLE_RATE / source_rate / ratio)
    with_guard = np.pad(audio, guard).astype('<f4', copy=False)
    filters = f'rubberband=tempo={ratio:.12g}:transients=crisp:window=short,aresample={SAMPLE_RATE}'
    process = subprocess.run(
        [ffmpeg, '-v', 'error', '-f', 'f32le', '-ar', str(source_rate), '-ac', '1', '-i', 'pipe:0',
         '-af', filters, '-f', 'f32le', 'pipe:1'],
        input=with_guard.tobytes(), capture_output=True,
    )
    need(process.returncode == 0, process.stderr.decode(errors='replace'))
    fitted = np.frombuffer(process.stdout, dtype='<f4')
    output = fitted[output_guard:output_guard + frames].copy()
    need(len(output) == frames, 'Time stretch returned too few samples')
    edge = min(sample(.002), frames // 2)
    if edge:
        floor = np.linspace(0, 1, edge, dtype=np.float32)
        output[:edge] *= floor
        output[-edge:] *= floor[::-1]
    return output, ratio


def load_piper():
    packages = SPEECH / 'packages'
    need(packages.is_dir(), f'Local Piper runtime missing: run {ROOT / "runtime/assets/install_speech.py"}')
    sys.path.insert(0, str(packages))
    import numpy as np
    from piper import PiperVoice
    return PiperVoice, np


def publish(groups, models, out, ffmpeg, binding, *, preview_only, trial):
    PiperVoice, np = load_piper()
    voices = {}
    stems = {}
    lane_qa = {}
    origin = sample(groups[0]['start_s']) if trial else 0
    for group in groups:
        part, lang = group['part'], group['language']
        model = models[lang, part]
        if model not in voices:
            path = SPEECH / 'voices' / f'{model}.onnx'
            voices[model] = PiperVoice.load(path, include_alignments=True)
        voice = voices[model]
        (chunk,) = voice.synthesize(group['text'], include_alignments=True)
        aligned = slot_boundaries(group, model, chunk)
        if part not in stems:
            stop = max(sample(g['stop_s']) for g in groups if g['part'] == part)
            stems[part] = np.zeros(stop - origin, dtype=np.float32)
            lane_qa[part] = []
        for slot, (start, stop) in aligned:
            left, right = sample(slot['start_s']), sample(slot['stop_s'])
            audio, ratio = fit_audio(chunk.audio_float_array[start:stop], chunk.sample_rate,
                                     right - left, str(ffmpeg), np)
            audio *= .35
            peak = float(np.max(np.abs(audio)))
            rms = float(np.sqrt(np.mean(audio ** 2)))
            active = np.flatnonzero(np.abs(audio) > .002)
            need(math.isfinite(rms) and len(active) > 0,
                 f"Silent or non-finite speech at row {slot['timing_row']}")
            stems[part][left-origin:right-origin] = audio
            onset_ms = float(active[0]) / SAMPLE_RATE * 1000
            lane_qa[part].append({
                **slot, 'model': model, 'mode': group['mode'], 'start_sample': left, 'stop_sample': right,
                'delivery': 'preview_shout' if group['mode'] == 'shouted' else 'spoken',
                'alignment_start': start, 'alignment_stop': stop, 'time_stretch_tempo': round(ratio, 5),
                'peak': round(peak, 6), 'rms': round(rms, 6),
                'first_active_ms': round(onset_ms, 2),
                'last_active_ms': round(float(active[-1]) / SAMPLE_RATE * 1000, 2),
                'review_timing': not .40 <= ratio <= 2.50 or rms < .002
                                 or onset_ms > max(45, (right-left) / SAMPLE_RATE * 250),
            })

    out.mkdir(parents=True, exist_ok=True)
    qa = {'version': 1, 'sample_rate': SAMPLE_RATE, 'voice_engine': 'Piper', 'identity': binding,
          'preview_only': preview_only, 'clip_origin_sample': origin, 'lanes': {}}
    with TemporaryDirectory(dir=out, prefix='speech-') as scratch:
        stage = Path(scratch)
        for part, audio in stems.items():
            filename = f'{part}.spoken.wav'
            pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype('<i2')
            with wave.open(str(stage / filename), 'wb') as writer:
                writer.setparams((1, 2, SAMPLE_RATE, len(audio), 'NONE', 'not compressed'))
                writer.writeframes(pcm.tobytes())
            qa['lanes'][part] = {'wav': filename, 'sha256': digest(stage / filename),
                                 'frames': len(audio), 'events': lane_qa[part]}
        qa['shout_delivery_review_required'] = any(group['mode'] == 'shouted' for group in groups)
        receipt = stage / 'speech-qa.json'
        receipt.write_text(json.dumps(qa, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        for meta in qa['lanes'].values():
            (stage / meta['wav']).replace(out / meta['wav'])
        receipt.replace(out / receipt.name)
    return qa


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--timing', required=True, type=Path)
    parser.add_argument('--score', type=Path, help='Bind to the exact MusicXML; required for --run.')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--voice', metavar='LANGUAGE:PART=MODEL', action='append', default=[])
    parser.add_argument('--part', action='append', default=[])
    parser.add_argument('--phrase', metavar='PART:QUARTER', help='Select one exact phrase and output a short preview clip.')
    parser.add_argument('--mode', choices=('speech', 'shouted'))
    parser.add_argument('--ffmpeg', default=FFMPEG)
    parser.add_argument('--preview-shouts', action='store_true', help='Allow neutral Piper delivery of shouted text.')
    parser.add_argument('--run', action='store_true', help='Synthesize and place the reviewed text. Default: validate.')
    args = parser.parse_args()
    models = voice_mapping(args.voice)
    plan = load_plan(args.manifest, args.timing, args.score)
    groups = [g for g in plan['groups'] if (not args.part or g['part'] in args.part)
              and (not args.mode or g['mode'] == args.mode)]
    if args.phrase:
        part, sep, onset = args.phrase.partition(':')
        need(sep and LANE_ID.fullmatch(part), 'Use --phrase PART:QUARTER')
        groups = [g for g in groups if g['part'] == part and g['on'] == float(onset)]
        need(len(groups) == 1, 'No unique reviewed phrase matches PART:QUARTER')
        print(f"{part} q{onset}: {groups[0]['text']}")
    need(groups, 'No reviewed speech groups matched the selection')
    assignments = {(g['language'], g['part']) for g in groups}
    missing = sorted(assignments - models.keys())
    for group in groups:
        model = models.get((group['language'], group['part']))
        if model:
            need(model in group['expected_phones'], f"Unreviewed {model} phonemes for {group['text']!r}")
    used_models = [models[key] for key in assignments if key in models]
    event_count = sum(len(word['slots']) for group in groups for word in group['words'])
    shouted = sum(g['mode'] == 'shouted' for g in groups)
    print(f'{len(groups)} reviewed groups, {event_count} timed slots, {shouted} shouted groups')
    if not args.run:
        print(f'Missing voice assignments: {missing}')
        return
    need(not missing, f'Missing voice assignments: {missing}')
    need(len(set(used_models)) == len(used_models), 'Choose a distinct voice for each speech lane in each language')
    need(not shouted or args.preview_shouts, 'Use --preview-shouts for neutral Piper delivery of shouted text')
    need(args.score is not None, 'Use --score to bind rendering to the exact reviewed MusicXML')
    need(args.out is not None and args.out.resolve().is_relative_to(ROOT / 'runtime' / 'editor'), 'Use an --out path under runtime/editor')
    cast = {f'{lang}:{part}': models[lang, part] for lang, part in assignments}
    binding = identity(args.score, args.manifest, args.timing, cast)
    qa = publish(groups, models, args.out, args.ffmpeg, binding,
                 preview_only=bool(args.phrase or shouted or len(groups) != plan['group_count']), trial=bool(args.phrase))
    print(f"Wrote {len(qa['lanes'])} speech stems and speech-qa.json to {args.out}")


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        sys.exit(str(error))
