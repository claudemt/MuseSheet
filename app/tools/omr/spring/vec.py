import pymupdf, json
from .. import omrconf

_u2g = omrconf.U2G or []
_u2g_sorted = sorted(_u2g, key=len, reverse=True)


def gid_of(ch):
    o = ord(ch)
    for m in _u2g_sorted:
        if o in m:
            return m[o]
    return None

def page_data(pno):
    doc=pymupdf.open(omrconf.PDF)
    p=doc[pno]
    segs=[]
    curves=[]
    for d in p.get_drawings():
        w=d.get('width') or 0
        for it in d['items']:
            if it[0]=='l':
                a,b=it[1],it[2]
                segs.append((a.x,a.y,b.x,b.y,w))
            elif it[0]=='c':
                curves.append([ (it[1].x,it[1].y),(it[2].x,it[2].y),(it[3].x,it[3].y),(it[4].x,it[4].y) ])
    hor=[];ver=[]
    for x0,y0,x1,y1,w in segs:
        if abs(y1-y0)<0.8 and abs(x1-x0)>1.2: hor.append((round(min(x0,x1),2),round(max(x0,x1),2),round((y0+y1)/2,2),w))
        elif abs(x1-x0)<0.8 and abs(y1-y0)>1.2: ver.append((round((x0+x1)/2,2),round(min(y0,y1),2),round(max(y0,y1),2),w))
    glyphs=[]
    for b in p.get_text('rawdict')['blocks']:
        if b['type']!=0: continue
        for l in b['lines']:
            for s in l['spans']:
                if 'Maestro' not in s['font']: continue
                for c in s['chars']:
                    glyphs.append(dict(ch=c['c'],gid=gid_of(c['c']),x=round(c['origin'][0],2),y=round(c['origin'][1],2),
                                       size=round(s['size'],2),font=s['font']))
    return dict(page=pno,hor=hor,ver=ver,curves=curves,glyphs=glyphs,rect=p.rect)

def staves(pd):
    lines=[h for h in pd['hor'] if h[1]-h[0]>120]
    lines.sort(key=lambda t:t[2])
    groups=[]
    for ln in lines:
        placed=False
        for g in groups:
            if abs(g[-1][2]-ln[2])<1.0:
                g.append(ln); placed=True; break
        if not placed: groups.append([ln])
    merged=[]
    for g in groups:
        merged.append((min(x[0] for x in g),max(x[1] for x in g),sum(x[2] for x in g)/len(g),len(g)))
    merged.sort(key=lambda t:t[2])
    out=[];i=0
    while i<len(merged)-4:
        five=merged[i:i+5]
        gaps=[round(five[k+1][2]-five[k][2],2) for k in range(4)]
        if max(gaps)-min(gaps)<0.5 and 2<min(gaps)<9:
            out.append(dict(top=five[0][2],bottom=five[4][2],space=(five[4][2]-five[0][2])/4.0,
                            x0=min(f[0] for f in five),x1=max(f[1] for f in five),ys=[f[2] for f in five]))
            i+=5
        else: i+=1
    return out

if __name__=='__main__':
    pd=page_data(0)
    st=staves(pd)
    print('glyphs',len(pd['glyphs']),'hor',len(pd['hor']),'ver',len(pd['ver']),'curves',len(pd['curves']))
    for i,s in enumerate(st):
        print(i,'top',round(s['top'],1),'bot',round(s['bottom'],1),'space',round(s['space'],2),'x',round(s['x0']),round(s['x1']))
    json.dump(pd,open('p01_vec.json','w'))
