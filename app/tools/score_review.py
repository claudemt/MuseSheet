from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

from app.project import config_path

CONTENT = os.path.join(ROOT, "content")
OUTPUT = os.path.join(ROOT, "runtime", "editor", "review")
MS3 = os.path.join(ROOT, "runtime", "assets", "bin", "MuseScore3_Portable", "bin", "MuseScore3.exe")
MS3_APPDATA = os.path.join(ROOT, "runtime", "assets", "bin", "ms3_appdata")
MS3_STYLE = os.path.join(ROOT, "runtime", "assets", "musescore_style.mss")

CONFIG = os.environ.get("MUSESHEET_CONFIG_PATH", str(config_path(Path(ROOT))))

from app.storage import sha_file as _file_sha256
from app.tools.native_engraving import (
    _align_opening_expression, _apply_native_engraving, _dynamic_text_value, _inject_style,
    _mark_native_lyrics, _ms3_display_copy, _ms3_unshift_ottava_voices, _pdf_proof,
    _restore_native_lyrics, _run_ms3, _share_chord_articulations,
)

PART_ROLE = {"P1": "soprano", "P2": "tenor", "P3": "baritone",
             "P4": "bass", "P5": "piano"}

ROLE_KEYWORDS = (
    ("soprano", ("soprano", "女高", "sop")),
    ("alto", ("alto", "女中", "contralto")),
    ("tenor", ("tenor", "男高")),
    ("baritone", ("baritone", "男中")),
    ("bass", ("bass", "男低")),
    ("piano", ("piano", "钢琴", "accompan", "keyboard")),
)
ROLE_CN = {"soprano": "女高 Soprano", "alto": "女中 Alto",
           "tenor": "男高 Tenor", "baritone": "男中 Baritone",
           "bass": "男低 Bass", "piano": "钢琴 Piano",
           "unknown": "未知声部"}


def norm_role(pid: str, name: str) -> str:
    if pid in PART_ROLE:
        return PART_ROLE[pid]
    s = (pid + " " + (name or "")).lower()
    for key, kws in ROLE_KEYWORDS:
        if any(k in s for k in kws):
            return key
    return "unknown"


RANGE = {
    "soprano": (55, 84),
    "alto": (50, 79),
    "tenor": (48, 79),
    "baritone": (40, 69),
    "bass": (36, 67),
    "piano": (21, 108),
    "unknown": (21, 108),
}

STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
FLAT = {0: "C", 1: "Db", 2: "D", 3: "Eb", 4: "E", 5: "F", 6: "Gb",
        7: "G", 8: "Ab", 9: "A", 10: "Bb", 11: "B"}


@dataclass
class Note:
    part: str
    part_name: str
    role: str
    measure: int
    idx: int
    staff: str
    voice: str
    midi: int
    step: str
    alter: int
    octave: int
    pitch: str
    duration: int
    ntype: str
    lyric: str
    chord: bool
    grace: bool
    divisions: int
    flags: list = field(default_factory=list)

    @property
    def level(self):
        if any(l == "HIGH" for l, _ in self.flags):
            return "HIGH"
        if any(l == "MED" for l, _ in self.flags):
            return "MED"
        if self.flags:
            return "LOW"
        return ""


def _pitch_name(step: str, alter: int, octave: int) -> str:
    acc = "#" * alter if alter > 0 else "b" * (-alter)
    return f"{step}{acc}{octave}"


