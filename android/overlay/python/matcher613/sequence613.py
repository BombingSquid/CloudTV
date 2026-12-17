"""Additional sequence comparisons. No decisions or score adjustments. Code-point based, no external tokenizer."""
import re
from functools import lru_cache
from align611 import attrs as previous,READING,CUT,ORD,ordinal,han,letters
from edition69 import _FMT2,_FMT,_YEAR,_SUFFIX
from relations68 import _TECH,_GROUP
from text62 import MEDIA,MARK,key
WIDTH=1767
# LCS bitset width is bounded by the first 64 codepoints. Kotlin can also use a two-row DP.
@lru_cache(30000)
def masks(a):
    d={}
    for i,ch in enumerate(a):d[ch]=d.get(ch,0)|(1<<i)
    return d
@lru_cache(60000)
def compare(a,b):
    a,b=a[:64],b[:64]
    if not a or not b:return (0.,)*8
    lut=masks(a);bits=0
    for ch in b:
        x=bits|lut.get(ch,0)
        bits=x&~(x-((bits<<1)|1))
    n=bits.bit_count()
    return (n/len(a),n/len(b),2*n/(len(a)+len(b)),a==b,a in b,b in a,b.startswith(a) and len(b)>len(a),b.endswith(a) and len(b)>len(a))
@lru_cache(40000)
def channels(s):
    h=han(s);e=letters(s)
    initials=''.join(READING.get(c,c)[0] for c in s if c.isalpha())
    return (s,h,e,initials)
@lru_cache(50000)
def clean(s):
    # Compute observations only. Never rewrite the strings sent to either encoder.
    out=ORD.sub(ordinal,MARK.sub(' ',s))
    out=_TECH.sub(' ',_FMT.sub(' ',_FMT2.sub(' ',MEDIA.sub(' ',CUT.sub(' ',_GROUP.sub(' ',out))))))
    return key(out)
def extra(r,raw=None):
    profile,stamp,aliases=r['a'].split(' | ',2)
    file,dirs,note,_,_=[p.partition('=')[2] for p in r['b'].split(' | ',4)]
    path=[] if dirs=='none' else dirs.rsplit('/',1)
    source=[_SUFFIX.sub('',file),path[-1] if path else '',path[0] if len(path)==2 else '',note if note!='none' else '']
    targets=[channels(key(ORD.sub(ordinal,a))) for a in aliases.split(' / ') if key(a)]
    texts=[];out=[]
    for value in source:
        ch=channels(clean(value));texts.append(ch)
        for k,name in enumerate(ch):
            stats=[compare(q[k],name) for q in targets if q[k]]
            out.extend(map(max,zip(*stats)) if stats else (0.,)*8)
        n=ch[0];starts=[n.partition(v[0]) for v in targets if v[0] and v[0] in n]
        head=min((len(t[0]) for t in starts),default=64)
        tail=min((len(t[2]) for t in starts),default=64)
        out.extend([not n,bool(n and n.isdecimal()),n.isdecimal() and len(n)<=3,
              not ch[1] and not ch[2],head==1,tail==1,1<head<64,1<tail<64])
    for i,j in ((0,1),(0,2),(0,3),(1,2),(1,3),(2,3)):
        for a,b in zip(texts[i],texts[j]):out.extend(compare(a,b)[:4])
    assert len(out)==256
    return list(map(float,out))
def attrs(r,raw=None):return previous(r,raw)+extra(r,raw)
