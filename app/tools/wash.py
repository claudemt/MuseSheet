from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path

from app import progress as progress_events
from app.project import playback_revisions, read_report, spoken_inputs, write_report
from app.storage import publish_lock, score_lock, sha_file as digest, write_atomic
from app.score2audio.spoken import mixed_snapshot
from app.score2audio.config import config_revision, read_config
from app.project import config_path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CONTENT = os.environ.get("MUSESHEET_CONTENT_DIR", os.path.join(ROOT, "content"))
WASH = os.environ.get("MUSESHEET_WASH_DIR", os.path.join(ROOT, "runtime", "editor", "wash"))
PY = sys.executable
CONFIG = Path(os.environ.get("MUSESHEET_CONFIG_PATH") or config_path(Path(ROOT)))
ARTIFACTS = ("xml", "pdf", "midi", "mp3")
RENDER_LOCK_ROOT = Path(ROOT) / "runtime" / "editor" / "wash"


def song_names():
    directory = Path(CONTENT)
    return sorted(path.name for path in directory.iterdir() if path.is_dir() and not path.name.startswith(".")) \
        if directory.is_dir() else []


def song_dir(song: str) -> str:
    directory = Path(CONTENT)
    exact = directory / song
    chosen = None
    if directory.is_dir():
        entries = [entry for entry in directory.iterdir() if entry.is_dir() and not entry.name.startswith(".")]
        chosen = next((entry for entry in entries if entry.name == song), None)
        if chosen is None:
            matches = [entry for entry in entries if entry.name.casefold() == song.casefold()]
            if len(matches) == 1:
                chosen = matches[0]
    if chosen is not None:
        return str(chosen)
    if not exact.is_dir():
        sys.exit(f"找不到 content/{song}/；可用：{', '.join(song_names())}")
    return str(exact)


def paths(song: str):
    d = song_dir(song)
    canonical = Path(d).name

    def artifact(suffix):
        expected = Path(d) / f"{canonical}{suffix}"
        if expected.exists():
            return str(expected)
        names = [entry for entry in Path(d).iterdir() if entry.is_file()
                 and entry.name.casefold() == expected.name.casefold()]
        return str(names[0]) if len(names) == 1 else str(expected)

    midi_in = None
    for ext in (".mid", ".midi", ".MID", ".MIDI"):
        cand = artifact("-orig" + ext)
        if os.path.exists(cand):
            midi_in = cand
            break
    return {
        "dir": d,
        "xml": artifact(".musicxml"),
        "orig": artifact("-orig.pdf"),
        "orig_png": artifact("-orig.png"),
        "orig_sib": artifact("-orig.sib"),
        "orig_midi": midi_in or artifact("-orig.mid"),
        "pdf": artifact(".pdf"),
        "mp3": artifact(".mp3"),
        "mp4": artifact(".mp4"),
        "midi": artifact(".midi"),
        "work": os.path.join(WASH, canonical),
    }


def run(cmd, cwd=None):
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd or ROOT).returncode


def export_midi(xml, out):
    return run([PY, "-m", "app.score2audio", "midi", xml, "-o", out, "-c", str(CONFIG)], cwd=ROOT)


def cmd_status(_a):
    config = read_config(CONFIG)
    songs = song_names()
    if not songs:
        print("尚无曲目")
    for song in songs:
        p = paths(song)
        published = read_report(Path(p["work"]) / "delivery.json")
        score = Path(p["xml"])
        current = digest(score) if score.is_file() and published else None
        speech = spoken_inputs(config, song)
        revisions = playback_revisions(config, song, speech=speech)
        marks = []
        for key, label in (("xml", "musicxml"), ("orig", "-orig.pdf"), ("orig_midi", "-orig.mid"),
                           ("pdf", "pdf"), ("mp3", "mp3"), ("midi", "midi"), ("mp4", "mp4")):
            state = "有" if os.path.exists(p[key]) else "缺"
            if state == "有" and key in ("pdf", "midi", "mp3", "mp4") and score.is_file():
                f = Path(p[key])
                saved = published.get(key)
                if saved:
                    stale = (saved.get("score") != current or saved.get("file") != digest(f)
                             or ("playback" in saved and saved["playback"] != revisions.get(key)))
                    if key == "pdf" and key in revisions:
                        stale = stale or saved.get("playback") != revisions[key]
                    if key == "mp3" and speech and saved.get("scope") != "preview":
                        stale = stale or "unavailable" in speech or saved.get("spoken_inputs") != speech
                    if key == "mp4":
                        stale = stale or saved.get("mp3") != (published.get("mp3") or {}).get("file")
                    labels = {"proof": "校样已核", "preview": "排练试听"}
                    state = "旧谱/改动" if stale else labels.get(saved.get("scope"), "已核")
                elif f.stat().st_mtime_ns < score.stat().st_mtime_ns:
                    state = "旧谱"
                else:
                    state = "有(待核)"
            marks.append(f"{label}:{state}")
        if os.path.exists(p["orig_png"]):
            marks.append("-orig.png:有")
        if os.path.exists(p["orig_sib"]):
            marks.append("-orig.sib:有（待可脚本读取副本）")
        print(f"{song:24s} " + "  ".join(marks))
    return 0


