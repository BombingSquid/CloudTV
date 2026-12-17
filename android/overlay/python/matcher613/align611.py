"""Measures between the query and each field. These values never make a routing or acceptance decision."""
import re
from pathlib import Path
from functools import lru_cache
from text62 import key,MARK
from attributes67 import _SUFFIX,_YEAR,_FMT
from edition69 import _FMT2
from relations68 import _TECH,_GROUP
from links610 import attrs as prior
READING=dict(row.split('\t') for row in Path(__file__).with_name('reading.tsv').read_text(encoding='utf8').splitlines())
ORD=re.compile(r'(?i)(?:第\s*([一二三四五六七八九十]|[0-9]{1,2})\s*[部篇章]|(?<![a-z])(?:part|vol|volume)[ ._-]*([0-9]{1,2})|(?<![a-z])(ii|iii|iv|vi|vii|viii|ix|v)(?![a-z]))')
ROMAN=['','i','ii','iii','iv','v','vi','vii','viii','ix']
CN='零一二三四五六七八九十'
def ordinal(m):
    v=next(s.lower() for s in m.groups() if s)
    return str(CN.index(v) if v in CN else ROMAN.index(v) if v in ROMAN else int(v))
COUNT=re.compile('[0-9]+')
CUT=re.compile(r'(?i)(?:[0-9]{1,3}\s*(?:分[钟鐘]|mins?\b|周年|[帧幀]|fps)|[0-9]{1,2}\s*(?:bit|声道)|(?:[0-9]{1,3}\s*)?(?:周年纪念|周年修复|周年版)|导演剪辑版?|加长版?|未删[减节]|修复版?|纪念版|扩展版|重制版|特别收录|特效字幕|双语字幕|对白[画面内外黑边]+|原声版|剧场公映版|蓝光原盘|(?<![a-z])(?:extended|anniversary|remaster(?:ed)?|unrated|theatrical|cut)(?![a-z]))')
def digits(s):return frozenset(t.lstrip('0') or '0' for t in COUNT.findall(s))
def letters(s):return ''.join(re.findall('[a-z]',s.lower()))
def han(s):return ''.join(re.findall('[\u3400-\u9fff]',s))
@lru_cache(maxsize=30000)
def spell(s):
    parts=[READING.get(c,c) for c in s.lower() if c.isalnum()]
    return ''.join(parts),''.join(x[0] for x in parts if x)
@lru_cache(maxsize=48000)
def query(title):
    terms=[ORD.sub(ordinal,t) for t in title.split(' / ') if key(t)]
    keys=[key(t) for t in terms]
    nums=digits(' '.join(terms))
    chinese=[han(t) for t in terms if han(t)]
    eng=[letters(t) for t in terms if letters(t)]
    full=[spell(t)[0] for t in chinese if len(t)>1]
    initials=[spell(t)[1] for t in chinese if len(t)>1]
    return keys,nums,chinese,eng,full,initials
def overlap(nums,t):
    return [bool(nums),bool(nums&t),bool(nums-t),bool(t-nums),bool(nums and t==nums),bool(nums and t and nums.isdisjoint(t))]
def part(x,terms):
    if not x:return [0.]*5
    return [bool(terms),x in terms,any(t in x for t in terms),any(x in t for t in terms),any(x==t or x.startswith(t) for t in terms)]
def extra(r,raw=None):
    prefix,stamp,title=r['a'].split(' | ',2)
    file,path,note,_,_=[t.partition('=')[2] for t in r['b'].split(' | ',4)]
    dirs=path.rsplit('/',1) if path!='none' else []
    seq=(_SUFFIX.sub('',file),dirs[-1] if dirs else '',dirs[0] if len(dirs)>1 else '',note if note!='none' else '')
    targets,nums,zh,en,full,short=query(title)
    year=str((raw or {}).get('released') or '')[:4] if prefix[-1]=='剧' else stamp
    result=[bool(nums),len(nums)>1,'1' in nums,bool(zh and en)]
    dlist=[]
    for s in seq:
        years=set(_YEAR.findall(s))
        editions=CUT.findall(s)
        orig=ORD.sub(ordinal,MARK.sub(' ',s))
        clean=_TECH.sub(' ',_FMT.sub(' ',_FMT2.sub(' ',CUT.sub(' ',_GROUP.sub(' ',orig)))))
        core=key(clean)
        ds=digits(clean);dlist.append(ds)
        result+=overlap(ds,nums)
        result+=[bool(ORD.search(s)),bool(editions),bool(digits(orig)-ds),bool(ds-{'1'}),len(ds)>1,
                 bool(years),year in years,bool(years-{year}),bool(years and year not in years),bool(zh and han(s)),bool(en and letters(s))]
        result+=part(han(core),zh)+part(letters(core),en)
        result+=[not core,core in targets,any(t in core for t in targets),any(t and t in core and t[-1].isdigit() for t in targets)]
        latin=letters(core)
        phonetic=spell(han(core))[0]
        result+=[bool(latin and latin in full),bool(latin and latin in short),any(t in latin for t in full),
                 any(t in latin for t in short if len(t)>=3),bool(phonetic and phonetic in full),
                 any(t in phonetic for t in full),bool(han(core) and han(core) in zh),bool(core and ds and ds<=nums and year in years),
                 bool(ds and nums and ds!=nums and year in years),bool(ds and nums and ds==nums and not years),
                 bool(zh and han(core) and han(core) not in zh and not any(t in han(core) for t in zh)),
                 bool(en and latin and latin not in en and not any(t in latin for t in en)),any(t and t==key(orig) for t in targets)]
    for i,j in ((0,1),(0,2),(0,3),(1,2),(1,3),(2,3)):
        a,b=dlist[i],dlist[j]
        result.extend([bool(a&b),bool(a and b and not a&b)])
    assert len(result)==192,len(result)
    return [float(v) for v in result]
def attrs(r,raw=None):return prior(r,raw)+extra(r,raw)
