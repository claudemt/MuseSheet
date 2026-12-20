from __future__ import annotations

import argparse
import bisect
import json
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]

from app.editor.core import inspect
from app.editor.pdf_quality import audit_pdf
from app.score2audio.score import _dyn_of, load
from app.project import config_path, work_dir
from app.project import playback_revisions, read_report, spoken_inputs, write_report
from app.score2audio.config import read_config
from app.storage import sha_file as digest
from app.tools.check_compat import (TEXT_ERRORS, TIMELINE_ERRORS, notation_audit,
                                    range_audit, sanity, text_audit)


def notation(root) -> dict:
    parts = {}
    for part in root.findall('part'):
        marks = []
        for measure in part.findall('measure'):
            number = measure.get('number')
            for element in measure:
                if element.tag not in ('direction', 'note'):
                    continue
                sign = _dyn_of(element)
                if sign:
                    marks.append(dict(measure=number, kind='dynamic', text=sign))
                for item in element.findall('direction-type/words'):
                    if item.text and not sign:
                        marks.append(dict(measure=number, kind='words', text=item.text.strip()))
                for tag in ('wedge', 'metronome', 'octave-shift', 'pedal'):
                    for item in element.findall(f'direction-type/{tag}'):
                        marks.append(dict(measure=number, kind=tag, type=item.get('type'),
                                          number=item.get('number')))
                for tag in ('fermata', 'arpeggiate', 'slur', 'tied', 'tuplet', 'glissando',
                            'slide', 'articulations/*', 'ornaments/*'):
                    for item in element.findall(f'notations/{tag}'):
                        marks.append(dict(measure=number, kind=item.tag, type=item.get('type')))
        parts[part.get('id')] = marks
    return parts


def performance(xml: Path) -> dict:
    score = load(str(xml), unfold=False)
    result = {}
    for pid, part in score.parts.items():
        marks = []
        for item in part.dynamics:
            measure = bisect.bisect_right(score.bars, item.at + 1e-8) - 1
            marks.append(dict(measure=measure + 1, quarter=item.at, end_quarter=item.end,
                              sign=item.sign, staff=item.staff, voice=item.voice))
        pitched = part.voiced()
        result[pid] = dict(marks=marks, note_dynamics=dict(Counter(n.dyn for n in pitched if n.dyn)),
                           pitched_notes=len(pitched),
                           pitched_measures=len({n.measure for n in pitched}),
                           pitched_lyrics=sum(bool(n.lyric) for n in pitched))
    return result