def cmd_new(a):
    d = os.path.join(CONTENT, a.song)
    os.makedirs(d, exist_ok=True)
    print("已建 content/%s/" % a.song)
    print("请放入原件（三选一）：%s-orig.pdf（必需，扫描/矢量谱）；或 %s-orig.mid（MIDI 源）；"
          "或 %s.musicxml（PhotoScore 等粗谱）" % (a.song, a.song, a.song))
    print("放好后告诉 AI，或自行跑：import（MIDI/粗谱）/ extract（矢量 PDF）→ inspect → fix → publish")
    return 0


def cmd_import(a):
    p = paths(a.song)
    with score_lock(Path(p["work"])):
        return _import_score(a, p)


def _import_score(a, p):
    if os.path.exists(p["xml"]):
        print("已有权威谱 %s，跳过 import（如需重建请先移走它）" % p["xml"])
        return 0
    import shutil
    if a.src:
        from app.editor.importing import normalize_musicxml

        source = Path(a.src)
        try:
            result = normalize_musicxml(source.read_bytes(), source.name)
        except ValueError as error:
            sys.exit(f"无法导入 {a.src}：{error}")
        write_atomic(Path(p["xml"]), result.xml)
        print("已整理并导入 %s → %s（曲名：%s）" % (a.src, p["xml"], result.title))
        return 0
    if not os.path.exists(p["orig_midi"]):
        sys.exit(f"未找到 MIDI 原件：请放 {p['orig_midi']}，或用 --src 指定 MusicXML")
    work = os.path.join(p["work"], "from_midi")
    os.makedirs(work, exist_ok=True)
    tmp = os.path.join(work, "from_midi.musicxml")
    rc = run([PY, "-m", "app.tools.score_review", "import-midi", p["orig_midi"], "-o", tmp])
    if rc:
        return rc
    shutil.copyfile(tmp, p["xml"])
    print("初谱已建：%s（MIDI 导入为量化记谱，务必按原音频/原谱复核时值、连音、力度）" % p["xml"])
    return 0


def cmd_extract(a):
    p = paths(a.song)
    if not os.path.exists(p["orig"]):
        sys.exit(f"缺少 {p['orig']}；extract 需要原谱 PDF")
    calib = a.calib or os.path.join(p["dir"], "calib.json")
    cmd = [PY, "-m", "app.tools.omr.extract", p["orig"],
           "-o", p["xml"], "--work", os.path.join(p["work"], "omr_work")]
    if os.path.exists(calib):
        cmd += ["--calib", calib]
    else:
        print("未找到 calib.json，用 omrconf 默认标定；新谱建议先跑 python -m app.tools.omr.calibrate")
    with score_lock(Path(p["work"])):
        return run(cmd)