def parse_score(xml_path: str):
    tree = ET.parse(xml_path)
    root = tree.getroot()
    part_names = {}
    for sp in root.findall("./part-list/score-part"):
        part_names[sp.get("id")] = sp.findtext("part-name") or sp.get("id")

    notes = []
    bars_meta = []
    for part in root.findall("part"):
        pid = part.get("id")
        divisions = 1
        beats, beat_type = 4, 4
        for mi, m in enumerate(part.findall("measure"), 1):
            num = m.get("number")
            try:
                mnum = int(num)
            except (TypeError, ValueError):
                mnum = mi
            attrs = m.find("attributes")
            if attrs is not None:
                d = attrs.findtext("divisions")
                if d:
                    divisions = int(float(d))
                t = attrs.find("time")
                if t is not None and t.findtext("beats") and t.findtext("beat-type"):
                    beats = int(float(t.findtext("beats")))
                    beat_type = int(float(t.findtext("beat-type")))
            expected = int(round(beats * 4.0 / beat_type * divisions))
            bars_meta.append({"part": pid, "measure": mnum,
                              "beats": beats, "beat_type": beat_type,
                              "divisions": divisions, "expected": expected})

            groups = defaultdict(int)
            has_forward = m.find("forward") is not None
            pitch_i = 0
            for n in m.findall("note"):
                dur_s = n.findtext("duration")
                dur = int(float(dur_s)) if dur_s else 0
                staff = n.findtext("staff") or "1"
                voice = n.findtext("voice") or "1"
                chord = n.find("chord") is not None
                grace = n.find("grace") is not None
                if not chord and not grace and dur:
                    groups[(staff, voice)] += dur

                pi = n.find("pitch")
                if pi is None:
                    continue
                step = pi.findtext("step")
                oct_s = pi.findtext("octave")
                if not step or not oct_s:
                    continue
                alt_s = pi.findtext("alter")
                alter = int(float(alt_s)) if alt_s else 0
                octave = int(oct_s)
                midi = (octave + 1) * 12 + STEPS[step] + alter
                pitch_i += 1
                lyr = n.findtext("./lyric/text") or ""
                notes.append(Note(
                    part=pid, part_name=part_names.get(pid, pid),
                    role=norm_role(pid, part_names.get(pid, pid)),
                    measure=mnum, idx=pitch_i,
                    staff=staff, voice=voice,
                    midi=midi, step=step, alter=alter, octave=octave,
                    pitch=_pitch_name(step, alter, octave),
                    duration=dur, ntype=n.findtext("type") or "",
                    lyric=lyr, chord=chord, grace=grace,
                    divisions=divisions,
                ))
                if not has_forward and groups and expected:
                    over = max(groups.values())
                    if over > expected * 1.08:
                        for nn in notes:
                            if nn.part == pid and nn.measure == mnum:
                                nn.flags.append(("MED", f"小节时值溢出 {over}/{expected}"))
                        has_forward = True
    return notes, bars_meta, tree


