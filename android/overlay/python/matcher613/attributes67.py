"""Stateless field comparisons for the learned evidence branch. No decisions, lists of works or score offsets."""
import re
from functools import lru_cache
from text62 import key,MARK,PART
from attributes65 import attrs as base_attrs
from serialize_v31 import norm
_CJK=re.compile('[\u3400-\u9fff]')
_LAT=re.compile('[a-z]',re.I)
_SUFFIX=re.compile(r'(?i)(?:^|[ ._-])(?:mkv|mp4|avi|mov|flv|ts|iso|wmv|m4v|webm|m2ts)$')
_YEAR=re.compile(r'(?<!\d)(?:19|20)\d{2}(?!\d)')
_SEASON=re.compile(r'(?i)(?:s(?:eason)?[. _-]*0*(\d{1,2})(?!\d)|第\s*([零一二三四五六七八九十两\d]{1,3})\s*季)')
_EP=re.compile(r'(?i)(?:s\d{1,2}[._ -]*)?e(?:p)?[._ -]*0*(\d{1,3})(?!\d)|第\s*(\d{1,3})\s*[集话]')
_FMT=re.compile(r'(?i)(?:[248]k|\d{3,4}[pi]|(?:x|h)\.?26[45]|hdr\d*|web[ ._-]*dl|hevc|aac|web|dv|remux|\d+fps|\d+帧|\d+(?:\.\d+)?g[b]?|超清|蓝光|电影版|电影|国粤|国语|高清|1080|双语|中字|中文字幕|字幕|正片|完整(?:版)?|修复版|未删减|加长版|收藏版|珍藏版|高码版|流媒体版|配音|简体|繁体|普通话|完结|全\d+集|全集)')
_START=re.compile(r'(?i)^(?:\s*(?:\d{5,}_|[a-z][ ._-]+|\[[^\]]{1,15}\]|【[^】]{1,15}】))+')
def number(s):
    if s.isdecimal():return int(s)
    if s=='两':return 2
    if '十' in s:
        a,_,b=s.partition('十')
        return (number(a) if a else 1)*10+(number(b) if b else 0)
    return '零一二三四五六七八九'.find(s)
def numeric(values,target):
    return [bool(values),target in values,any(x!=target for x in values) if target is not None else False,len(values)>1]
def clean_piece(text):
    v=_START.sub('',text)
    return key(_FMT.sub('',MARK.sub(' ',v)))
@lru_cache(36000)
def scripts(s):
    return ''.join(_CJK.findall(s)),''.join(_LAT.findall(s)).lower(),''.join(c for c in s if c.isdecimal())
@lru_cache(36000)
def parts(s):
    return set(s),set(zip(s,s[1:]))
def comp(a,b):
    if not a or not b:return (0.,)*6
    ca,da=parts(a);cb,db=parts(b)
    return (a==b,a in b,b in a,len(ca&cb)/len(ca|cb),len(da&db)/max(1,len(da|db)),min(len(a),len(b))/max(len(a),len(b)))
def maxcols(seq,n):
    return [max(u) for u in zip(*seq)] if seq else [0.]*n
def title_features(t,k,s,year):
    left,_,right=k.partition(t)
    nl=len(left);nr=len(right)
    found=t in k
    m=re.match(r'\d+',right)
    n=m[0] if m else ''
    pre=left[-1:] if found else ''
    nxt=right[:1]
    def lang(c):return 1 if _CJK.match(c) else 2 if _LAT.match(c) else 0
    return [found and not left,found and not right,found and bool(left),found and bool(right),found and nl>1,found and nr>1,
            found and lang(pre)==lang(t[0])!=0,found and lang(nxt)==lang(t[-1])!=0,
            bool(n),n=='1',len(n) in (1,2) and n!='1',len(n)==4,n==year and bool(year),
            bool(n and n!=year and n!='1'),bool(n and n not in ('1',year) and not right[len(n):]),
            bool(n and re.match('(?:19|20)[0-9]{2}',n)),bool(n and any(c.isdecimal() for c in t)),
            bool(found and (nl+nr)==0),bool(found and nl+nr<=1)]