def cmd_inspect(a):
    p = paths(a.song)
    if not os.path.exists(p["xml"]):
        sys.exit(f"缺少 {p['xml']}；先跑 python -m app.tools.wash import（MIDI/粗谱）或 extract（矢量 PDF）建初谱")
    os.makedirs(p["work"], exist_ok=True)
    rc = 0
    if os.path.exists(p["orig"]):
        rc |= run([PY, "-m", "app.tools.pdf_crosscheck",
                   p["xml"], p["orig"], "-o", os.path.join(p["work"], "crosscheck"),
                   "--crops"])
    else:
        print("无 -orig.pdf（MIDI/MusicXML 源），跳过矢量比对，只出逐音核对表")
    rc |= run([PY, "-m", "app.tools.score_review", "table",
               p["xml"], "-o", os.path.join(p["work"], "review")])
    print("\n下一步：看 runtime/editor/wash/%s/ 的核对结果（crosscheck 裁切图/逐音表），"
          "把确认的错音填进 runtime/editor/wash/%s/review/fixes.csv，再跑 fix。"
          % (a.song, a.song))
    return rc


def cmd_fix(a):
    p = paths(a.song)
    fixes = a.fixes or os.path.join(p["work"], "review", "fixes.csv")
    if not os.path.exists(fixes):
        sys.exit(f"找不到修正表 {fixes}；先跑 inspect 并填写 fixes.csv")
    with score_lock(Path(p["work"])):
        return run([PY, "-m", "app.tools.score_review", "apply",
                    p["xml"], fixes, "-o", p["xml"]])


def cmd_scan(a):
    p = paths(a.song)
    source = p["orig"] if os.path.isfile(p["orig"]) else p["orig_png"]
    if not os.path.isfile(source):
        sys.exit(f"请放入 {p['orig']} 或 {p['orig_png']}")
    rc = run([PY, "-m", "app.tools.pdf_crosscheck", "scan", source,
              "-o", os.path.join(p["work"], "scan")])
    if os.path.exists(p["xml"]):
        cmd = [PY, "-m", "app.tools.check_compat", p["xml"],
               "--analysis-out", os.path.join(p["work"], "music_analysis.json")]
        rc |= run(cmd)
    print(f"\n查看 {os.path.join(p['work'], 'scan')} 的原件图，按小节复核 MusicXML。")
    return rc


def cmd_layout(a):
    p = paths(a.song)
    with score_lock(Path(p["work"])):
        return run([PY, "-m", "app.tools.normalize_layout", p["xml"], "--apply"])


def cmd_check(a):
    p = paths(a.song)
    with _renderer_lock():
        return run([PY, "-m", "app.tools.check_compat", p["xml"],
                    "-o", os.path.join(p["work"], "compat")])


def cmd_midi(a):
    return _export_one(a, "midi")


def cmd_pdf(a):
    if getattr(a, "editor_staves", None) is not None:
        return _export_filtered_pdf(a)
    return _export_one(a, "pdf")


def _snapshot(p, target, expected=None):
    source = Path(p["xml"])
    with score_lock(Path(p["work"])):
        if not source.is_file():
            raise ValueError(f"缺少 {source}")
        shutil.copyfile(source, target)
        revision = digest(target)
        if expected is not None and revision != expected:
            raise ValueError("权威谱已有改动，请重新打开或保存后导出。")
    return revision


def _renderer_lock():
    wait = os.environ.get("MUSESHEET_WAIT_FOR_RENDERER") == "1"
    if wait:
        print("等待独占刻谱或渲染槽位…", flush=True)
    return publish_lock(RENDER_LOCK_ROOT, timeout=600 if wait else 2)


def _export_one(a, kind):
    p = paths(a.song)
    work = Path(p["work"])
    work.mkdir(parents=True, exist_ok=True)
    emit = progress_events.emitter()
    needs_renderer = kind == "midi"
    renderer = _renderer_lock() if needs_renderer else nullcontext()
    with renderer, tempfile.TemporaryDirectory(prefix=f"{kind}-", dir=work, ignore_cleanup_errors=True) as staging:
        folder = Path(staging)
        snapshot = folder / Path(p["xml"]).name
        revision = _snapshot(p, snapshot, getattr(a, "expected_source", None))
        config_hash = config_revision(CONFIG)
        emit(kind, "正在生成 MIDI" if kind == "midi" else "正在排版 A4 PDF", percent=2)
        rc = _check_publish({**p, "xml": str(snapshot)}, folder / "check")
        if rc:
            return rc
        artifact = folder / Path(p[kind]).name
        if kind == "midi":
            rc = export_midi(str(snapshot), str(artifact))
        else:
            emit(kind, "正在打印 A4 谱页", percent=25)
            rc = _engrave_editor_pdf(snapshot, artifact, folder / "pdf-proof.json",
                                     hide_empty_staves=_hide_empty_staves(a.song))
        if rc:
            return rc
        emit(kind, "正在校验并更新成品", percent=95)
        with score_lock(work):
            if digest(Path(p["xml"])) != revision or config_revision(CONFIG) != config_hash:
                raise ValueError("权威谱或配置在导出期间有改动，已保留现有成品。")
            _promote_single(artifact, Path(p[kind]), lambda: record_delivery(
                p, (kind,), scope="proof" if kind == "pdf" else "release",
                pdf_layout="editor-a4" if kind == "pdf" else None))
        if kind == "pdf":
            shutil.copy2(folder / "pdf-proof.json", work / "editor-pdf-proof.json")
        emit(kind, "PDF 导出完成" if kind == "pdf" else "MIDI 导出完成", percent=100, active=False)
    return 0


