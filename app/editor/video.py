from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby, pairwise
from math import ceil
from pathlib import Path
from statistics import median
import subprocess


WIDTH, HEIGHT, FPS = 1080, 1528, 30


@dataclass(frozen=True)
class Sweep:
    start: float
    end: float
    page: int
    top: float
    bottom: float
    x0: float
    x1: float


def _bar_points(bar, length):
    points = sorted((float(Fraction(at)), priority, x) for at, x, priority in bar["points"])
    anchors = []
    left, right = bar["start"], bar["end"]
    for at, group in groupby(points, key=lambda point: point[0]):
        if not 0 <= at < length:
            continue
        entries = list(group)
        priority = entries[-1][1]
        x = median(x for _, rank, x in entries if rank == priority)
        x = max(anchors[-1][1] if anchors else left, min(x, right))
        anchors.append((at, x))
    if not anchors or anchors[0][0] > 0:
        anchors.insert(0, (0, left))
    return anchors


def score_sweeps(score, systems):
    written = {}
    for system in systems:
        for bar in system["bars"]:
            index = bar["measure"]
            if 0 <= index < len(score.bar_len) and score.bar_len[index] > 0:
                written[index] = (system, bar, _bar_points(bar, score.bar_len[index]))
    tempo_changes = [quarter for quarter, _ in score.tempos]
    visit = [(index, start) for index, start in zip(score.order, score.play_bars, strict=True)
             if score.bar_len[index] > 0]
    sweeps = []
    for i, (index, beat) in enumerate(visit):
        if index not in written:
            raise ValueError(f"PDF 第 {index + 1} 小节缺少视频定位信息。")
        system, bar, anchors = written[index]
        right = bar["end"]
        if i + 1 < len(visit):
            next_index = visit[i + 1][0]
            following = written.get(next_index)
            if next_index == index + 1 and following and following[0] is system:
                right = max(right, following[2][0][1])
        end = score.bar_len[index]
        for (offset, x0), (next_offset, x1) in pairwise([*anchors, (end, right)]):
            start, stop = beat + offset, beat + next_offset
            first, last = bisect_right(tempo_changes, start), bisect_right(tempo_changes, stop)
            cuts = [start, *(q for q in tempo_changes[first:last] if q < stop), stop]
            for left, right in pairwise(cuts):
                a = x0 + (x1 - x0) * (left - start) / (stop - start)
                b = x0 + (x1 - x0) * (right - start) / (stop - start)
                sweeps.append(Sweep(score.q2s(left), score.q2s(right), system["page"],
                                    system["top"], system["bottom"], a, b))
    if not sweeps:
        raise ValueError("乐谱没有可播放的小节。")
    return sweeps


def _ass_time(ticks):
    hours, ticks = divmod(ticks, 360_000)
    minutes, ticks = divmod(ticks, 6_000)
    seconds, fraction = divmod(ticks, 100)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction:02}"


def _frame_at(seconds):
    return max(0, ceil(seconds * FPS - 1e-7))


def _pixel(x, size):
    return min(size - 1, max(0, round(x * size)))


def _render_page_png(page, destination):
    import pymupdf

    zoom = min(WIDTH / page.rect.width, HEIGHT / page.rect.height)
    width, height = page.rect.width * zoom, page.rect.height * zoom
    left, top = (WIDTH - width) / 2, (HEIGHT - height) / 2
    with pymupdf.open() as frame:
        canvas = frame.new_page(width=WIDTH, height=HEIGHT)
        canvas.draw_rect(canvas.rect, color=None, fill=(1, 1, 1))
        canvas.show_pdf_page(pymupdf.Rect(left, top, left + width, top + height), page.parent, page.number)
        canvas.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False, colorspace=pymupdf.csRGB).save(destination)


