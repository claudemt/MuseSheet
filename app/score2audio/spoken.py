from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import wave

from .score import Score


ROOT = Path(__file__).resolve().parents[2]
SAMPLE_RATE = 44100
LANE_ID = re.compile(r'[A-Za-z0-9_-]+')


def need(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path: Path) -> str:
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


def sample(seconds: float) -> int:
    return round(seconds * SAMPLE_RATE)


def load_plan(manifest: Path, timing: Path, score_path: Path | None = None) -> dict:
    raw = timing.read_bytes()
    reviewed = json.loads(raw)
    plan = json.loads(manifest.read_bytes())
    if score_path is not None:
        need(plan['score_sha256'] == digest(score_path), 'Reviewed MusicXML fingerprint changed')
    need(plan['timing_sha256'] == hashlib.sha256(raw).hexdigest(), 'Reviewed speech timing has changed')
    need(plan['slot_count'] == len(reviewed) and plan['group_count'] == len(plan['groups']),
         'Inconsistent speech manifest counts')
    coverage = Counter()
    lane_stop = {}
    for group in plan['groups']:
        part, lang = group['part'], group['language']
        words = group['words']
        code = f"{part} at {group['start_s']}s"
        need(LANE_ID.fullmatch(part) and lang and group['mode'] in {'speech', 'shouted'}, code)
        need(words and group['text'] == ' '.join(word['text'] for word in words), f'Invalid text for {code}')
        need(0 <= group['start_s'] < group['stop_s'], f'Invalid duration for {code}')
        need(group['start_s'] >= lane_stop.get(part, 0), f'Overlapping speech for {code}')
        start = (group['on'], group['start_s'])
        for word in words:
            need(len(word['slots']) == 1 + len(word['split_before_phonemes']),
                 f'An internal syllable boundary is missing for {code}')
            for slot in word['slots']:
                row = slot['timing_row']
                need(0 <= row < len(reviewed), f'Timing row outside the review for {code}')
                need({k: v for k, v in slot.items() if k != 'timing_row'} == reviewed[row],
                     f'Reviewed timing row {row} has changed')
                need(slot['part'] == part and slot['language'] == lang and slot['lyric'],
                     f'Unreviewed part, language or lyric for {code}')
                need(start == (slot['on'], slot['start_s']) and slot['end'] > slot['on']
                     and sample(slot['stop_s']) > sample(slot['start_s']), f'Non-contiguous speech for {code}')
                start = (slot['end'], slot['stop_s'])
                coverage[row] += 1
        need(start == (group['end'], group['stop_s']), f'Group extends past reviewed slots for {code}')
        lane_stop[part] = group['stop_s']
    need(coverage == Counter(range(len(reviewed))), 'Each reviewed speech slot must occur exactly once')
    return plan