def _export_filtered_pdf(a):
    p = paths(a.song)
    work = Path(p["work"])
    work.mkdir(parents=True, exist_ok=True)
    emit = progress_events.emitter()
    stage = Path(tempfile.mkdtemp(prefix="print-", dir=work))
    source = stage / Path(p["xml"]).name
    revision = _snapshot(p, source, a.expected_source)
    artifact = stage / Path(p["pdf"]).name
    emit("pdf", "正在排版所选谱表 PDF", percent=5)
    rc = _check_publish({**p, "xml": str(source)}, stage / "check")
    if not rc:
        emit("pdf", "正在打印所选谱表 A4 谱页", percent=30)
        rc = _engrave_editor_pdf(source, artifact, stage / "pdf-proof.json", a.editor_staves,
                                 hide_empty_staves=_hide_empty_staves(Path(p["xml"]).stem))
    if rc:
        return rc
    emit("pdf", "PDF 暂存完成", percent=100, active=False)
    write_report(stage / "stage.json", {"input": revision, "files": {"pdf": digest(artifact)}})
    print("所选谱表的 A4 校样暂存通过：", stage)
    return 0


def _hide_empty_staves(song):
    config = read_config(CONFIG)
    canonical = Path(song_dir(song)).name
    engraving = ((config.get("performances") or {}).get(canonical) or {}).get("engraving")
    return bool(engraving.get("hide_empty_staves")) if isinstance(engraving, dict) else False


def _engrave_editor_pdf(source, output, proof_path, visible_staves=None, *, hide_empty_staves=None):
    from app.editor.printing import render_a4_pdf

    try:
        render_a4_pdf(source, output, proof_path, visible_staves, hide_empty_staves=hide_empty_staves)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f"编辑器 A4 PDF 打印失败：{exc}", file=sys.stderr)
        return 1
    return 0


def _check_publish(p, output=None):
    return run([PY, "-m", "app.tools.check_compat", p["xml"], "--publish",
                "-o", str(output or (Path(p["work"]) / "publish-check"))])




def record_delivery(p, keys, *, scope="release", speech=None, pdf_layout=None, audio_hash=None):
    path = Path(p["work"]) / "delivery.json"
    deliveries = read_report(path)
    revision = digest(Path(p["xml"]))
    config = read_config(CONFIG)
    song = Path(p["xml"]).stem
    if "mp3" in keys:
        current_speech = spoken_inputs(config, song)
        if "unavailable" in current_speech or current_speech != (speech or {}):
            raise ValueError("外部说白在交付时有改动")
    playback = playback_revisions(config, song, speech=speech)
    for key in keys:
        deliveries[key] = dict(score=revision, file=digest(Path(p[key])), scope=scope)
        if key == "pdf" and pdf_layout:
            deliveries[key]["layout"] = pdf_layout
        if key in playback:
            deliveries[key]["playback"] = playback[key]
        if key == "mp3" and speech:
            deliveries[key]["spoken_inputs"] = speech
        if key == "mp4":
            deliveries[key]["mp3"] = audio_hash
    pending = path.with_suffix(".pending")
    write_report(pending, deliveries)
    os.replace(pending, path)


