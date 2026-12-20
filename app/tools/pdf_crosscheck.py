import argparse
import json
import os
import sys

import numpy as np
from collections import Counter, defaultdict

import pymupdf
import xml.etree.ElementTree as ET

from app.score2audio.musicxml_timing import key_alters

HEADS = {"œ", "˙", "w"}
ACC = {"b": -1, "#": 1, "n": 0}
CLEF_BASE = {"&": 30, "V": 30, "?": 18}
LETTERS = "CDEFGAB"
STEPS = {c: i for i, c in enumerate(LETTERS)}
SEMI = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def dia_name(step, alter):
    return f"{LETTERS[step % 7]}{'' if alter == 0 else ('#' if alter > 0 else 'b') * abs(alter)}{step // 7}"


def midi_of(step, alter):
    return (step // 7 + 1) * 12 + SEMI[LETTERS[step % 7]] + alter


def pkey(step, alter):
    return (step, alter)


def staff_rows(page):
    hl = []
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.4 and abs(b.x - a.x) > 200:
                    hl.append((round(a.y, 2), min(a.x, b.x), max(a.x, b.x)))
    ys = sorted(set(h[0] for h in hl))
    groups, cur = [], []
    for y in ys:
        if cur and y - cur[-1] > 10.0:
            groups.append(cur)
            cur = []
        cur.append(y)
    if cur:
        groups.append(cur)
    return [g for g in groups if len(g) == 5]


def page_chars(page):
    out = []
    for blk in page.get_text("rawdict")["blocks"]:
        for l in blk.get("lines", []):
            for s in l["spans"]:
                for c in s["chars"]:
                    if c["c"].strip():
                        out.append(dict(c=c["c"], font=s["font"], size=round(s["size"], 1),
                                        x=round(c["origin"][0], 2), y=round(c["origin"][1], 2)))
    return out


def system_starts(doc):
    out = []
    for pi, page in enumerate(doc):
        st = staff_rows(page)
        ch = page_chars(page)
        for si in range(0, len(st), 6):
            grp = st[si:si + 6]
            if len(grp) < 6:
                continue
            top = grp[0][0]
            digs = [c for c in ch if c["c"].isdigit() and c["size"] < 10
                    and c["x"] < 78 and top - 16 < c["y"] < top + 2]
            digs.sort(key=lambda c: c["x"])
            num = "".join(d["c"] for d in digs)
            out.append(dict(page=pi + 1, sys=si // 6 + 1, top=top, bot=grp[-1][-1],
                            label=int(num) if num else 1, staves=grp, chars=ch))
    for i, s in enumerate(out):
        nxt = next((out[j]["label"] for j in range(i + 1, len(out))
                    if out[j]["label"] > s["label"]), None)
        s["nmeas"] = (nxt - s["label"]) if nxt else None
    return out


def bar_grid(page, sysrec, want):
    grp = sysrec["staves"]
    top, bot = sysrec["top"], sysrec["bot"]
    vlines = []
    for dr in page.get_drawings():
        for it in dr["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.x - b.x) < 0.5 and abs(b.y - a.y) > 10:
                    vlines.append((a.x, min(a.y, b.y), max(a.y, b.y)))
    cand = {}
    for (x, y0, y1) in vlines:
        if y0 < top - 3 or y1 > bot + 3:
            continue
        sup = 0
        for st in grp:
            if abs(y0 - st[0]) < 1.8 and abs(y1 - st[-1]) < 1.8:
                sup += 1
        if sup == 0 and (y1 - y0) > 55:
            sup = 2
        if sup:
            k = round(x, 1)
            cand[k] = cand.get(k, 0) + sup
    xs = sorted(cand)
    clusters = []
    for x in xs:
        if clusters and x - clusters[-1][0] <= 4.5:
            clusters[-1][1].append(x)
        else:
            clusters.append([x, [x]])
    merged = [(sum(c[1]) / len(c[1]), sum(cand[x] for x in c[1])) for c in clusters]
    merged = [m for m in merged if m[1] >= 3]
    if not merged:
        return None
    left = min(merged, key=lambda m: m[0])[0]
    right = max(merged, key=lambda m: m[0])[0]
    inner = [m[0] for m in merged if left + 3 < m[0] < right - 3]
    if want is not None and len(inner) > want - 1:
        inner = sorted(inner, key=lambda x: -cand.get(round(x, 1), 0))[:want - 1]
    inner = sorted(inner)
    return [left] + inner + [right]


def extract_pdf(pdf_path, xml_keys):
    doc = pymupdf.open(pdf_path)
    systems = system_starts(doc)
    events = defaultdict(list)
    diag = []
    for s in systems:
        page = doc[s["page"] - 1]
        want = s["nmeas"]
        grid = bar_grid(page, s, want)
        if grid is None:
            diag.append(f"p{s['page']} sys{s['sys']}: 无小节线")
            continue
        ncell = len(grid) - 1
        if want is not None and ncell != want:
            diag.append(f"p{s['page']} sys{s['sys']} m{s['label']}: 网格{ncell}≠预期{want}")
        ch = s["chars"]
        for k, staff in enumerate(s["staves"]):
            top, bot = staff[0], staff[-1]
            sp = (bot - top) / 4.0
            clefs = sorted([c for c in ch if c["font"] == "Maestro" and c["c"] in CLEF_BASE
                            and top - 8 < c["y"] < bot + 8 and c["x"] < grid[-1]],
                           key=lambda c: c["x"])
            lo = (s["staves"][k - 1][-1] + top) / 2.0 if k > 0 else top - 6 * sp
            hi = (bot + s["staves"][k + 1][0]) / 2.0 if k < 5 else bot + 6 * sp
            heads = [c for c in ch if c["font"] == "Maestro" and c["c"] in HEADS
                     and lo < c["y"] < hi and grid[0] - 2 < c["x"] < grid[-1] + 2]
            accs = [c for c in ch if c["font"] == "Maestro" and c["c"] in ACC
                    and lo < c["y"] < hi]
            sizes = [h["size"] for h in heads]
            normal = max(set(sizes), key=sizes.count) if sizes else 17.4
            for ci in range(ncell):
                x0, x1 = grid[ci], grid[ci + 1]
                mnum = s["label"] + ci
                fifths = xml_keys.get(mnum, -3)
                ka = key_alters(fifths)
                def base_at(x):
                    b = CLEF_BASE["&"]
                    for c in clefs:
                        if c["x"] <= x + 2:
                            b = CLEF_BASE[c["c"]]
                    return b
                cell_heads = sorted([h for h in heads if x0 - 1 <= h["x"] < x1 - 0.5],
                                    key=lambda h: (h["x"], h["y"]))
                state = {}
                evs = []
                for h in cell_heads:
                    base = base_at(h["x"])
                    step = round(base + (bot - h["y"]) / (sp / 2.0))
                    letter, octv = LETTERS[step % 7], step // 7
                    alter = None
                    best = 1e9
                    for a in accs:
                        dx = a["x"] - h["x"]
                        dy = abs(a["y"] - h["y"])
                        if -12 < dx < -1.0 and dy < sp * 0.45 and dy < best:
                            best = dy
                            alter = ACC[a["c"]]
                    if alter is None:
                        alter = state.get((letter, octv), ka.get(letter, 0))
                    else:
                        state[(letter, octv)] = alter
                    grace = h["size"] < normal - 2
                    evs.append(dict(x=h["x"], y=h["y"], step=step, alter=alter,
                                    midi=midi_of(step, alter),
                                    name=dia_name(step, alter), grace=grace,
                                    head=h["c"], size=h["size"]))
                evs.sort(key=lambda e: (e["x"], -e["step"]))
                grouped = []
                for e in evs:
                    if grouped and abs(e["x"] - grouped[-1]["x"]) <= 3.0 and e["grace"] == grouped[-1]["grace"]:
                        grouped[-1]["pitches"].append(e)
                    else:
                        grouped.append(dict(x=e["x"], grace=e["grace"], pitches=[e]))
                events[(mnum, k)] = grouped
    return events, systems, diag


def extract_xml(xml_path):
    tree = ET.parse(xml_path)
    root = tree.getroot()
    keys = {}
    notes = defaultdict(list)
    seq = defaultdict(list)
    total_measures = 0
    for part in root.findall("part"):
        pid = part.get("id")
        fifths = -3
        for m in part.findall("measure"):
            mnum = int(m.get("number"))
            total_measures = max(total_measures, mnum)
            a = m.find("attributes")
            if a is not None:
                k = a.find("key")
                if k is not None:
                    fifths = int(k.findtext("fifths"))
            keys[mnum] = fifths
            cursor = 0
            last_onset = 0
            for n in m.findall("note"):
                if n.find("backup") is not None:
                    pass
                dur = int(float(n.findtext("duration") or 0))
                chord = n.find("chord") is not None
                grace = n.find("grace") is not None
                pi = n.find("pitch")
                staff = n.findtext("staff") or "1"
                if pi is None:
                    if not chord and not grace:
                        cursor += dur
                    continue
                step = pi.findtext("step")
                alter = int(float(pi.findtext("alter") or 0))
                octv = int(pi.findtext("octave"))
                midi = (octv + 1) * 12 + SEMI[step] + alter
                onset = last_onset if chord else cursor
                if not chord and not grace:
                    last_onset = cursor
                    cursor += dur
                nd = dict(part=pid, measure=mnum, staff=staff, step=step, alter=alter,
                          octave=octv, midi=midi, grace=grace, chord=chord,
                          onset=onset, dur=dur, type=n.findtext("type") or "",
                          name=f"{step}{'#' if alter > 0 else 'b' if alter < 0 else ''}{octv}")
                notes[(mnum, pid, staff)].append(nd)
            cursor = 0
            last_onset = 0
            out = []
            for el in m:
                if el.tag == "backup":
                    cursor -= int(float(el.findtext("duration") or 0))
                elif el.tag == "forward":
                    cursor += int(float(el.findtext("duration") or 0))
                elif el.tag == "note":
                    n = el
                    dur = int(float(n.findtext("duration") or 0))
                    chord = n.find("chord") is not None
                    grace = n.find("grace") is not None
                    pi = n.find("pitch")
                    staff = n.findtext("staff") or "1"
                    if pi is None:
                        if not chord and not grace:
                            cursor += dur
                        continue
                    onset = last_onset if chord else cursor
                    if not chord and not grace:
                        last_onset = cursor
                        cursor += dur
                    step = pi.findtext("step")
                    alter = int(float(pi.findtext("alter") or 0))
                    octv = int(pi.findtext("octave"))
                    midi = (octv + 1) * 12 + SEMI[step] + alter
                    out.append(dict(part=pid, measure=mnum, staff=staff, step=step,
                                    alter=alter, octave=octv, midi=midi, grace=grace,
                                    chord=chord, onset=onset, dur=dur,
                                    type=n.findtext("type") or "",
                                    name=f"{step}{'#' if alter > 0 else 'b' if alter < 0 else ''}{octv}"))
            for staff in set(o["staff"] for o in out):
                so = sorted([o for o in out if o["staff"] == staff],
                            key=lambda o: (o["onset"], 0 if o["grace"] else 1, -o["midi"]))
                seq[(mnum, pid, staff)] = so
    events = {}
    for key, so in seq.items():
        evs = []
        for o in so:
            if evs and evs[-1]["onset"] == o["onset"] and evs[-1]["grace"] == o["grace"]:
                evs[-1]["pitches"].append(o)
            else:
                evs.append(dict(onset=o["onset"], grace=o["grace"], pitches=[o]))
        events[key] = evs
    return events, keys, total_measures


def compare(pdf_ev, xml_ev, total_measures):
    diffs = []
    order_diffs = []
    staff_of = {("P1", "1"): 0, ("P2", "1"): 1, ("P3", "1"): 2, ("P4", "1"): 3,
                ("P5", "1"): 4, ("P5", "2"): 5}

    def pm_counter(evs):
        return Counter(pkey(p["step"], p["alter"]) for e in evs for p in e["pitches"])

    def xm_counter(evs):
        return Counter(pkey(p["octave"] * 7 + STEPS[p["step"]], p["alter"])
                       for e in evs for p in e["pitches"])

    def names(cnt):
        return sorted(dia_name(s, a) for (s, a) in cnt.elements())

    for m in range(1, total_measures + 1):
        for (pid, st), k in staff_of.items():
            pe = pdf_ev.get((m, k), [])
            xe = xml_ev.get((m, pid, st), [])
            pm, xm = pm_counter(pe), xm_counter(xe)
            if pm != xm:
                if pid == "P5":
                    pe2 = pdf_ev.get((m, 4), []) + pdf_ev.get((m, 5), [])
                    xe2 = xml_ev.get((m, "P5", "1"), []) + xml_ev.get((m, "P5", "2"), [])
                    if pm_counter(pe2) == xm_counter(xe2):
                        order_diffs.append(dict(measure=m, part=pid, staff=st, kind="cross-staff",
                                                pdf=names(pm), xml=names(xm)))
                        continue
                diffs.append(dict(measure=m, part=pid, staff=st,
                                  pdf_only=names(pm - xm), xml_only=names(xm - pm),
                                  pdf_names=[p["name"] for e in pe for p in e["pitches"]],
                                  xml_names=[p["name"] for e in xe for p in e["pitches"]],
                                  pdf_n=sum(pm.values()), xml_n=sum(xm.values())))
            else:
                pseq = [tuple(sorted(pkey(p["step"], p["alter"]) for p in e["pitches"])) for e in pe]
                xseq = [tuple(sorted(pkey(p["octave"] * 7 + STEPS[p["step"]], p["alter"])
                                     for p in e["pitches"])) for e in xe]
                if pseq != xseq:
                    order_diffs.append(dict(measure=m, part=pid, staff=st, kind="order",
                                            pdf_seq=[[dia_name(s, a) for s, a in t] for t in pseq],
                                            xml_seq=[[dia_name(s, a) for s, a in t] for t in xseq]))
    return diffs, order_diffs


def make_crops(pdf_path, diffs, systems, out_dir, total_measures):
    doc = pymupdf.open(pdf_path)
    os.makedirs(out_dir, exist_ok=True)
    by_sys = {}
    for s in systems:
        for ci in range(s["nmeas"] or 0):
            by_sys[s["label"] + ci] = s
    done = set()
    for d in diffs:
        m = d["measure"]
        s = by_sys.get(m)
        if s is None or m in done:
            continue
        done.add(m)
        page = doc[s["page"] - 1]
        grid = bar_grid(page, s, s["nmeas"])
        if grid is None:
            continue
        ci = m - s["label"]
        if ci >= len(grid) - 1:
            continue
        x0, x1 = grid[ci] - 6, grid[ci + 1] + 6
        clip = pymupdf.Rect(x0, s["top"] - 30, x1, s["bot"] + 30)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(4, 4), clip=clip)
        fn = os.path.join(out_dir, f"m{m:03d}_p{s['page']}.png")
        pix.save(fn)
        d["crop"] = fn
    return done


def vector_staves(page):
    hor = []
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                if abs(a.y - b.y) < 0.8 and abs(a.x - b.x) > 120:
                    hor.append((min(a.x, b.x), max(a.x, b.x), (a.y + b.y) / 2))
    hor.sort(key=lambda t: t[2])
    groups = []
    for ln in hor:
        if groups and abs(groups[-1][-1][2] - ln[2]) < 1.0:
            groups[-1].append(ln)
        else:
            groups.append([ln])
    merged = [(min(x[0] for x in g), max(x[1] for x in g),
               sum(x[2] for x in g) / len(g)) for g in groups]
    out = []
    i = 0
    while i < len(merged) - 4:
        five = merged[i:i + 5]
        gaps = [five[k + 1][2] - five[k][2] for k in range(4)]
        if max(gaps) - min(gaps) < 0.5 and 2 < min(gaps) < 9:
            out.append(dict(top=five[0][2], bottom=five[4][2],
                            x0=min(f[0] for f in five), x1=max(f[1] for f in five)))
            i += 5
        else:
            i += 1
    return out


def raster_staves(pix):
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    g = a[:, :, :3].mean(axis=2)
    dark = (g < 128).mean(axis=1)
    rows = [y for y in range(pix.height) if dark[y] > 0.5]
    groups = []
    for y in rows:
        if groups and y - groups[-1][-1] <= 2:
            groups[-1].append(y)
        else:
            groups.append([y])
    lines = [sum(g) / len(g) for g in groups]
    out = []
    i = 0
    while i < len(lines) - 4:
        five = lines[i:i + 5]
        gaps = [five[k + 1] - five[k] for k in range(4)]
        if max(gaps) - min(gaps) < 1.5 and 4 < min(gaps) < 40:
            out.append(dict(top=five[0], bottom=five[4], x0=0, x1=pix.width))
            i += 5
        else:
            i += 1
    return out


def scan_main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--dpi", type=int, default=220)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    doc = pymupdf.open(a.source)
    numbered_notation = a.source.lower().endswith(".png")
    zoom = a.dpi / 72.0
    index = []
    for pno in range(doc.page_count):
        page = doc[pno]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        full = os.path.join(a.out, "page_%02d.png" % (pno + 1))
        pix.save(full)
        st = [] if numbered_notation else vector_staves(page)
        mode = "jianpu" if numbered_notation else "vector"
        if not st and not numbered_notation:
            st = [dict(top=s["top"] / zoom, bottom=s["bottom"] / zoom,
                       x0=0, x1=page.rect.width) for s in raster_staves(pix)]
            mode = "raster"
        entry = dict(page=pno + 1, mode=mode, image=full, staves=[])
        for si, s in enumerate(st):
            space = (s["bottom"] - s["top"]) / 4.0
            pad = 2.2 * space
            y0 = max(0, s["top"] - pad)
            y1 = min(page.rect.height, s["bottom"] + pad)
            clip = pymupdf.Rect(0, y0, page.rect.width, y1)
            sp = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False, clip=clip)
            path = os.path.join(a.out, "page_%02d_staff_%02d.png" % (pno + 1, si + 1))
            sp.save(path)
            entry["staves"].append(dict(idx=si + 1, image=path,
                                        top=round(s["top"] * zoom, 1),
                                        bottom=round(s["bottom"] * zoom, 1)))
        index.append(entry)
        print("page %02d [%s] staves=%d" % (pno + 1, mode, len(st)))
    json.dump(index, open(os.path.join(a.out, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("裁切与索引已写:", a.out)
    return 0



def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "scan":
        return scan_main(args_list[1:])
    ap = argparse.ArgumentParser()
    ap.add_argument("xml")
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", default="output_crosscheck")
    ap.add_argument("--crops", action="store_true")
    args = ap.parse_args(args_list)

    xml_ev, xml_keys, total = extract_xml(args.xml)
    pdf_ev, systems, diag = extract_pdf(args.pdf, xml_keys)
    print(f"XML 总小节 {total}；PDF 系统 {len(systems)}")
    last = systems[-1]
    print(f"末系统 m{last['label']}，网格诊断：")
    for d in diag:
        print("  ", d)
    diffs, order_diffs = compare(pdf_ev, xml_ev, total)
    print(f"\n音高多重集差异 {len(diffs)} 处；顺序/跨谱表差异 {len(order_diffs)} 处")
    for d in diffs:
        print(f"  m{d['measure']:>3} {d['part']} staff{d['staff']}: "
              f"PDF多{d['pdf_only']} XML多{d['xml_only']} (n {d['pdf_n']}/{d['xml_n']})")
        print(f"      PDF: {d['pdf_names']}")
        print(f"      XML: {d['xml_names']}")
    if args.crops:
        crops = make_crops(args.pdf, diffs, systems, args.out, total)
        print(f"裁切 {len(crops)} 张 -> {args.out}")
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "crosscheck.json"), "w", encoding="utf-8") as f:
        json.dump(dict(diffs=diffs, order_diffs=order_diffs, diag=diag), f,
                  ensure_ascii=False, indent=1)
    print("已写", os.path.join(args.out, "crosscheck.json"))


if __name__ == "__main__":
    sys.exit(main())