def audit_song(directory: Path, work: Path, config: dict | None = None) -> dict:
    from app.score2audio.score import handclap_instruments, note_delivery

    name = directory.name
    xml = directory / f'{name}.musicxml'
    source = [str(p) for p in directory.glob(f'{name}-orig.*') if p.is_file()]
    report = {'song': name, 'source': source}
    if not xml.is_file():
        report['hard'] = [{'kind': 'missing_musicxml'}]
        return report
    revision = digest(xml)
    root = ET.parse(xml).getroot()
    issues = sanity(root) + notation_audit(root) + text_audit(root) + range_audit(root)
    printed = notation(root)
    playback = performance(xml)
    setup = ((config or {}).get('performances') or {}).get(name, {})
    rhythmic = setup.get('rhythmic_voice') or {}
    descriptors = {p.get('id'): p for p in root.findall('part-list/score-part')}
    for part in root.findall('part'):
        pid = part.get('id')
        claps = handclap_instruments(descriptors.get(pid))
        measures = part.findall('measure')
        planned = set((rhythmic.get(pid) or {}).get('measures') or [])
        unpitched = [m.get('number') for i, m in enumerate(measures, 1) for n in m.findall('note')
                     if i not in planned and n.find('unpitched') is not None and n.find('cue') is None
                     and note_delivery(n, handclaps=claps) not in ('spoken', 'clap')]
        if unpitched:
            issues.append(dict(part=pid, kind='unpitched_playback_review', count=len(unpitched),
                               measures=list(dict.fromkeys(unpitched)),
                               hint='核对说白或节奏音的演奏方式，当前有音高合成不会发出这些音'))
    for pid, marks in printed.items():
        start_count = sum(m['kind'] == 'wedge' and m['type'] in ('crescendo', 'diminuendo') for m in marks)
        audio_count = sum(m['end_quarter'] is not None for m in playback.get(pid, {}).get('marks', []))
        if start_count != audio_count:
            issues.append(dict(part=pid, kind='hairpin_playback_review',
                               written_starts=start_count, played_spans=audio_count))

    pub = read_report(work / 'delivery.json')
    speech = spoken_inputs(config or {}, name)
    revisions = playback_revisions(config or {}, name, speech=speech)
    files = {}
    for ext in ('pdf', 'midi', 'mp3', 'mp4'):
        out = directory / f'{name}.{ext}'
        state = 'missing'
        if out.is_file():
            saved = pub.get(ext)
            if saved is None:
                state = 'stale' if out.stat().st_mtime_ns < xml.stat().st_mtime_ns else 'unverified'
            else:
                matched = (saved.get('score') == revision and saved.get('file') == digest(out)
                           and ('playback' not in saved or saved['playback'] == revisions.get(ext)))
                if ext == 'pdf' and ext in revisions:
                    matched = matched and saved.get('playback') == revisions[ext]
                if ext == 'mp3' and speech and saved.get('scope') != 'preview':
                    matched = matched and 'unavailable' not in speech and saved.get('spoken_inputs') == speech
                if ext == 'mp4':
                    matched = (matched and files.get('mp3') in {'release', 'proof', 'current'}
                               and saved.get('mp3') == (pub.get('mp3') or {}).get('file'))
                state = saved.get('scope', 'current') if matched else 'stale'
        files[ext] = state
    if files['mp3'] == 'release' and speech and 'unavailable' not in speech:
        issues = [item for item in issues if item['kind'] != 'unpitched_playback_review']
    coverage = [item for item in issues if item['kind'] in {'sparse_score_source_review', 'empty_part_source_review'}]
    proof = read_report(work / 'editor-pdf-proof.json')
    findings = proof.get('engraving_findings')
    validation = proof.get('validation')
    engraving = {'state': files['pdf']}
    if (files['pdf'] in {'proof', 'release', 'current'} and proof.get('pdf_sha256') == (pub.get('pdf') or {}).get('file')):
        if isinstance(findings, list) and proof.get('source_sha256') == revision:
            engraving = {'state': 'editor-a4', 'pages': proof.get('pages'), 'findings': findings}
        elif proof.get('dynamics_checked') and proof.get('hairpin_endpoints_equivalent'):
            engraving = {'state': 'native', 'pages': proof.get('pages'), 'checked_hairpins': proof.get('exact_native_hairpins')}
    if isinstance(validation, dict):
        engraving['validation'] = {'ok': validation.get('ok'), 'checks': validation.get('checks'),
                                   'errors': validation.get('errors') or []}
        if not validation.get('ok'):
            issues.append({'kind': 'pdf_validation', 'errors': (validation.get('errors') or [])[:8]})
    if isinstance(findings, list) and findings:
        issues.append({'kind': 'pdf_engraving_findings', 'count': len(findings)})
    hard_kinds = TIMELINE_ERRORS | TEXT_ERRORS | {'pdf_validation'}
    report.update(xml=str(xml), revision=revision, artifacts=files, issues=issues,
                  source_review=coverage, engraving=engraving,
                  audio_review=setup.get('audio_review') or [],
                  hard=[item for item in issues if item['kind'] in hard_kinds],
                  written=printed, playback=playback)
    if speech:
        report['spoken_inputs'] = speech
    if setup.get('vocal_unison'):
        report['vocal_unison'] = setup['vocal_unison']
    return report


