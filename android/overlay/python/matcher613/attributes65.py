import re
from functools import lru_cache
from text62 import key,clean,EXT
VOCS=['名季年缺','中双号同尾异数短空近部首','无连隔','无版部','外无汉英','同异无邻','同异无邻','中双号同尾异数短空近部首','中双号同尾异数短空近部首','全多无','众单少零','无有','无有','剧影']
@lru_cache(maxsize=65536)
def terms(s):
    return set(s),set(zip(s,s[1:])),set(re.findall(r'\d+',s))
def overlap(x,y):
    a,b,d=terms(x)
    u,v,e=terms(y)
    return [len(l&r)/max(1,len(q)) for l,r in [(a,u),(b,v)] for q in (l,r)]+[int(x in y and bool(x)),int(y in x and bool(y)),float(bool(d-e)),float(bool(e-d))]
def attrs(row):
    prefix,stamp,raw=row['a'].split(' | ',2)
    file,folder,note,counts,size=[p.partition('=')[2] for p in row['b'].split(' | ',4)]
    path=folder.split('/')[-1]
    ts=tuple(sorted({key(a) for a in raw.split(' / ') if key(a)},key=lambda x:(-len(x),x)))
    def attr(s):
        target=s.lower()
        return [float(bool(re.search(p,target))) for p in
            ('[一-龥]','[a-z]{3}','[あ-ヿ가-힣]',r'\d','[2-9]','1','[一二三四五六七八九十]',r'第.{1,3}部',r'(?<!\d)\d{4}(?!\d)')]
    output=[float(t==c) for t,v in zip(prefix,VOCS,strict=True) for c in v]
    output.extend(float(c in counts) for c in '全有零')
    output.extend(float(c==size) for c in '小中大无')
    output.extend(attr(raw))
    output.extend([float(len(ts)>1),min(1,len(ts[0])/15.)])
    f=EXT.sub('',file)
    fields=[f,path,note]
    stripped=[]
    for s in fields:
        a=clean(s,ts)
        stripped.append(a)
        output.extend(attr(s))
        output.extend(attr(a))
        output.extend([min(1,len(a)/12.),float(a.isdigit()),float(not a)])
        out=[overlap(a,t) for t in ts]
        output.extend(max(x) for x in zip(*out))
        output.extend(float(any(q in key(s) for q in ts if cond(q))) for cond in (lambda t:t.isascii(),lambda t:not t.isascii()))
        # Text left and right of a complete target. Exact years are counted separately.
        k=key(s)
        q=next((t for t in ts if t in k),None)
        l,_,r=k.partition(q) if q else ('','','')
        output.extend([float(bool(l)),float(bool(r)),float(bool(r) and r[0].isdecimal()),float(bool(r) and r.startswith(stamp.lower())),float(bool(r) and r.startswith('1'))])
    for a,b in ((0,1),(0,2),(1,2)):
        output.extend(overlap(stripped[a],stripped[b]))
    return output