def _write_video_inputs(pdf, sweeps, frames, directory):
    import pymupdf

    subtitles = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}",
        "WrapStyle: 2", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Cursor,Arial,20,&H0019A864,&H0019A864,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    page_changes = []
    for sweep in sweeps:
        start, end = _frame_at(sweep.start), min(frames, _frame_at(sweep.end))
        if start >= end:
            continue
        if not page_changes or page_changes[-1][0] != sweep.page:
            page_changes.append((sweep.page, start))
        a, b = start * 100 // FPS, end * 100 // FPS
        t = start / FPS
        x = sweep.x0 + (sweep.x1 - sweep.x0) * (t - sweep.start) / (sweep.end - sweep.start)
        x0, x1 = _pixel(x, WIDTH), _pixel(sweep.x1, WIDTH)
        y = _pixel(sweep.top, HEIGHT)
        height = max(1, _pixel(sweep.bottom, HEIGHT) - y)
        motion = rf"\move({x0 - 2},{y},{x1 - 2},{y},0,{(b - a) * 10})"
        subtitles.append(
            f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Cursor,,0,0,0,,"
            rf"{{\an7{motion}\alpha&H38&\p1}}m 0 0 l 4 0 4 {height} 0 {height}"
        )
    if not page_changes:
        raise ValueError("音频和谱面没有重合的播放区间。")
    (directory / "cursor.ass").write_text("\n".join(subtitles) + "\n", encoding="utf-8")

    manifest = ["ffconcat version 1.0"]
    with pymupdf.open(pdf) as document:
        for page in sorted({page for page, _ in page_changes}):
            if not 1 <= page <= document.page_count:
                raise ValueError(f"视频定位引用了不存在的第 {page} 页。")
            _render_page_png(document[page - 1], directory / f"page-{page}.png")
        for (page, start), (_, end) in pairwise([*page_changes, (None, frames)]):
            manifest.extend((f"file page-{page}.png", f"option framerate {FPS}",
                             f"duration {(end - start) / FPS:.9f}"))
        manifest.extend((f"file page-{page_changes[-1][0]}.png", f"option framerate {FPS}"))
    (directory / "pages.ffconcat").write_text("\n".join(manifest) + "\n", encoding="ascii")


def render_score_video(pdf, mp3, output, score, systems, progress=None):
    import soundfile

    from ..score2audio.render import FFMPEG

    def report(message, percent=None, completed=None, total=None, active=True, unit=None):
        if progress:
            progress("video", message, percent=percent, completed=completed,
                     total=total, active=active, unit=unit)

    info = soundfile.info(mp3)
    frames = _frame_at(info.duration)
    sweeps = score_sweeps(score, systems)
    last = sweeps[-1]
    if info.duration > last.end:
        sweeps.append(Sweep(last.end, info.duration, last.page, last.top, last.bottom, last.x1, last.x1))
    output = Path(output).resolve()
    directory = output.parent
    report("正在生成视频帧与唱词光标", percent=0)
    _write_video_inputs(pdf, sweeps, frames, directory)
    report("开始编码谱面视频", percent=4, total=round(info.duration, 1), unit="秒")
    print(f"编码谱面视频（{info.duration:.1f} 秒，{FPS} fps）…", flush=True)
    command = [
        FFMPEG, "-hide_banner", "-loglevel", "error", "-nostats", "-y", "-filter_threads", "2",
        "-progress", "pipe:1",
        "-f", "concat", "-safe", "0", "-i", "pages.ffconcat", "-i", str(Path(mp3).resolve()),
        "-map", "0:v:0", "-map", "1:a:0", "-vf",
        f"fps={FPS},setsar=1,ass=cursor.ass",
        "-frames:v", str(frames), "-c:v", "libx264", "-threads:v", "2",
        "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
        "-map_metadata", "-1", "-metadata", f"title={output.stem}", str(output),
    ]
    process = subprocess.Popen(command, cwd=directory, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               errors="replace")
    error_lines = []
    try:
        for raw in process.stdout:
            line = raw.strip()
            if line.startswith("out_time_us="):
                try:
                    seconds = max(0.0, int(line.partition("=")[2]) / 1_000_000)
                except ValueError:
                    continue
                fraction = min(1.0, seconds / info.duration) if info.duration > 0 else 0.0
                report(f"编码谱面视频 {seconds:.1f}/{info.duration:.1f} 秒",
                       percent=4 + fraction * 95, completed=round(seconds, 1),
                       total=round(info.duration, 1), unit="秒")
            elif line and not line.startswith((
                    "frame=", "fps=", "stream_0_0_q=", "bitrate=", "total_size=",
                    "out_time_ms=", "out_time=", "dup_frames=", "drop_frames=",
                    "speed=", "progress=")):
                error_lines.append(line)
        code = process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    if code != 0:
        detail = "\n".join(error_lines[-12:]).strip() or f"ffmpeg 退出码 {code}"
        raise subprocess.CalledProcessError(code, command, stderr=detail)
    report("谱面视频编码完成", percent=100)