def identity(score_path: Path, manifest: Path, timing: Path, cast: dict[str, str]) -> dict:
    fields = {'score_sha256': digest(score_path), 'manifest_sha256': digest(manifest),
              'timing_sha256': digest(timing), 'cast': cast}
    data = json.dumps(fields, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return {**fields, 'fingerprint': hashlib.sha256(data).hexdigest()}


def repo_path(name: str) -> Path:
    path = (ROOT / name).resolve()
    need(path.is_relative_to(ROOT), f'External speech input must be inside the repository: {name}')
    return path


def input_snapshot(settings: dict) -> dict:
    if not settings:
        return {}
    manifest, timing, receipt = (repo_path(settings[key]) for key in ('manifest', 'timing', 'receipt'))
    raw = manifest.read_bytes()
    lane_ids = {group['part'] for group in json.loads(raw)['groups']}
    need(lane_ids and all(LANE_ID.fullmatch(pid) for pid in lane_ids), 'Invalid speech lane IDs in manifest')
    return {'manifest': hashlib.sha256(raw).hexdigest(), 'timing': digest(timing), 'receipt': digest(receipt),
            'wavs': {pid: digest(receipt.parent / f'{pid}.spoken.wav') for pid in sorted(lane_ids)}}


def mixed_snapshot(ledger: list[dict]) -> dict:
    inputs = [row for row in ledger if row.get('kind') == 'speech']
    if not inputs:
        return {}
    first = {key: inputs[0][key] for key in ('manifest', 'timing', 'receipt')}
    need(all(all(row[key] == val for key, val in first.items()) for row in inputs),
         'Speech mix receipt disagrees across lanes')
    wavs = {row['part']: row['sha256'] for row in inputs}
    need(len(wavs) == len(inputs), 'A speech lane was mixed more than once')
    return {**first, 'wavs': wavs}


@dataclass(frozen=True)
class Binding:
    receipt: Path
    identity: dict
    lanes: dict[str, list[dict]]

    def files(self) -> dict[str, str]:
        return {pid: f'{pid}.spoken.wav' for pid in self.lanes}


def _score_key(part, measure, lyric, syllabic, on, end, start_s, stop_s):
    return part, measure, lyric, syllabic, round(on, 8), round(end, 8), sample(start_s), sample(stop_s)


def bind(score_path: str, score: Score, settings: dict) -> Binding:
    path = Path(score_path).resolve()
    manifest, timing = (repo_path(settings[key]) for key in ('manifest', 'timing'))
    cast = settings['cast']
    plan = load_plan(manifest, timing, path)
    assigned = {f"{g['language']}:{g['part']}" for g in plan['groups']}
    need(cast.keys() == assigned and len(set(cast.values())) == len(cast),
         'External speech requires a distinct cast assignment for each language and lane')
    expected = Counter()
    lanes = defaultdict(list)
    for group in plan['groups']:
        pid = group['part']
        model = cast[f"{group['language']}:{pid}"]
        need(model in group['expected_phones'], f'{pid}: model {model!r} requires reviewed phonemes')
        for word in group['words']:
            for slot in word['slots']:
                expected[_score_key(pid, slot['measure'], slot['lyric'], slot['syllabic'],
                                    slot['on'], slot['end'], slot['start_s'], slot['stop_s'])] += 1
                lanes[pid].append({**slot, 'model': model, 'mode': group['mode'],
                                   'start_sample': sample(slot['start_s']), 'stop_sample': sample(slot['stop_s'])})
    actual = Counter()
    for pid, part in score.parts.items():
        spoken = [n for n in part.notes if n.unpitched and not n.rhythmic_lyric and n.delivery != 'clap']
        other = [n for n in part.notes if not n.grace and (n.midi is not None or n.rhythmic_lyric)]
        for note in spoken:
            end = note.on + note.dur
            need(not note.grace and note.dur > 0, f'{pid} m{note.measure}: speech needs a timed attack')
            need(not any(n.on < end - 1e-8 and note.on < n.on + n.dur - 1e-8 for n in other),
                 f'{pid} m{note.measure}: speech overlaps singing')
            actual[_score_key(pid, note.measure, note.lyric, note.syllabic, note.on, end,
                              round(score.q2s(note.on), 6), round(score.q2s(end), 6))] += 1
    need(expected == actual, 'External speech coverage disagrees with the playback score: '
         f'{sum((actual - expected).values())} missing / {sum((expected - actual).values())} extra attacks')
    return Binding(repo_path(settings['receipt']), identity(path, manifest, timing, cast), dict(lanes))


def verify(binding: Binding) -> dict[str, dict]:
    import numpy as np

    receipt_raw = binding.receipt.read_bytes()
    data = json.loads(receipt_raw)
    receipt_hash = hashlib.sha256(receipt_raw).hexdigest()
    need(data.get('version') == 1 and data.get('sample_rate') == SAMPLE_RATE, 'Invalid speech receipt format')
    need(data['identity'] == binding.identity, 'External speech fingerprint does not match the current score and review')
    need(data.get('preview_only') is False and data.get('shout_delivery_review_required') is False
         and data.get('clip_origin_sample') == 0,
         'Speech preview cannot be used in a published mix')
    need(data['lanes'].keys() == binding.lanes.keys(), 'Speech receipt does not cover the required lanes')
    result = {}
    for pid, filename in binding.files().items():
        lane = data['lanes'][pid]
        path = binding.receipt.parent / filename
        expected = binding.lanes[pid]
        need(lane['wav'] == filename and len(lane['events']) == len(expected), f'{pid}: incomplete speech receipt')
        need(lane['sha256'] == digest(path), f'{pid}: speech WAV fingerprint mismatch')
        windows = []
        try:
            wave_file = wave.open(str(path), 'rb')
        except wave.Error as exc:
            raise ValueError(f'{pid}: invalid speech WAV: {exc}') from exc
        with wave_file as audio:
            frames = expected[-1]['stop_sample']
            need((audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getnframes())
                 == (1, 2, SAMPLE_RATE, frames) and lane['frames'] == frames,
                 f'{pid}: speech WAV must be mono 44.1 kHz PCM16 with {frames} frames')
            end = 0
            for event, slot in zip(lane['events'], expected, strict=True):
                row = slot['timing_row']
                need(all(event.get(key) == val for key, val in slot.items()), f'{pid}: speech timing row {row} changed')
                if slot['mode'] == 'shouted':
                    need(event.get('delivery') == 'reviewed_shout' and event.get('reviewed_by')
                         and event.get('source'), f'{pid}: shouted timing row {row} needs reviewed delivery')
                else:
                    need(event.get('delivery') in {'spoken', 'reviewed_speech'}, f'{pid}: invalid speech delivery at {row}')
                start, stop = (slot[key] for key in ('start_sample', 'stop_sample'))
                need(not any(audio.readframes(start - end)), f'{pid}: stray WAV audio before speech row {row}')
                pcm = np.frombuffer(audio.readframes(stop - start), dtype='<i2').astype(np.float32) / 32768
                active = np.flatnonzero(np.abs(pcm) > .002)
                need(len(pcm) == stop - start and len(active), f'{pid}: silent or truncated speech row {row}')
                rms = float(np.sqrt(np.mean(pcm ** 2)))
                windows.append({**slot, 'delivery': event['delivery'], 'rms': round(rms, 6),
                                'first_active_ms': round(float(active[0]) / SAMPLE_RATE * 1000, 2),
                                'last_active_ms': round(float(active[-1]) / SAMPLE_RATE * 1000, 2)})
                end = stop
        result[pid] = {'expected': len(expected), 'path': str(path), 'sha256': lane['sha256'],
                       'fingerprint': binding.identity['fingerprint'], 'receipt': receipt_hash,
                       'manifest': binding.identity['manifest_sha256'], 'timing': binding.identity['timing_sha256'],
                       'measured': windows}
    return result
