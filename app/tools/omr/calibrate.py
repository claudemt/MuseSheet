from __future__ import annotations

import argparse
import collections
import json
import os
import sys

import pymupdf
from . import omrconf
from .extract import detect_fonts


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()
    work = os.path.join(os.path.dirname(os.path.abspath(a.out)), "omr_work")
    omrconf.PDF = os.path.abspath(a.pdf)
    omrconf.WORK = work
    u2g, gid2uni, ttf = detect_fonts(omrconf.PDF, work)
    omrconf.U2G, omrconf.GID2UNI, omrconf.FONT_TTF = u2g, gid2uni, ttf
    gid_of = {}
    for m in u2g:
        for uni, gid in m.items():
            gid_of.setdefault(chr(uni), gid)

    doc = pymupdf.open(omrconf.PDF)
    inv = collections.Counter()
    sample = {}
    texts = collections.Counter()
    staves_out = []
    from .spring import vec
    for pno in range(doc.page_count):
        pd = vec.page_data(pno)
        for g in pd["glyphs"]:
            if g["gid"] is None:
                continue
            key = g["gid"]
            inv[key] += 1
            sample.setdefault(key, dict(ch=g["ch"], size=g["size"],
                                        x=g["x"], y=g["y"], page=pno + 1))
        for s in vec.staves(pd):
            staves_out.append(dict(page=pno + 1, top=round(s["top"], 1),
                                   bottom=round(s["bottom"], 1), space=round(s["space"], 2)))
    for pno in range(doc.page_count):
        for b in doc[pno].get_text("rawdict")["blocks"]:
            if b["type"] != 0:
                continue
            for l in b["lines"]:
                for s in l["spans"]:
                    if "Maestro" in s["font"]:
                        continue
                    texts[(s["font"], round(s["size"], 2))] += 1

    _G = omrconf.GIDS
    heads = {_G["FILLED"], _G["HALF"], _G["WHOLE"], _G["DOT"]}
    left = []
    pd0 = vec.page_data(0)
    for i, s in enumerate(vec.staves(pd0)):
        cands = [dict(gid=g["gid"], ch=g["ch"], x=round(g["x"]), y=round(g["y"]))
                 for g in pd0["glyphs"]
                 if g["x"] < 110 and s["top"] - 12 <= g["y"] <= s["bottom"] + 12
                 and g["gid"] is not None and g["gid"] not in heads]
        left.append(dict(staff=i, top=round(s["top"], 1), candidates=cands))

    out = dict(pdf=omrconf.PDF, pages=doc.page_count, ttf=ttf,
               fonts_uni2gid_count=len(u2g),
               glyphs=[dict(gid=k, n=v, **sample[k]) for k, v in inv.most_common()],
               text_fonts=[dict(font=f, size=s, n=n) for (f, s), n in texts.most_common(30)],
               staves=staves_out[:40], left_column_page1=left)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("字形种类:", len(inv), " 谱表:", len(staves_out))
    for g in out["glyphs"][:25]:
        print("  gid=%-4d n=%-5d ch=%r size=%s" % (g["gid"], g["n"], g["ch"], g["size"]))
    print("清单已写:", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
