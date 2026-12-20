from __future__ import annotations

import argparse
import json
import os
import re
import sys

import pymupdf
from . import omrconf


def _ref(obj, key):
    m = re.search(key + r"\s+(\d+)\s+0\s+R", obj)
    return int(m.group(1)) if m else None


def parse_cmap(txt):
    m = {}
    for blk in re.findall(r"beginbfchar(.*?)endbfchar", txt, re.S):
        for a, b in re.findall(r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>", blk):
            m[int(a, 16)] = int(b, 16)
    for blk in re.findall(r"beginbfrange(.*?)endbfrange", txt, re.S):
        for lo, hi, dst in re.findall(
                r"<([0-9a-fA-F]+)>\s*<([0-9a-fA-F]+)>\s*(\[[^\]]*\]|<[0-9a-fA-F]+>)", blk):
            lo, hi = int(lo, 16), int(hi, 16)
            if dst.startswith("["):
                for i, g in enumerate(re.findall(r"<([0-9a-fA-F]+)>", dst)):
                    m[lo + i] = int(g, 16)
            else:
                base = int(dst.strip("<>"), 16)
                for i in range(hi - lo + 1):
                    m[lo + i] = base + i
    return m


def detect_fonts(pdf, work):
    doc = pymupdf.open(pdf)
    os.makedirs(work, exist_ok=True)
    u2g, gid2uni, ttf = [], {}, None
    for xref in range(1, doc.xref_length()):
        obj = doc.xref_object(xref)
        if "/Font" not in obj or "Maestro" not in obj:
            continue
        tu = _ref(obj, "/ToUnicode")
        if tu:
            m = parse_cmap(doc.xref_stream(tu).decode("latin-1"))
            u2g.append({v: k for k, v in m.items()})
            if not gid2uni:
                gid2uni = m
        ff = _ref(obj, "/FontFile2")
        if ff is None:
            desc = _ref(obj, "/DescendantFonts")
            if desc:
                dobj = doc.xref_object(desc)
                fd = _ref(dobj, "/FontDescriptor")
                if fd:
                    ff = _ref(doc.xref_object(fd), "/FontFile2")
        if ff and ttf is None:
            buf = doc.xref_stream(ff)
            ttf = os.path.join(work, "maestro_%d.ttf" % xref)
            with open(ttf, "wb") as f:
                f.write(buf)
    return u2g, gid2uni, ttf


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--calib", default=None)
    ap.add_argument("--work", default=None)
    a = ap.parse_args()

    work = a.work or os.path.join(os.path.dirname(os.path.abspath(a.out)), "omr_work")
    omrconf.PDF = os.path.abspath(a.pdf)
    omrconf.WORK = work
    u2g, gid2uni, ttf = detect_fonts(omrconf.PDF, work)
    if not u2g or not ttf:
        sys.exit("未在该 PDF 中找到嵌入 Maestro 字体/cmap；扫描件请改用目视/PhotoScore 建谱。")
    omrconf.U2G, omrconf.GID2UNI, omrconf.FONT_TTF = u2g, gid2uni, ttf
    if a.calib:
        cal = json.load(open(a.calib, encoding="utf-8"))
        if "RESTDUR" in cal:
            cal["RESTDUR"] = {int(k): v for k, v in cal["RESTDUR"].items()}
        omrconf.apply(cal)
    if not omrconf.TITLE:
        omrconf.TITLE = os.path.splitext(os.path.basename(a.pdf))[0].replace("-orig", "")

    from .spring import emit, make_xml
    npages = omrconf.NPAGES or pymupdf.open(omrconf.PDF).page_count
    order = emit.build(a.out, npages)
    if make_xml.WARN:
        print("警告（%d 处谱表缺谱号，标定可能不全）:" % len(make_xml.WARN))
        for w in make_xml.WARN[:10]:
            print("  ", w)

    import xml.etree.ElementTree as ET
    root = ET.parse(a.out).getroot()
    print("小节数:", len(order))
    for p in root.findall("part"):
        n = sum(1 for _ in p.iter("note") if _.find("pitch") is not None)
        print("  %-10s 有音高音符 %d" % (p.get("id"), n))
    print("初谱已写:", a.out, "（下一步 python -m app.tools.wash inspect 核对）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
