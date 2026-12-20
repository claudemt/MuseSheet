from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ASSETS = os.path.join(_PROJECT_ROOT, 'runtime', 'assets')
DOTNET = os.environ.get('SCORE2AUDIO_DOTNET', os.path.join(ASSETS, 'runtime', 'dotnet.exe'))
OPENUTAU_DLL = os.environ.get(
    'SCORE2AUDIO_OPENUTAU', os.path.join(ASSETS, 'openutau', 'OpenUtau.dll'))
SFIZZ = os.environ.get('SCORE2AUDIO_SFIZZ', os.path.join(ASSETS, 'sfizz', 'sfizz_render.exe'))
SINGERS = os.environ.get('SCORE2AUDIO_SINGERS', os.path.join(ASSETS, 'runtime', 'Singers'))
FFMPEG = os.environ.get('SCORE2AUDIO_FFMPEG', os.path.join(ASSETS, 'ffmpeg', 'ffmpeg.exe'))
PIANO_SFZ = os.path.join(ASSETS, 'piano', 'Splendid Grand Piano.sfz')

GB_PER_JOB = 2.6


def available_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().available / (2 ** 30)
    except Exception:
        return 8.0


def safe_workers(requested: int) -> int:
    cap = max(1, int((available_gb() - 1.5) / GB_PER_JOB))
    cpu_cap = max(1, (os.cpu_count() or 4) // 8)
    cap = min(cap, cpu_cap)
    return max(1, min(int(requested or 1), cap))


def suppress_subharmonics(path: str, windows: list[tuple[float, float, int]]) -> None:
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path, 'r+') as audio:
        rate = audio.samplerate
        for start, end, midi in windows:
            delay = rate / (440 * 2 ** ((midi - 69) / 12))
            guard = int(delay) + 2
            lo, hi = round(start * rate), round(end * rate)
            if lo < 0 or hi > audio.frames or hi - lo < 4 * guard:
                raise ValueError(f'无效的人声低频修复范围：{start:g}–{end:g} 秒')
            base = max(0, lo - guard)
            audio.seek(base)
            source = audio.read(hi + guard - base, dtype='float32', always_2d=True)
            pos = np.arange(lo - base, hi - base)
            indices = np.arange(len(source))
            original = source[pos]
            filtered = 0.5 * original
            for channel in range(audio.channels):
                samples = source[:, channel]
                filtered[:, channel] += 0.25 * (np.interp(pos - delay, indices, samples) +
                                                 np.interp(pos + delay, indices, samples))
            fade_length = min(round(rate * 0.08), len(pos) // 3)
            fade = np.linspace(0.0, 1.0, fade_length, dtype=np.float32)[:, None]
            filtered[:fade_length] = fade * filtered[:fade_length] + (1 - fade) * original[:fade_length]
            filtered[-fade_length:] = fade[::-1] * filtered[-fade_length:] + (1 - fade[::-1]) * original[-fade_length:]
            audio.seek(lo)
            audio.write(filtered)


def render_vocal(ustx: str, wav: str, steps: Optional[int] = None,
                 log: Optional[str] = None, *, dotnet_runtime: Optional[str] = None,
                 retry: Optional[dict] = None,
                 subharmonics: Optional[list[tuple[float, float, int]]] = None) -> bool:
    host = os.path.abspath(dotnet_runtime) if dotnet_runtime else DOTNET
    os.makedirs(os.path.join(os.path.dirname(host), 'Cache'), exist_ok=True)
    wav_dir = os.path.dirname(wav) or '.'
    os.makedirs(wav_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=wav_dir, prefix='render-') as tmp:
        fresh = os.path.join(tmp, os.path.basename(wav))
        runtime_options = ['--roll-forward', 'LatestMajor'] if dotnet_runtime else []
        cmd = [host, *runtime_options, OPENUTAU_DLL, 'render', '--input', ustx, '--output', fresh,
               '--singers-path', SINGERS]
        if steps:
            cmd += ['--diffsinger-steps', str(steps)]
        with open(log or os.devnull, 'w', encoding='utf-8') as fh:
            r = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT)
        if r.returncode != 0 or not os.path.exists(fresh) or os.path.getsize(fresh) <= 4096:
            return False
        if retry:
            from .retake import repair
            repair(ustx, fresh, retry, lambda src, dst: render_vocal(
                src, dst, steps=steps, log=log + '.retry' if log else None, dotnet_runtime=dotnet_runtime))
        if subharmonics:
            suppress_subharmonics(fresh, subharmonics)
        os.replace(fresh, wav)
    return True


def render_piano(midi: str, wav: str, sfz: str, sr: int = 44100) -> bool:
    wav_dir = os.path.dirname(wav) or '.'
    os.makedirs(wav_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=wav_dir, prefix='render-') as tmp:
        fresh = os.path.join(tmp, os.path.basename(wav))
        cmd = [SFIZZ, '--sfz', sfz, '--midi', midi, '--wav', fresh,
               '--samplerate', str(sr), '--blocksize', '1024', '--quality', '3',
               '--polyphony', '256', '--use-eot']
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            sys.stderr.write((r.stdout or '') + (r.stderr or ''))
            return False
        if not os.path.isfile(fresh) or os.path.getsize(fresh) <= 4096:
            return False
        os.replace(fresh, wav)
    return True


def _run(jobs: List[Tuple[str, Callable[[], bool]]], workers: int, progress=None,
         *, label: str = "渲染分轨") -> List[str]:
    failed: List[str] = []
    total = len(jobs)
    if not total:
        if progress:
            progress("render", f"{label}：没有待渲染分轨", percent=100, completed=0, total=0, unit="轨")
        return failed
    if progress:
        progress("render", f"{label} {total} 个（并发 {workers}）",
                 percent=0, completed=0, total=total, unit="轨")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs}
        for f in as_completed(futs):
            name = futs[f]
            try:
                ok = f.result()
            except Exception as e:
                ok = False
                sys.stderr.write(f'{name}: {e}\n')
            done += 1
            print(f'  {"OK " if ok else "FAIL"} {name}', flush=True)
            if progress:
                progress("render", f"{label} {done}/{total} · {name}",
                         percent=done * 100.0 / total, completed=done, total=total, unit="轨")
            if not ok:
                failed.append(name)
    return failed


def render_all(jobs, workers: int = 2, progress=None) -> List[str]:
    jobs = list(jobs)
    w = safe_workers(workers)
    if w != workers:
        print(f'  并发自适应：{workers} -> {w}（可用内存 {available_gb():.1f} GB，'
              f'每路预留 {GB_PER_JOB} GB）', flush=True)
    failed = _run(jobs, w, progress)
    if failed and w > 1:
        print(f'  {len(failed)} 个分轨失败，降为串行重试：{failed}', flush=True)
        retry = [(n, fn) for n, fn in jobs if n in failed]
        failed2 = _run(retry, 1, progress, label="重试分轨")
        failed = failed2
    return failed