def _promote(p, staging):
    stage = read_report(staging / "stage.json")
    old_revision = stage.get("input"), stage.get("config")
    if (digest(Path(p["xml"])), config_revision(CONFIG)) != old_revision:
        print("权威谱或配置在暂存后有改动，需要以当前版本重新验收。", file=sys.stderr)
        return 1
    speech = stage.get("spoken_inputs") or {}
    song = Path(p["xml"]).stem
    if spoken_inputs(read_config(CONFIG), song) != speech or "unavailable" in speech:
        print("外部说白在暂存后有改动，需要重新混音和验收。", file=sys.stderr)
        return 1
    if speech:
        proof = staging / "mix-inputs.json"
        if (not proof.is_file() or digest(proof) != stage.get("mix_inputs_sha256")
                or mixed_snapshot(read_report(proof)) != speech):
            print("外部说白与暂存混音记录不匹配。", file=sys.stderr)
            return 1
    staged = {key: staging / Path(p[key]).name for key in ARTIFACTS}
    if any(not f.is_file() or digest(f) != stage["files"].get(key) for key, f in staged.items()):
        print("暂存文件与验收记录不匹配。", file=sys.stderr)
        return 1
    backup = staging / "previous-delivery"
    backup.mkdir(exist_ok=True)
    pending = {key: staging / ("delivery-" + file.name)
               for key, file in staged.items()}
    previous = {}
    for key, file in staged.items():
        shutil.copy2(file, pending[key])
        if os.path.isfile(p[key]):
            previous[key] = backup / Path(p[key]).name
            shutil.copy2(p[key], previous[key])
    if (digest(Path(p["xml"])), config_revision(CONFIG)) != old_revision:
        print("权威谱或配置在准备交付时有改动，已保留现有成品。", file=sys.stderr)
        return 1
    if spoken_inputs(read_config(CONFIG), song) != speech:
        print("外部说白在准备交付时有改动，已保留现有成品。", file=sys.stderr)
        return 1
    published = []
    try:
        for key, file in pending.items():
            os.replace(file, p[key])
            published.append(key)
        record_delivery(p, ("pdf", "midi", "mp3"), speech=speech, pdf_layout=stage.get("pdf_layout"))
    except (OSError, ValueError):
        for key in reversed(published):
            os.replace(p[key], pending[key])
            if key in previous:
                shutil.copy2(previous[key], p[key])
        raise
    print("交付完成：", p["dir"])
    return 0


def cmd_publish(a):
    if a.run or a.stage_only:
        with _renderer_lock():
            return _publish(a)
    return _publish(a)


def _audio_workers(config=None):
    raw = os.environ.get("MUSESHEET_MP3_WORKERS")
    value = raw if raw not in (None, "") else ((config or {}).get("workers") if isinstance(config, dict) else None)
    try:
        requested = int(value) if value not in (None, "") else 4
    except (TypeError, ValueError):
        requested = 4
    return max(1, min(8, requested))


def cmd_audio(a):
    import yaml

    from app.editor.playback import score_lanes
    from app.score2audio.audio_selection import validate
    from app.score2audio.cli import _cfg
    from app.score2audio.pipeline import run as audio_pipeline

    emit = progress_events.emitter()
    p = paths(a.song)
    work = Path(p["work"])
    with _renderer_lock():
        work.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix="audio-", dir=work))
        source = staging / Path(p["xml"]).name
        emit("audio", "正在校验分声部音频选择", percent=2)
        revision = _snapshot(p, source, a.expected_source)
        config_hash = config_revision(CONFIG)
        if a.expected_config is not None and config_hash != a.expected_config:
            raise ValueError("播放配置已更新。")
        config = _cfg(CONFIG)
        choices = validate({"tracks": a.audio_plan}, score_lanes(source, config))
        config["_editor_audio"] = choices
        config["workers"] = _audio_workers(config)
        rendering_config = staging / "mix.yaml"
        rendering_config.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
        if _check_publish({**p, "xml": str(source)}, output=staging / "compat"):
            return 1
        output = staging / Path(p["mp3"]).name
        report = audio_pipeline(str(source), str(staging / "render"), str(rendering_config), str(output),
                                workers=0, progress=progress_events.emitter(4, 92, prefix="分声部 · "))
        if report.get("status") not in ("ok", "ok-with-warnings") or not output.is_file():
            emit("audio", "分声部音频渲染失败", percent=100, active=False)
            return 1
        emit("audio", "正在暂存分声部音频", percent=98)
        write_report(staging / "stage.json", dict(input=revision, config=config_hash, audio=choices,
                     files={"mp3": digest(output)}))
        print("分声部导出暂存通过：", staging)
        emit("audio", "分声部音频暂存完成", percent=100, active=False)
    return 0


