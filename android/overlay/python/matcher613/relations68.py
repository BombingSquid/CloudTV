"""Additional observations on text segments only. No lookup tables of works or decisions."""
from functools import lru_cache
import re
from attributes67 import attrs as legacy, scripts, _YEAR, _EP, _SEASON, _SUFFIX
from text62 import key, MARK, PART

# Match whole, isolated technical terms. Keep title text and the input to BERT unchanged.
_TECH=re.compile(r'(?i)(?<![a-z0-9])(?:[248]k|[0-9]{3,4}p|web[ ._-]*dl|blu[ ._-]*ray|web|vinenc|hdr(?:10)?|hevc|remux|aac|hd|dv|dts|h[ ._-]*26[45]|mkv|mp4|chs|eng|cht|hdri?p)(?![a-z0-9])|中英双[语字]|中文字幕|中英字幕|原声版?|高码版|正片|原盘|国语版?|标清|典藏版?|珍藏版|高清|收藏|内封|全集|电影版?|剧集|首季|全[0-9]+集|双语|字幕|中字|简繁|完结|简中')
_GROUP=re.compile(r'(?i)\s+-[a-z0-9_@-]{2,32}$')
_RANGE=re.compile(r'(?:\d+\s*[-~至到]\s*\d+\s*季|全季|多季|系列|合集)')
_SHOW=re.compile(r'(?i)分集|剧集|电视[剧版]|(?:动画|网|剧)版|全\d+集|第\d+[集话]|(?<![a-z])(?:ep|e)\d+')
_FILM=re.compile(r'电影|正片|剧场版|院线版')
_MEDIA=re.compile(r'(?i)(?<![a-z])(?:mv|trailer|teaser|ost|preview|sample|bonus)(?![a-z])|花絮|宣传片|解说|幕后|预告|片段|主题曲')
_ROMAN=re.compile(r'(?i)(?<![a-z])(?:part\s*\d+|ii+|iv|vol\s*\d+)(?![a-z])|第[一二三四五六七八九十0-9]+部')

@lru_cache(maxsize=45000)
def terms(s):
    return frozenset(s),frozenset(zip(s,s[1:]))

def overlaps(a,b):
    if not a or not b:return [0.]*6
    u,v=terms(a);w,z=terms(b)
    return [float(a in b),float(b in a),len(u&w)/len(u),len(u&w)/len(w),
            len(v&z)/max(1,len(v)),len(v&z)/max(1,len(z))]

def relation(a,aliases):
    if not a:return [0.]*8
    vals=[overlaps(a,t)+[float(t==a),float(bool(t) and a.startswith(t))] for t in aliases if t]
    return list(map(max,zip(*vals))) if vals else [0.]*8

def fields(s):
    return key(_TECH.sub(' ',MARK.sub(' ',_GROUP.sub('',s))))

def extra(pair,raw=None):
    prefix,stamp,title=pair['a'].split(' | ',2)
    name,path,note,_,_=[a.partition('=')[2] for a in pair['b'].split(' | ',4)]
    dirs=[] if path=='none' else path.rsplit('/',1)
    seq=[_SUFFIX.sub('',name),dirs[-1] if dirs else '',dirs[0] if len(dirs)==2 else '',note if note!='none' else '']
    short=[fields(s) for s in seq]
    aliases=[key(s) for s in title.split(' / ') if key(s)]
    segments=[[scripts(t)[i] for t in aliases if scripts(t)[i]] for i in range(2)]
    series=prefix[-1]=='剧'
    year=(str((raw or {}).get('released') or '')[:4] if series else stamp)
    y=int(year) if year.isdecimal() else None
    result=[]
    for s,v in zip(seq,short):
        k=key(s)
        years=[int(a) for a in _YEAR.findall(s)]
        dist=min((abs(t-y) for t in years),default=None) if y else None
        outside=s.casefold()
        for a in sorted(title.split(' / '),key=len,reverse=True):
            if a:outside=outside.replace(a.casefold(),' ')
        evidence=[_EP,_SEASON,_RANGE,_SHOW,_FILM,_MEDIA,PART,_ROMAN]
        result.extend(float(bool(pattern.search(outside))) for pattern in evidence)
        result.extend([float(dist==0),float(dist==1),float(dist is not None and dist>=2),
                       float(dist is not None and dist>=5),float(bool(years) and bool(y) and min(years)>y),
                       float(bool(years) and bool(y) and max(years)<y),float(s.strip().startswith('第')),
                       float(bool(re.search('首季|首播季',outside))),float(not v),min(len(v),20)/20.])
        result+=relation(v,aliases)
        for i in range(2):
            t=scripts(v)[i]
            result+=relation(t,segments[i])
            result.extend([float(bool(t)),float(bool(t and segments[i]))])
        nums=set(re.findall(r'\d+',k))
        nums_t=set(re.findall(r'\d+',title))
        result.extend([float(bool(nums_t-nums)),float(bool(nums-nums_t-{year})),float(bool(nums&nums_t)),float(bool(nums_t) and nums==nums_t)])
    for i,j in [(0,1),(0,2),(0,3),(1,2),(1,3),(2,3)]:
        for script in range(2):
            result+=overlaps(scripts(short[i])[script],scripts(short[j])[script])
    assert len(result)==272
    return result

def attrs(pair,raw=None):
    return legacy(pair,raw)+extra(pair,raw)