def check_song(directory: Path, wash_dir: Path) -> dict:
    name = directory.name
    pdf = directory / f"{name}.pdf"
    xml = directory / f"{name}.musicxml"
    proof_path = wash_dir / name / "editor-pdf-proof.json"
    result = {"song": name, "pdf": str(pdf), "ok": False, "errors": [], "warnings": [], "checks": {}}
    if not pdf.is_file():
        result["errors"].append("missing_pdf")
        return result
    expected_title = name
    if xml.is_file():
        try:
            expected_title = inspect(xml.read_bytes())["header"].get("title") or name
        except Exception as exc:
            result["errors"].append(f"musicxml_invalid:{exc}")
    else:
        result["errors"].append("missing_musicxml")
    findings = []
    if proof_path.is_file():
        try:
            proof = json.loads(proof_path.read_text(encoding="utf-8"))
        except Exception as exc:
            result["errors"].append(f"proof_invalid:{exc}")
            proof = {}
        findings = proof.get("engraving_findings") or []
        if proof.get("pdf_sha256") and xml.is_file() and proof.get("pdf_sha256") != digest(pdf):
            result["errors"].append("pdf_sha256_mismatch")
        if proof.get("source_sha256") and xml.is_file() and proof.get("source_sha256") != digest(xml):
            result["errors"].append("stale_pdf_source_changed")
        if proof.get("renderer") != "editor-a4":
            result["errors"].append("unexpected_renderer")
    else:
        result["errors"].append("missing_pdf_proof")
    audit = audit_pdf(pdf, expected_title=expected_title, engraving_findings=findings)
    result["audit"] = audit
    result["errors"].extend(audit["errors"])
    result["warnings"].extend(audit["warnings"])
    result["checks"] = audit["checks"]
    result["pages"] = audit["pages"]
    result["ok"] = not result["errors"]
    return result


def pdf_main(argv=None):
    parser = argparse.ArgumentParser(description="审查曲目 PDF 的出版级质量")
    parser.add_argument("songs", nargs="*")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = Path(args.root)
    content = root / "content"
    wash_dir = root / "runtime" / "editor" / "wash"
    directories = [content / song for song in args.songs] if args.songs else sorted(
        path for path in content.iterdir() if path.is_dir() and (path / f"{path.name}.pdf").is_file())
    results = []
    for directory in directories:
        if not directory.is_dir():
            results.append({"song": directory.name, "ok": False, "errors": ["missing_song_dir"]})
            continue
        results.append(check_song(directory, wash_dir))
    report = {"ok": all(item["ok"] for item in results), "count": len(results),
              "passed": sum(1 for item in results if item["ok"]),
              "failed": [item["song"] for item in results if not item["ok"]],
              "results": results}
    out = root / "runtime" / "editor" / "pdf-audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"PDF 审查: {report['passed']}/{report['count']} 通过")
        for item in results:
            if item["ok"]:
                print(f"  [OK] {item['song']}  {item.get('pages', 0)} 页")
            else:
                print(f"  [FAIL] {item['song']}: {'; '.join(item['errors'][:6])}")
    return 0 if report["ok"] else 1



def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == 'pdf':
        return pdf_main(args_list[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('song', nargs='?')
    args = parser.parse_args(args_list)
    content = ROOT / 'content'
    directories = sorted(p for p in content.iterdir() if p.is_dir() and not p.name.startswith('.')) \
        if content.is_dir() else []
    if args.song:
        chosen = next((p for p in directories if p.name == args.song), None)
        if chosen is None:
            matches = [p for p in directories if p.name.casefold() == args.song.casefold()]
            chosen = matches[0] if len(matches) == 1 else content / args.song
        directories = [chosen]
    summary = {}
    config = read_config(config_path(ROOT))
    for directory in directories:
        if not directory.is_dir():
            parser.error(f'找不到谱目录 {directory}')
        work = work_dir(ROOT) / 'wash' / directory.name
        try:
            report = audit_song(directory, work, config)
        except (OSError, ValueError, KeyError, ET.ParseError) as exc:
            report = {'song': directory.name, 'hard': [{'kind': 'parse', 'detail': str(exc)}]}
        path = work / 'quality-audit.json'
        write_report(path, report)
        engraving = report.get('engraving') or {}
        summary[directory.name] = dict(hard=len(report['hard']), source_review=len(report.get('source_review') or []),
                                       engraving=engraving.get('state'), engraving_findings=len(engraving['findings'])
                                       if 'findings' in engraving else None, artifacts=report.get('artifacts'), report=str(path))
        print(directory.name, summary[directory.name])
    if not args.song:
        write_report(work_dir(ROOT) / 'wash' / 'quality-summary.json', summary)
    return 0


if __name__ == '__main__':
    sys.exit(main())