def _replace_with_retry(source, destination):
    for attempt in range(8):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.25 * (attempt + 1))


def _promote_single(artifact, destination, record):
    previous = artifact.parent / ("previous-" + destination.name)
    if destination.is_file():
        shutil.copy2(destination, previous)
    _replace_with_retry(artifact, destination)
    try:
        record()
    except (OSError, ValueError):
        if previous.is_file():
            os.replace(previous, destination)
        else:
            destination.unlink()
        raise


def _render_mp3(p, source, revision, config_hash, output, *, reuse=False, progress=None):
    from app.score2audio.pipeline import run as audio_pipeline
    from app.score2audio.cli import _cfg
    import yaml

    render_dir = output.parent / "render"
    config = _cfg(CONFIG)
    config["workers"] = _audio_workers(config)
    run_config = output.parent / "audio.yaml"
    run_config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    speech = spoken_inputs(config, source.stem)
    with _renderer_lock():
        with score_lock(Path(p["work"])):
            _check_media_source(p, revision, config_hash)
            if reuse and _matching_mp3(p, revision, config, source.stem):
                return
        report = audio_pipeline(str(source), str(render_dir), str(run_config), str(output),
                                workers=0, progress=progress)
        if report.get("status") not in ("ok", "ok-with-warnings") or not output.is_file():
            raise ValueError("MP3 渲染失败，详见任务日志。")
        if progress:
            progress("package", "正在校验并更新 MP3 交付文件", percent=99)
        with score_lock(Path(p["work"])):
            _check_media_source(p, revision, config_hash)
            if spoken_inputs(read_config(CONFIG), source.stem) != speech:
                raise ValueError("外部说白已更新，请重新导出。")
            _promote_single(output, Path(p["mp3"]), lambda: record_delivery(p, ("mp3",), speech=speech))


def _check_media_source(p, revision, config_hash):
    if digest(Path(p["xml"])) != revision or config_revision(CONFIG) != config_hash:
        raise ValueError("乐谱或播放配置已更新，请重新导出。")


def cmd_mp3(a):
    emit = progress_events.emitter()
    p = paths(a.song)
    work = Path(p["work"])
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mp3-", dir=work, ignore_cleanup_errors=True) as staging:
        folder = Path(staging)
        source = folder / Path(p["xml"]).name
        emit("mp3", "正在校验乐谱与播放配置", percent=1)
        revision = _snapshot(p, source, a.expected_source)
        _render_mp3(p, source, revision, config_revision(CONFIG), folder / Path(p["mp3"]).name,
                    progress=emit)
    return 0


def _matching_mp3(p, revision, config, song):
    report = read_report(Path(p["work"]) / "delivery.json")
    entry = report.get("mp3") or {}
    audio = Path(p["mp3"])
    speech = spoken_inputs(config, song)
    if (audio.is_file() and entry.get("score") == revision and "unavailable" not in speech
            and entry.get("spoken_inputs", {}) == speech
            and entry.get("playback") == playback_revisions(config, song, speech=speech)["mp3"]):
        checksum = digest(audio)
        if entry.get("file") == checksum:
            return checksum
    return None