def attrs(r,raw=None):
    raw=raw or {}
    base=base_attrs(r)
    prefix,stamp,title=r['a'].split(' | ',2)
    name,folder,note,_,_=[v.partition('=')[2] for v in r['b'].split(' | ',4)]
    name=_SUFFIX.sub('',name)
    path=[s for s in folder.split('/') if s.lower() not in ('none','')]
    if note=='none':note=''
    aliases=tuple(sorted(set(filter(None,(key(x) for x in title.split(' / ')))),key=lambda s:(-len(s),s)))
    if not aliases:raise ValueError('empty aliases')
    series=prefix[-1]=='剧'
    digits=re.findall('[0-9]+',stamp)
    year=str(raw.get('released') or '')[:4] if series else stamp
    if not year.isdecimal():year=''
    season=int(digits[0]) if series else None
    episode=int(digits[1]) if series else None
    fields=[name,path[-1] if path else '',note,' '.join(path[:-1])]
    short=[clean_piece(s) for s in fields]
    out=[bool(raw.get('multi_season')),bool(season and season>1),len(path)>1, bool(year),
         bool(re.search(r'\d',title)),any(a[-1].isdecimal() for a in aliases),any(a[-1:]=='1' for a in aliases),
         bool(_CJK.search(title)),bool(_LAT.search(title)),len(aliases)>1]
    for s,c in zip(fields,short):
        k=key(s)
        zh,en,ns=scripts(c)
        ss={number(m[1] or m[2]) for m in _SEASON.finditer(s)}
        ep={number(m[1] or m[2]) for m in _EP.finditer(s)}
        yrs=set(_YEAR.findall(s))
        out+=numeric(ss,season)+numeric(ep,episode)+numeric(yrs,year or None)
        out+=[bool(year and any(abs(int(y)-int(year))==1 for y in yrs)),not k,not c,bool(c and c.isdecimal()),
              bool(zh),bool(en),bool(ns),bool(en and zh),min(len(zh),10)/10,min(len(en),18)/18,
              bool(PART.search(s)),bool(re.search(r'\d+\s*[-~至到]\s*\d+\s*[季部]|合集|系列',s)),
              bool(re.search(r'全\s*\d+\s*[集话]|完结|全集',s)),bool(re.search(r'(?i)\b(?:mv|trailer|sample|extras)\b',s)),
              bool(re.search(r'剧版|剧集|动画版|真人版|电影版|重制版',s)),bool(re.search(r'(?i)\b(?:part|vol|chapter)\W*\d|第.{1,3}部|\b(?:ii+|iv)\b',s)),
              any(t==k or t==c for t in aliases),any(t in k for t in aliases),any(t in c for t in aliases)]
        out+=maxcols([title_features(t,k,s,year) for t in aliases],19)
        out+=maxcols([comp(t,c) for t in aliases],6)
        for i,z in enumerate((zh,en,ns)):
            ts=[scripts(t)[i] for t in aliases if scripts(t)[i]]
            out+=maxcols([comp(t,z) for t in ts],6)+[bool(ts and z),bool(z and not ts)]
        target_numbers=set(v for t in aliases for v in re.findall(r'\d+',t))
        nums=set(re.findall(r'\d+',c))
        out+=[bool(nums&target_numbers),bool(nums-target_numbers),bool(target_numbers-nums),
              any(len(u)>1 and u in k for t in aliases for u in [t.rstrip('0123456789')] if u!=t and t not in k)]
    for a,b in ((0,1),(0,2),(1,2),(3,2)):
        out+=comp(short[a],short[b])
        for i in (0,1):out+=comp(scripts(short[a])[i],scripts(short[b])[i])
    return base+[float(x) for x in out]