def detect(notes):
    by_part = defaultdict(list)
    for n in notes:
        by_part[n.part].append(n)

    med = {p: sorted(x.midi for x in ns)[len(ns) // 2]
           for p, ns in by_part.items() if ns}

    for n in notes:
        lo, hi = RANGE.get(n.role, (21, 108))
        if n.midi < lo or n.midi > hi:
            n.flags.append(("HIGH", f"超出{ROLE_CN.get(n.role, n.role)}合理音域 {lo}-{hi}"))
        if n.role not in ("piano", "unknown"):
            d = n.midi - med[n.part]
            if abs(d) > 12:
                n.flags.append(("MED", f"与该声部中位音 {med[n.part]} 相差 {d:+d} 半音（疑似八度错音）"))

    for pid, ns in by_part.items():
        if ns and ns[0].role in ("piano", "unknown"):
            continue
        for a, b in zip(ns, ns[1:]):
            if abs(b.midi - a.midi) > 12:
                b.flags.append(("MED", f"与前音 {a.pitch}(m{a.measure}#{a.idx}) 大跳 {b.midi - a.midi:+d} 半音"))

    for n in notes:
        if n.role != "piano":
            continue
        if n.staff == "2" and n.midi < 36:
            n.flags.append(("MED", "钢琴左手低于 C2，疑似 OMR 八度误读"))
        if n.midi < 24 or n.midi > 100:
            n.flags.append(("MED", "钢琴音高接近键盘极限，建议对照原谱"))

    for n in notes:
        seen = set()
        n.flags = [f for f in n.flags if not (f in seen or seen.add(f))]
    return med


def original_pdf_for(score_path, out_dir):
    score_path = os.path.abspath(score_path)
    stem = os.path.splitext(os.path.basename(score_path))[0]
    sibling = os.path.join(os.path.dirname(score_path), stem + "-orig.pdf")
    if os.path.exists(sibling):
        src = sibling
    else:
        pool = [os.path.join(rt, f)
                for rt, _d, fs in os.walk(CONTENT)
                for f in fs if f.lower().endswith("-orig.pdf")]
        norm = lambda p: os.path.basename(p).lower().replace(" ", "_")
        hit = [p for p in pool
               if stem.lower() in norm(p) or norm(p).startswith(stem.lower()[:4])]
        if not hit:
            print("  [提示] content/ 里没找到与 %s 对应的 -orig.pdf"
                  % os.path.basename(score_path))
            return ""
        src = hit[0]
    dst_name = os.path.basename(src).replace(" ", "_")
    if dst_name.lower() == "score_preview.pdf":
        dst_name = "原谱_" + dst_name
    dst = os.path.join(out_dir, dst_name)
    try:
        if not (os.path.exists(dst)
                and os.path.getsize(dst) == os.path.getsize(src)):
            shutil.copy2(src, dst)
        print("  原谱 PDF 已随核对表附带：%s" % dst_name)
        return dst_name
    except OSError as e:
        print("  [警告] 复制原谱 PDF 失败（%s），改用相对链接" % e)
        return os.path.relpath(src, out_dir).replace(os.sep, "/")


def write_table(notes, out_dir, score_path):
    os.makedirs(out_dir, exist_ok=True)
    p_csv = os.path.join(out_dir, "notes.csv")
    with open(p_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["小节", "声部", "声部名", "第几个音", "谱表", "声部层",
                    "音名", "MIDI", "时值(tick)", "音符类型", "歌词",
                    "可疑等级", "原因", "修正表填法"])
        for n in notes:
            w.writerow([n.measure, n.part, n.part_name, n.idx, n.staff, n.voice,
                        n.pitch, n.midi, n.duration, n.ntype, n.lyric,
                        n.level, "；".join(r for _, r in n.flags),
                        f"{n.measure},{n.part},{n.idx},{n.pitch},<新音>,备注"])

    suspects = [n for n in notes if n.flags]
    p_sus = os.path.join(out_dir, "suspects.csv")
    with open(p_sus, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["小节", "声部", "第几个音", "当前音", "MIDI", "等级", "原因"])
        for n in suspects:
            w.writerow([n.measure, n.part, n.idx, n.pitch, n.midi, n.level,
                        "；".join(r for _, r in n.flags)])

    p_fix = os.path.join(out_dir, "fixes.csv")
    if not os.path.exists(p_fix):
        with open(p_fix, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["measure", "part", "idx", "old_pitch", "new_pitch", "comment"])
            w.writerow(["# 示例：把第 12 小节女高第 3 个音 Bb4 改成 B4",
                        "", "", "", "", ""])
            w.writerow(["12", "P1", "3", "Bb4", "B4", "对照原谱第 1 页"])
            w.writerow(["# 删掉上面两行示例后，按同样格式填你自己的修改；# 开头的行会被忽略",
                        "", "", "", "", ""])

    rows = [{
        "m": n.measure, "p": n.part,
        "pn": (n.part + " " + ROLE_CN.get(n.role, n.part_name)),
        "i": n.idx, "st": n.staff, "v": n.voice,
        "pitch": n.pitch, "midi": n.midi, "dur": n.duration,
        "type": n.ntype, "lyr": n.lyric,
        "lv": n.level, "why": "；".join(r for _, r in n.flags),
    } for n in notes]
    parts_seen = list(dict.fromkeys(n.part for n in notes))
    stat = {}
    for p in parts_seen:
        ns = [x for x in notes if x.part == p]
        stat[p] = {"total": len(ns), "bad": sum(1 for x in ns if x.flags),
                   "cn": ROLE_CN.get(ns[0].role, ns[0].part_name) if ns else p}
    score_name = os.path.basename(score_path)
    pdf_rel = original_pdf_for(score_path, out_dir)
    data = json.dumps({"rows": rows, "stat": stat, "score": score_name,
                       "pdf": pdf_rel}, ensure_ascii=False)
    tpl = HTML_TPL.replace("__DATA__", data)
    p_html = os.path.join(out_dir, "review.html")
    with open(p_html, "w", encoding="utf-8") as f:
        f.write(tpl)
    return p_csv, p_sus, p_fix, p_html, suspects


HTML_TPL = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>MuseSheet</title>
<style>
:root{--bg:#f7f8fa;--card:#fff;--fg:#1f2328;--mut:#6b7280;--line:#e5e7eb;
--hi:#fee2e2;--hi2:#b91c1c;--med:#ffedd5;--med2:#c2410c;--low:#fef9c3;--low2:#a16207;--accent:#2563eb}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.55 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1400px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 10px}
.sub{color:var(--mut);margin-bottom:18px}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0 20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 16px;min-width:150px}
.card b{display:block;font-size:20px;margin-top:2px}
.card small{color:var(--mut)}
.bar{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;
display:flex;gap:10px;align-items:center;flex-wrap:wrap;position:sticky;top:0;z-index:5}
button,select,input{font:inherit;border:1px solid var(--line);background:#fff;color:var(--fg);
border-radius:6px;padding:6px 10px;cursor:pointer}
button.on{background:var(--accent);color:#fff;border-color:var(--accent)}
table{border-collapse:collapse;width:100%;background:var(--card);
border:1px solid var(--line);border-radius:10px;overflow:hidden;margin-top:12px}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{background:#f3f4f6;font-weight:600;position:sticky;top:52px;z-index:4}
tr.HIGH td{background:var(--hi)}tr.MED td{background:var(--med)}tr.LOW td{background:var(--low)}
tr:hover td{filter:brightness(.97)}
.lv{font-weight:700;font-size:12px;padding:1px 6px;border-radius:4px}
.lv.HIGH{color:var(--hi2);background:#fff}.lv.MED{color:var(--med2);background:#fff}.lv.LOW{color:var(--low2);background:#fff}
.why{color:var(--mut);white-space:normal;min-width:260px;font-size:12px}
.copy{font-size:12px;padding:3px 8px}
.note{background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:12px 14px;margin:14px 0;font-size:13px}
a{color:var(--accent)}
.legend span{display:inline-block;padding:2px 8px;border-radius:4px;margin-right:8px;font-size:12px}
.mono{font-family:Consolas,monospace}
</style></head><body><div class="wrap">
<h1>谱面复核表 <span id="scoreName" class="sub"></span></h1>
<div class="sub">红=高度可疑（优先核对）｜橙=中等｜黄=提示。请对照原谱 PDF，只改确实错的音。</div>
<div class="note">
<b>怎么改：</b>打开同目录 <span class="mono">fixes.csv</span>，按
<span class="mono">小节,声部,第几个音,当前音,新音,备注</span> 填一行（例如
<span class="mono">12,P1,3,Bb4,B4,原谱是还原B</span>），保存后在仓库根目录运行
<span class="mono">python -m app.tools.wash fix "&lt;曲名&gt;" --fixes "&lt;fixes.csv 路径&gt;"</span>。不需要碰 MusicXML 标签。<br>
每行右侧「复制」按钮可直接复制一行模板。音名写法：<span class="mono">C4 / C#4 / Db4 / Bb3</span>，
也支持 <span class="mono">+2</span> / <span class="mono">-3</span> 表示升降几个半音。<br>
对照用：<a id="pdf1" href="#" target="_blank">原谱 PDF（原始扫描件，已放在本目录）</a> ·
<a href="score_preview.pdf" target="_blank">当前谱面 PDF（校对预览）</a>。
两个 PDF 都可直接点开；改音高前请以原谱扫描件为准。
</div>
<div class="cards" id="cards"></div>
<div class="bar">
<button id="btnAll" class="on" onclick="setFilter('all')">全部</button>
<button id="btnBad" onclick="setFilter('bad')">只看可疑</button>
<select id="partSel" onchange="render()"><option value="">全部声部</option></select>
<input id="mInput" type="number" placeholder="只看第几小节" style="width:150px" oninput="render()">
<span id="cnt" class="sub"></span>
<span class="legend"><span style="background:var(--hi)">HIGH</span><span style="background:var(--med)">MED</span><span style="background:var(--low)">LOW</span></span>
</div>
<table id="tbl"><thead><tr>
<th>小节</th><th>声部</th><th>#</th><th>谱表/层</th><th>音名</th><th>MIDI</th>
<th>时值</th><th>类型</th><th>歌词</th><th>等级</th><th>原因</th><th></th>
</tr></thead><tbody id="tb"></tbody></table>
<script>
const D=__DATA__;
let mode='all';
document.getElementById('scoreName').textContent='· '+D.score;
if(D.pdf){var e=document.getElementById('pdf1');e.href=D.pdf;e.title=D.pdf;}
else{document.getElementById('pdf1').style.display='none';}
const ps=Object.keys(D.stat);
const sel=document.getElementById('partSel');
ps.forEach(p=>{const o=document.createElement('option');o.value=p;
o.textContent=p+' '+D.stat[p].cn+' ('+D.stat[p].total+' 音)';sel.appendChild(o);});
let c='';
for(const p of ps){const s=D.stat[p];c+='<div class="card"><small>'+p+' '+s.cn+'</small><b>'+s.total+'</b><small>音 · 可疑 '+s.bad+'</small></div>';}
c+='<div class="card"><small>合计</small><b>'+D.rows.length+'</b><small>音 · 可疑 '+D.rows.filter(r=>r.lv).length+'</small></div>';
document.getElementById('cards').innerHTML=c;
function setFilter(m){mode=m;document.getElementById('btnAll').className=m==='all'?'on':'';
document.getElementById('btnBad').className=m==='bad'?'on':'';render();}
function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[x]));}
function copyRow(r){const t=r.m+','+r.p+','+r.i+','+r.pitch+',<新音>,备注';
navigator.clipboard.writeText(t).then(()=>{}).catch(()=>{});
const b=event.target;b.textContent='已复制';setTimeout(()=>b.textContent='复制',900);}
function render(){
 const part=sel.value,mv=document.getElementById('mInput').value.trim();
 let rows=D.rows.filter(r=>{
   if(mode==='bad'&&!r.lv)return false;
   if(part&&r.p!==part)return false;
   if(mv&&String(r.m)!==mv)return false;
   return true;});
 document.getElementById('cnt').textContent='显示 '+rows.length+' 行';
 document.getElementById('tb').innerHTML=rows.map(r=>
  '<tr class="'+r.lv+'"><td>'+r.m+'</td><td>'+esc(r.pn)+'</td><td>'+r.i+'</td>'+
  '<td>'+r.st+'/'+r.v+'</td><td class="mono"><b>'+esc(r.pitch)+'</b></td><td>'+r.midi+'</td>'+
  '<td>'+r.dur+'</td><td>'+esc(r.type)+'</td><td>'+esc(r.lyr)+'</td>'+
  '<td>'+(r.lv?'<span class="lv '+r.lv+'">'+r.lv+'</span>':'')+'</td>'+
  '<td class="why">'+esc(r.why)+'</td>'+
  '<td><button class="copy" onclick="copyRow(D.rows['+D.rows.indexOf(r)+'])">复制</button></td></tr>').join('');
}
render();
</script></div></body></html>
"""


def cmd_table(xml_path, out_dir):
    notes, _, _ = parse_score(xml_path)
    detect(notes)
    paths = write_table(notes, out_dir, xml_path)
    sus = paths[-1]
    print(f"总音数 {len(notes)}，可疑 {len(sus)} 个")
    for p in paths[:-1]:
        print("  →", p)
    return paths









def parse_pitch_spec(s, cur_midi):
    s = s.strip()
    if not s:
        raise ValueError("新音为空")
    if re.fullmatch(r"[+-]\d+", s):
        midi = cur_midi + int(s)
        return midi_to_pitch(midi)
    if re.fullmatch(r"\d+", s):
        return midi_to_pitch(int(s))
    m = re.fullmatch(r"([A-Ga-g])([#b]?)(-?\d+)", s)
    if not m:
        raise ValueError(f"无法识别音名：{s}（示例：C4 / C#4 / Db4 / Bb3 / +2）")
    letter = m.group(1).upper()
    acc = m.group(2)
    octave = int(m.group(3))
    base = STEPS[letter]
    alter = 1 if acc == "#" else (-1 if acc == "b" else 0)
    midi = (octave + 1) * 12 + base + alter
    return letter, alter, octave, midi


def midi_to_pitch(midi):
    octave = midi // 12 - 1
    pc = midi % 12
    name = FLAT[pc]
    letter = name[0]
    alter = -1 if len(name) > 1 and name[1] == "b" else (1 if len(name) > 1 else 0)
    return letter, alter, octave, midi


def read_fixes(path):
    out = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if not row or not row[0].strip():
                continue
            if row[0].strip().startswith("#"):
                continue
            if row[0].strip().lower() == "measure":
                continue
            if len(row) < 5:
                print(f"跳过格式不对的行：{row}")
                continue
            out.append({"measure": int(row[0].strip()),
                        "part": row[1].strip(),
                        "idx": int(row[2].strip()),
                        "old": row[3].strip(),
                        "new": row[4].strip(),
                        "comment": row[5].strip() if len(row) > 5 else ""})
    return out


def _ms3_env():
    os.makedirs(MS3_APPDATA, exist_ok=True)
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "windows"
    env["APPDATA"] = MS3_APPDATA
    env["LOCALAPPDATA"] = MS3_APPDATA
    env["QT_PLUGIN_PATH"] = os.path.dirname(MS3)
    return env


def _ms3_run(cmd, timeout, what):
    print(f"{what}：", " ".join(cmd))
    r = _run_ms3(cmd, _ms3_env(), timeout)
    if r.returncode == 124:
        print(f"MuseScore 超时（{what}），请重试", file=sys.stderr)
        return 1
    if r.returncode != 0:
        output = (r.stdout + r.stderr).strip()
        print("MuseScore 输出：", output[:800] if output else
              "（无输出，进程可能已崩溃；常见原因是 MusicXML 结构损坏，如 part-list 与 part 不一致）")
        return r.returncode
    return 0


def cmd_import_midi(mid_path, out_xml):
    if not os.path.exists(MS3):
        print(f"找不到 MuseScore 3：{MS3}", file=sys.stderr)
        return 1
    mid_path = os.path.abspath(mid_path)
    out_xml = os.path.abspath(out_xml)
    os.makedirs(os.path.dirname(out_xml), exist_ok=True)
    rc = _ms3_run([MS3, "-o", out_xml, mid_path], 240, "导入 MIDI")
    if rc:
        return rc
    if os.path.exists(out_xml) and os.path.getsize(out_xml) > 1024:
        print(f"完成初谱：{out_xml} ({os.path.getsize(out_xml) // 1024} KB)")
        return 0
    print("未生成 MusicXML", file=sys.stderr)
    return 1


def cmd_transpose(xml_path, delta, out_path=None, fifths=None):
    from app.editor.core import apply as edit_apply, inspect as edit_inspect
    from app.storage import write_atomic

    source = Path(xml_path)
    if not source.is_file():
        print(f"找不到乐谱：{source}", file=sys.stderr)
        return 1
    command = {"type": "transpose_score", "delta": delta}
    if fifths is not None:
        command["fifths"] = fifths
    try:
        output = edit_apply(source.read_bytes(), command)
    except ValueError as error:
        print(f"移调失败：{error}", file=sys.stderr)
        return 1
    target = Path(out_path) if out_path else source
    write_atomic(target, output)
    info = edit_inspect(output)
    keys = sorted({note["fifths"] for part in info["parts"] for measure in part["measures"]
                   for note in measure["notes"]})
    sign = "+" if delta >= 0 else ""
    print(f"整曲移调完成：{sign}{delta} 半音，调号 fifths={keys}，输出 {target}")
    return 0


def cmd_apply(xml_path, fixes_path, out_path):
    if not os.path.exists(fixes_path):
        print(f"找不到修正表：{fixes_path}", file=sys.stderr)
        return 1
    fixes = read_fixes(fixes_path)
    real = [x for x in fixes if x["new"] and not x["new"].startswith("<")]
    print(f"读到 {len(fixes)} 行，其中有效修正 {len(real)} 条（模板示例行会自动忽略）")
    if not real:
        print("修正表里没有实际修改。请先在 fixes.csv 填好 new_pitch 列。")
        return 1

    tree = ET.parse(xml_path)
    root = tree.getroot()
    index = {}
    for part in root.findall("part"):
        pid = part.get("id")
        for mi, m in enumerate(part.findall("measure"), 1):
            try:
                mnum = int(m.get("number"))
            except (TypeError, ValueError):
                mnum = mi
            ps = [n for n in m.findall("note") if n.find("pitch") is not None]
            index[(pid, mnum)] = ps

    applied, errors = [], []
    for x in real:
        key = (x["part"], x["measure"])
        ps = index.get(key)
        if ps is None or not (1 <= x["idx"] <= len(ps)):
            errors.append(f"m{x['measure']} {x['part']} #{x['idx']}：找不到该音")
            continue
        n = ps[x["idx"] - 1]
        pi = n.find("pitch")
        step = pi.findtext("step")
        oct_s = pi.findtext("octave")
        alt_s = pi.findtext("alter")
        alter0 = int(float(alt_s)) if alt_s else 0
        cur_midi = (int(oct_s) + 1) * 12 + STEPS[step] + alter0
        cur_name = _pitch_name(step, alter0, int(oct_s))
        if x["old"] and x["old"].strip() != cur_name:
            errors.append(f"m{x['measure']} {x['part']} #{x['idx']}："
                          f"表内写的是 {x['old']}，谱上实际是 {cur_name} —— 为防改错已跳过，"
                          f"请核对核对表后更新 old_pitch")
            continue
        try:
            letter, alter, octave, midi = parse_pitch_spec(x["new"], cur_midi)
        except ValueError as e:
            errors.append(f"m{x['measure']} {x['part']} #{x['idx']}：{e}")
            continue
        for ch in list(pi):
            pi.remove(ch)
        ET.SubElement(pi, "step").text = letter
        if alter:
            ET.SubElement(pi, "alter").text = str(alter)
        ET.SubElement(pi, "octave").text = str(octave)
        acc = n.find("accidental")
        if acc is not None:
            n.remove(acc)
        applied.append((x, cur_name, _pitch_name(letter, alter, octave)))

    if errors:
        print("\n以下行未应用：")
        for e in errors:
            print("  !", e)
    if not applied:
        print("没有成功应用任何修改，未写出新谱。")
        return 1

    if not out_path:
        base, ext = os.path.splitext(xml_path)
        out_path = base + "_人工修正" + ext
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)
    print(f"\n已应用 {len(applied)} 处修改 → {out_path}")
    for x, old, new in applied[:20]:
        print(f"  m{x['measure']:>3} {x['part']} #{x['idx']:<3} {old:<6} → {new:<6} {x['comment']}")
    if len(applied) > 20:
        print(f"  … 其余 {len(applied) - 20} 处见日志")

    log = os.path.join(OUTPUT, "fixes_applied.json")
    os.makedirs(OUTPUT, exist_ok=True)
    with open(log, "w", encoding="utf-8") as f:
        json.dump({"source": xml_path, "output": out_path,
                   "changes": [{"measure": x["measure"], "part": x["part"],
                                "idx": x["idx"], "from": o, "to": n,
                                "comment": x["comment"]} for x, o, n in applied],
                   "errors": errors}, f, ensure_ascii=False, indent=2)
    print(f"变更记录：{log}")
    return 0


def cmd_rebuild(score, parts, run, mp3, do_delete=True, output=OUTPUT):
    from app.score2audio.cli import _cfg, _performance_settings, load_performance, split_parts

    score = os.path.abspath(score)
    mp3 = os.path.abspath(mp3)
    song = os.path.splitext(os.path.basename(score))[0]
    wash_root = os.environ.get("MUSESHEET_WASH_DIR", os.path.join(ROOT, "runtime", "editor", "wash"))
    build = os.path.join(wash_root, song, "render")
    config = _cfg(CONFIG)
    sc = load_performance(score, config)
    divisi = _performance_settings(score, config).get('divisi') or {}
    parts = list(dict.fromkeys(lane for part in parts
                              for lane in divisi.get(part, {}).get('lanes', [part])))
    unknown = set(parts) - set(sc.parts)
    if unknown:
        print("谱中没有这些声部 ID：", ", ".join(sorted(unknown)), file=sys.stderr)
        return 1
    vocal_ids, _, piano_id = split_parts(sc)
    roles = list(vocal_ids)
    if piano_id:
        roles.append("piano")
    print(f"新谱：{score}")
    print(f"本曲分轨目录：{build}")
    print(f"分批检查和渲染：{', '.join(roles)}")

    removed = []
    wavd = os.path.join(build, "stems")
    if do_delete and parts and os.path.isdir(wavd):
        for fn in os.listdir(wavd):
            if not fn.endswith(".wav"):
                continue
            stem = os.path.splitext(fn)[0]
            vocal_part = re.sub(r"(?:(?:_s\d+)?_v\d+|_rhythmic)$", "", stem)
            hit = vocal_part in parts or (fn == "piano.wav" and bool(set(parts) - set(vocal_ids)))
            if hit:
                os.remove(os.path.join(wavd, fn))
                removed.append(fn)
    if do_delete:
        print(f"已清理 {len(removed)} 个需要重渲的旧分轨")
    else:
        print("[dry-run] 仅预览，未改动任何分轨")

    os.makedirs(output, exist_ok=True)
    script = os.path.join(output, "rebuild_all.py")
    cfg_abs = CONFIG
    code = f'''# -*- coding: utf-8 -*-
"""自动生成的重跑脚本：按声部分批渲染 → verify → mix → qa → 导出 MP3。"""
import os, sys, subprocess
ROOT   = {ROOT!r}
SCORE  = {score!r}
BUILD  = {build!r}
CFG    = {cfg_abs!r}
MP3    = {mp3!r}
ROLES  = {roles!r}
sys.path.insert(0, ROOT)
os.chdir(ROOT)
if len(sys.argv) > 2 and sys.argv[1] == "--step":
    from app.score2audio import cli
    role = sys.argv[2]
    print(f"===== 渲染声部 {{role}} =====", flush=True)
    info = cli.build(SCORE, BUILD, CFG, workers=1, only=[role])
    if info.get("render_failed"):
        print("渲染失败：", info["render_failed"], flush=True)
        sys.exit(2)
    sys.exit(0)
print("开始分批渲染（每批一个声部，单进程独占）", flush=True)
for r in ROLES:
    rc = subprocess.run([sys.executable, __file__, "--step", r]).returncode
    if rc:
        sys.exit(rc)
print("===== 最终 verify / mix / qa / 导出 =====", flush=True)
sys.exit(subprocess.run([sys.executable, "-m", "app.score2audio", "pipeline",
                         SCORE, "-o", BUILD, "-c", CFG, "--mp3", MP3]).returncode)
'''
    with open(script, "w", encoding="utf-8") as f:
        f.write(code)
    print(f"重跑脚本：{script}")

    cmds = os.path.join(output, "REBUILD_COMMANDS.txt")
    with open(cmds, "w", encoding="utf-8") as f:
        f.write(f'# 在仓库根目录运行生成的脚本：\npython "{script}"\n\n')
        f.write("# 或手动分批（每批单独执行，不要并行）\n")
        for r in roles:
            f.write(f'python "{script}" --step {r}\n')
        f.write(f'\n# 直接运行音频管线：\npython -m app.score2audio pipeline "{score}" -o "{build}" '
                f'-c "{cfg_abs}" --mp3 "{mp3}"\n')
    print(f"命令清单：{cmds}")

    if run and do_delete:
        print("\n开始自动重跑（耗时约 5–30 分钟，请勿关闭窗口）…\n")
        return subprocess.run([sys.executable, script]).returncode
    print("\n准备好后运行上面脚本。")
    return 0


__all__ = [
    'CONFIG', 'CONTENT', 'MS3', 'MS3_APPDATA', 'MS3_STYLE', 'OUTPUT', 'ROOT',
    '_align_opening_expression', '_apply_native_engraving', '_dynamic_text_value',
    '_file_sha256', '_inject_style', '_mark_native_lyrics', '_ms3_display_copy',
    '_ms3_unshift_ottava_voices', '_pdf_proof', '_restore_native_lyrics', '_run_ms3',
    '_share_chord_articulations', 'main',
]


def main():
    ap = argparse.ArgumentParser(description="MuseSheet 谱面复核 / 人工修正工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("table"); p.add_argument("score"); p.add_argument("-o", "--out", default=OUTPUT)
    p = sub.add_parser("import-midi"); p.add_argument("mid"); p.add_argument("-o", "--out", default=None)
    p = sub.add_parser("apply"); p.add_argument("score"); p.add_argument("fixes"); p.add_argument("-o", "--out", default=None)
    p = sub.add_parser("transpose"); p.add_argument("score"); p.add_argument("delta", type=int)
    p.add_argument("-o", "--out", default=None); p.add_argument("--fifths", type=int, default=None)
    p = sub.add_parser("rebuild"); p.add_argument("score"); p.add_argument("--parts", default="")
    p.add_argument("--run", action="store_true"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--mp3", default=None); p.add_argument("--output", default=OUTPUT)
    a = ap.parse_args()
    if a.cmd == "table":
        cmd_table(a.score, a.out)
    elif a.cmd == "import-midi":
        out = a.out or os.path.join(OUTPUT, "from_midi.musicxml")
        return cmd_import_midi(a.mid, out)
    elif a.cmd == "apply":
        return cmd_apply(a.score, a.fixes, a.out)
    elif a.cmd == "transpose":
        return cmd_transpose(a.score, a.delta, a.out, a.fifths)
    elif a.cmd == "rebuild":
        parts = [part.strip() for part in a.parts.split(",") if part.strip()]
        mp3 = a.mp3 or os.path.splitext(a.score)[0] + ".mp3"
        return cmd_rebuild(a.score, parts, a.run and not a.dry_run, mp3,
                           do_delete=not a.dry_run, output=a.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