def cmd_mp4(a):
    from app.editor.printing import render_a4_pdf
    from app.editor.video import render_score_video
    from app.score2audio.cli import _cfg, load_performance

    emit = progress_events.emitter()
    p = paths(a.song)
    song = Path(p["xml"]).stem
    work = Path(p["work"])
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mp4-", dir=work, ignore_cleanup_errors=True) as staging:
        folder = Path(staging)
        source = folder / Path(p["xml"]).name
        emit("mp4", "正在校验乐谱与播放配置", percent=1)
        revision = _snapshot(p, source, a.expected_source)
        config_hash = config_revision(CONFIG)
        config = _cfg(CONFIG)
        snapshot_mp3 = folder / "audio.mp3"
        pdf = folder / "score.pdf"
        print("正在打印 PDF 谱页并定位唱词…", flush=True)
        emit("pdf", "正在排版带唱词定位的 A4 谱页", percent=2)
        systems = render_a4_pdf(source, pdf, folder / "pdf-proof.json", cursor=True,
                                hide_empty_staves=_hide_empty_staves(song))
        emit("pdf", "谱页与唱词定位完成", percent=18)
        with score_lock(work):
            _check_media_source(p, revision, config_hash)
            audio_hash = _matching_mp3(p, revision, config, song)
        if not audio_hash:
            print("正在生成当前版本的 MP3…", flush=True)
            emit("mp3", "正在生成当前版本的 MP3", percent=19)
            _render_mp3(p, source, revision, config_hash, folder / Path(p["mp3"]).name, reuse=True,
                        progress=progress_events.emitter(19, 50, prefix="MP3 · "))
        else:
            print("复用当前版本的 MP3。", flush=True)
            emit("mp3", "复用当前版本的 MP3", percent=69)
        emit("audio", "正在核对音轨与谱面版本", percent=70)
        with score_lock(work):
            _check_media_source(p, revision, config_hash)
            audio_hash = _matching_mp3(p, revision, config, song)
            if not audio_hash:
                raise ValueError("未找到与当前谱面和播放配置一致的 MP3。")
            shutil.copyfile(p["mp3"], snapshot_mp3)
            if digest(snapshot_mp3) != audio_hash:
                raise ValueError("MP3 已更新，请重新导出。")
        artifact = folder / Path(p["mp4"]).name
        score = load_performance(str(source), config)
        emit("video", "正在准备谱面视频", percent=72)
        render_score_video(pdf, snapshot_mp3, artifact, score, systems,
                           progress=progress_events.emitter(72, 26))
        emit("video", "正在校验并更新 MP4 交付文件", percent=99)
        with score_lock(work):
            _check_media_source(p, revision, config_hash)
            if _matching_mp3(p, revision, config, song) != audio_hash:
                raise ValueError("MP3 已更新，请重新导出。")
            _promote_single(artifact, Path(p["mp4"]),
                            lambda: record_delivery(p, ("mp4",), audio_hash=audio_hash))
    emit("video", "谱面视频导出完成", percent=100, active=False)
    return 0


def _publish(a):
    p = paths(a.song)
    work = Path(p["work"])
    work.mkdir(parents=True, exist_ok=True)
    expected = getattr(a, "expected_source", None)
    if a.from_stage:
        if not a.run or a.stage_only or a.parts or Path(a.from_stage).name != a.from_stage or not a.from_stage.startswith("publish-"):
            sys.exit("暂存发布用 --run --from-stage publish-…")
        staging = work / a.from_stage
        with score_lock(work):
            if expected is not None and read_report(staging / "stage.json").get("input") != expected:
                raise ValueError("暂存任务与请求的谱版不一致。")
            return _promote(p, staging)

    if not a.run and not a.stage_only:
        with tempfile.TemporaryDirectory(prefix="preflight-", dir=work) as temporary:
            return _prepare_publish(a, p, Path(temporary))
    staging = Path(tempfile.mkdtemp(prefix="publish-", dir=work))
    return _prepare_publish(a, p, staging)


