"""BERT input. Descriptive scalars only, never an acceptance decision."""
import re
from serialize_v31 import norm,compact_media_text,fit_v31,REVIEWABLE
from functools import lru_cache

ROUTES={'title_mismatch':'名','title_missing':'缺','season_ambiguous':'季','year_adjacent':'年'}
MARK=re.compile(r'(?i)(?<![a-z])s\d{1,3}(?:[. _-]*e\d+)?|第.{1,4}?[季集话]|全\d+集|\d+\s*[-~至到]\s*\d+\s*[季部]|(?<!\d)(?:19|20)\d{2}(?!\d)')
EXT=re.compile(r'(?i)\.(?:mkv|mp4|avi|mov|iso|ts|m2ts|wmv|m4v|webm)$')
PART=re.compile(r'(?i)第[一二两三四五六七八九十\d]+部|前传|续集|后传|外传|剧场版|番外|衍生|先导|花絮|预告|特典|重启|特别篇|精简版|纯享|合剪|剪辑版|速看|(?<![a-z])(?:ii+|iv|ova|sp)(?![a-z])')
def key(t):return ''.join(c for c in t.lower() if c.isalnum())

def similarity(a,b):
    # Dice similarity of adjacent character sets. No dictionary or transliteration.
    if min(len(a),len(b))<2:return 0.
    def pairs(t):return set(zip(t,t[1:]))
    x,y=pairs(a),pairs(b)
    return 2*len(x&y)/(len(x)+len(y))

# Treat common audio, language and packaging terms as media attributes when
# measuring overlaps only. The serialized file still includes the original words.
MEDIA=re.compile(r'(?i)(?<![a-z])(?:\d+k|hd\d{3,4}p?|[248]k(?:hdr)?|[a-z]*\d{3,4}p|vinenc|\d+audios?|chs|eng|remastered|imax|mkv|mp4|国语)(?![a-z])|(?:国|粤|英|中|日|韩|法|原声|双|三|多|简|繁|原生|高清|内封|内嵌|特效|官方|电影|电影版)*(?:字幕|简中|双字|中字|双语|语|音轨|配音|原声|小体积|原盘|完整版|正片|版本|蓝光|国配|粤配|\d+帧)(?:版)?')
INDEX=re.compile(r'(?i)^(?:[. _-]*\[.{1,12}?\]|[. _-]*【.{1,12}?】|top\s*\d+|[a-z][ ._-]+|\d{1,2}[ ._-]+)')
def clean(s,aliases):
    raw=key(s)
    if raw in aliases:return raw
    # A year or episode inside an alias is part of the title.
    for t in aliases:
        if raw.startswith(t) and any(c.isdigit() for c in t) and MARK.search(s):
            rest=raw[len(t):]
            if not rest or re.match(r'^(?:19|20)\d{2}|^s\d+e\d+',rest):return t
            return raw
    text=MARK.split(s,1)[0].strip()
    plain=key(text)
    if plain in aliases:return plain
    text=MEDIA.sub(' ',text)
    compact=key(text)
    if compact=='none':return ''
    if any(t in compact for t in aliases):return compact
    shorter=key(INDEX.sub('',text,1))
    return shorter or compact

@lru_cache(58000)
def align(s,aliases):
    if not s:return '空'
    if s in aliases:return '同'
    if s.isdigit():return '数'
    for a in aliases:
        if a not in s:continue
        b,c=s.split(a,1)
        if b:return '尾' if not c else '中'
        if c[0].isdigit():return '号'
        if c in aliases or a[-1].isascii()!=c[0].isascii():return '双'
        return '首'
    if any(s in t for t in aliases):return '短'
    best=max((similarity(s,t) for t in aliases),default=0.)
    return '近' if best>=.55 else '部' if best>=.20 else '异'

def profile(x,f,paths,note):
    ts=tuple(sorted({key(norm(t)) for t in x['titles'] if key(norm(t))},key=lambda x:(-len(x),x)))
    raw=EXT.sub('',norm(x['name']))
    year=str(x.get('year') or (x.get('released') or '')[:4])
    def years(s):
        nums=re.findall(r'(?<!\d)(?:19|20)\d\d(?!\d)',s)
        if not nums or not year.isdecimal():return '无'
        if year in nums:return '同'
        return '邻' if any(abs(int(n)-int(year))==1 for n in nums) else '异'
    p=clean(EXT.sub('',f),ts)
    folder=next((clean(s,ts) for s in reversed(paths) if clean(s,ts)),'')
    caption=clean(note,ts)
    script='汉' if re.search('[一-龥]',p) else '英' if re.search('[a-z]',p) else '外' if any(c.isalpha() for c in p) else '无'
    attached='无'
    k=key(raw)
    for a in ts:
        if not k.startswith(a):continue
        tail=k[len(a):]
        if tail and tail[0].isdecimal():
            attached='连' if any(key(raw[:i])==a and v.isdigit() and raw[i-1].isalnum() for i,v in enumerate(raw) if i) else '隔'
        break
    part=next((m.group() for m in PART.finditer(raw) if not any(key(m.group()) in t for t in ts)),'')
    typ='无' if not part else '部' if part.startswith('第') else '版'
    ctx=' '.join(paths+[note])
    scope='多' if re.search(r'\d+\s*[-~至到]\s*\d+\s*[季部]|多季|全季|系列合集',ctx) else '全' if re.search('全.{1,3}集|全集|完结',ctx) else '无'
    n=x.get('sibling_total',x.get('video_count',0)) or 0
    count='零' if n==0 else '单' if n==1 else '少' if n<=6 else '众'
    # Overlap with the caption and either of the two nearest folders, separately.
    bridge='有' if any(t in key(note) for t in ts) and any(len(b)>1 and b in key(note) and b not in ts for b in (p,folder)) else '无'
    digits='有' if re.search(r'\d',folder) else '无'
    return ''.join([align(p,ts),attached,typ,script,years(raw),years(' '.join(paths)),align(folder,ts),align(caption,ts),scope,count,bridge,digits,'剧' if x.get('episode') else '影'])

WIDTH=14
def pair62(x,flag,vocab=None):
    titles=x['titles']
    se=f"S{x['season']:02d}E{x['episode']:02d}" if x.get('episode') else str(x.get('year') or 'none')
    f=compact_media_text(x['name'],titles)
    paths=[compact_media_text(t,titles) for t in x.get('folders',[])[-2:]]
    desc=ROUTES[flag]+profile(x,f,paths,norm(x.get('share_note') or '')[:64])
    assert len(desc)==WIDTH
    a=' | '.join([desc,se,' / '.join(map(norm,titles))])
    count=x.get('sibling_total',x.get('video_count',0)) or 0
    good=x.get('sibling_ok',x.get('ok_cnt',0)) or 0
    counts=('零' if not good else '全' if good==count else '有')+'/'+desc[10]
    size=x.get('size_gb',(x.get('size') or 0)/2**30)
    # Coarse bins keep unrelated copies from being identified by exact byte counts.
    bucket='无' if not size else '小' if size<1 else '中' if size<5 else '大'
    b=fit_v31(a,f,'/'.join(paths) or 'none',x.get('share_note'),counts,bucket,vocab)
    return dict(a=a,b=b,flag=flag)