def _prepare_publish(a, p, staging):
    from app.score2audio.cli import _cfg
    from app.score2audio.pipeline import preflight

    input_dir = staging / "input"
    input_dir.mkdir()
    source = input_dir / Path(p["xml"]).name
    source_hash = _snapshot(p, source, getattr(a, "expected_source", None))
    config_hash = config_revision(CONFIG)
    rc = _check_publish({**p, "xml": str(source)})
    if rc:
        return rc
    config = _cfg(CONFIG)
    failures = preflight(str(source), config)["errors"]
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    if not a.run and not a.stage_only:
        print("[dry-run] 节拍及渲染预检通过。加 --run 交付，或加 --stage-only 生成独立校样和音频验收。")
        return 0

    speech = spoken_inputs(config, Path(p["xml"]).stem)
    if "unavailable" in speech:
        print(f"外部说白输入不可用：{speech['unavailable']}", file=sys.stderr)
        return 1
    staged = {key: str(staging / Path(p[key]).name) for key in ARTIFACTS}
    shutil.copyfile(source, staged["xml"])
    rc = 0
    if speech and digest(Path(staged["xml"])) != source_hash:
        print("请先统一权威谱版式并用该 MusicXML 重新绑定说白审核。", file=sys.stderr)
        return 1
    rc = _engrave_editor_pdf(staged["xml"], staged["pdf"], staging / "pdf-proof.json",
                             hide_empty_staves=_hide_empty_staves(a.song))
    if not rc:
        rc = export_midi(staged["xml"], staged["midi"])
    if not rc:
        cmd = [PY, "-m", "app.tools.score_review", "rebuild", staged["xml"], "--mp3", staged["mp3"],
               "--output", str(staging), "--run"]
        if a.parts:
            cmd += ["--parts", a.parts]
        rc = run(cmd)
    if rc:
        return rc
    render_dir = Path(p["work"]) / "render"
    report = read_report(render_dir / "report.json")
    if report.get("status") not in ("ok", "ok-with-warnings") or report.get("mp3") != staged["mp3"]:
        print("需要当前暂存音频的完整验收报告。", file=sys.stderr)
        return 1
    for name in ("report.json", "report.md", "verify.json", "vocal_qa.json"):
        f = render_dir / name
        if f.is_file():
            shutil.copy2(f, staging / f.name)
    speech_proof = {}
    if speech:
        ledger = render_dir / "mix-inputs.json"
        if (not ledger.is_file() or mixed_snapshot(read_report(ledger)) != speech
                or spoken_inputs(read_config(CONFIG), Path(p["xml"]).stem) != speech):
            print("实际混入的说白与验收输入不一致，暂存已停止。", file=sys.stderr)
            return 1
        shutil.copy2(ledger, staging / ledger.name)
        speech_proof.update(spoken_inputs=speech, mix_inputs_sha256=digest(staging / ledger.name))
    if any(not Path(file).is_file() or Path(file).stat().st_size == 0 for file in staged.values()):
        print("暂存交付件不全。", file=sys.stderr)
        return 1
    write_report(staging / "stage.json", dict(input=source_hash, config=config_hash,
                 pdf_layout="editor-a4",
                 files={key: digest(Path(file)) for key, file in staged.items()}, **speech_proof))
    if a.stage_only:
        print("暂存验收通过：", staging)
        return 0
    with score_lock(Path(p["work"])):
        return _promote(p, staging)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("new", cmd_new), ("import", cmd_import), ("extract", cmd_extract),
                     ("scan", cmd_scan), ("layout", cmd_layout), ("check", cmd_check),
                     ("inspect", cmd_inspect), ("fix", cmd_fix), ("midi", cmd_midi), ("pdf", cmd_pdf),
                     ("audio", cmd_audio), ("mp3", cmd_mp3), ("mp4", cmd_mp4),
                     ("publish", cmd_publish)):
        p = sub.add_parser(name)
        p.add_argument("song")
        if name == "import":
            p.add_argument("--src", default=None, help="直接指定 MusicXML 粗谱路径")
        if name == "extract":
            p.add_argument("--calib", default=None)
        if name == "fix":
            p.add_argument("--fixes", default=None)
        if name in {"midi", "pdf", "publish", "audio", "mp3", "mp4"}:
            p.add_argument("--expected-source", help="要求与指定 SHA-256 的权威谱一致")
        if name == "audio":
            p.add_argument("--audio-plan", type=json.loads, required=True)
            p.add_argument("--expected-config")
        if name == "pdf":
            p.add_argument("--editor-staves", type=json.loads, help=argparse.SUPPRESS)
        if name == "publish":
            p.add_argument("--parts", default=None)
            p.add_argument("--run", action="store_true", help="真正重渲；默认 dry-run")
            p.add_argument("--stage-only", action="store_true", help="运行验收并保留暂存结果")
            p.add_argument("--from-stage", help="发布先前验收通过的暂存目录名")
        p.set_defaults(fn=fn)
    audit = sub.add_parser("audit", help="生成指定曲目或全库的审阅资料")
    audit.add_argument("song", nargs="?")
    audit.set_defaults(fn=lambda a: run([PY, "-m", "app.tools.quality_audit"]
                                        + ([a.song] if a.song else [])))
    sub.add_parser("status").set_defaults(fn=cmd_status)
    a = ap.parse_args()
    try:
        return a.fn(a)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
