"""Deterministic pre-tokenization contract. Input count and size fields are numeric."""
from pathlib import Path
import sys
import unicodedata

if not Path(__file__).with_name('hanzi.py').exists():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'reference'))
from hanzi import TRAD_TO_SIMP

REVIEWABLE = {'title_missing','title_mismatch','year_adjacent','season_ambiguous'}
TEMPLATE = [
    'kind={kind} | year={year} | se={se} | flag={flag} | titles={titles}',
    'file={file} | dir={dir} | note={note} | sibling={ok}/{total} | size_gb={size_gb:.2f}'
]


import html
def _fold_latin_accents(value):
    if value.isascii():
        return value
    out = []
    for ch in value:
        if ord(ch) > 127:
            decomp = unicodedata.normalize("NFKD", ch)
            if decomp and decomp[0].isascii() and decomp[0].isalpha():
                out.append("".join(c for c in decomp if unicodedata.category(c) != "Mn"))
                continue
        out.append(ch)
    return "".join(out)


def canonical_text(value):
    return _fold_latin_accents(unicodedata.normalize("NFKC", html.unescape(value)).translate(TRAD_TO_SIMP))



def norm(s):
    return ' '.join(canonical_text(str(s)).split())

def pair(x, flag):
    if flag not in REVIEWABLE:
        raise ValueError('outside reviewable scope')
    series = bool(x.get('episode'))
    args = dict(kind='series' if series else 'movie', year=norm(x.get('year') or 'none'),
                se=f"S{x['season']:02d}E{x['episode']:02d}" if series else 'none',
                flag=flag, titles=' / '.join(map(norm, x['titles'])), file=norm(x['name']),
                dir='/'.join(map(norm, x.get('folders', [])[-2:])),
                note=norm(x.get('share_note') or '')[:80], ok=int(x.get('ok_cnt', 0)),
                total=int(x.get('video_count') or 0), size_gb=(x.get('size') or 0) / 2**30)
    return dict(a=TEMPLATE[0].format(**args), b=TEMPLATE[1].format(**args), flag=flag)


# V3 export copies the frozen regex constants (no rule engine needed on device).
import re
from functools import lru_cache
if Path(__file__).with_name('media_patterns.py').exists():
    from media_patterns import _TECH, EPISODE
else:
    from matching import _TECH, EPISODE

_RISK=re.compile(EPISODE+r'|前传|续集|后传|外传|剧场版|番外|衍生|花絮|预告|特典|重启|特别篇|剪辑版|精简版|(?<![A-Za-z])(?:II+|IV|OVA|SP)(?![A-Za-z])|\d+',re.I)

@lru_cache(maxsize=50000)
def _compact(text,titles):
    s=norm(text)
    protected=[m.span() for m in _RISK.finditer(s) if not m[0].isdigit()]
    for t in titles:
        if t:
            pattern=r'[ ._\\-]+'.join(re.escape(v) for v in t.split())
            protected.extend(m.span() for m in re.finditer(pattern,s,re.I))
    def clean(m):
        v=m[0]
        # No technical marker can swallow part of the target, episode or sequel.
        if any(i<m.end() and j>m.start() for i,j in protected):return v
        if v.lower() in ('it','max','web','hd','hq','dv','kk','nf') and m.start()==0:return v
        if v.isdigit() and (m.start()==0 or s[m.start()-1].isalnum()):return v
        if re.match('内嵌|内封|官方|简繁|简体|繁体|中英|中字|双字|特效|硬|软',v):
            return re.sub(r'^(?:内嵌|内封|官方|简繁|简体|繁体|中英|中字|双字|特效|硬|软)(?:简繁|中英|双语|特效|中文|英文|简体|繁体|字幕|双字|中字|字)*',' ',v)
        return '\x00'
    s=_TECH.sub(clean,s)
    s=re.sub(r'[\[(【]\s*[. _-]*[\])】]',' ',s)
    s=re.sub(r'(?:[ ._]*\x00)+[ ._]*', ' ', s)
    s=' '.join(s.split())
    return s or 'none'


def compact_media_text(text,titles=()):
    return _compact(text,tuple(norm(t) for t in titles))


def budget(text,n,prefer_tail=False):
    if len(text)<=n:return text
    # Keep numeric/edition evidence and a whole release group before the extension.
    keep={i for m in _RISK.finditer(text) for i in range(*m.span())}
    group=re.search(r'(?:^|[- ._])([^ ./_-]{1,24})[. ](?:mkv|mp4|ts|avi|mov|m2ts|wmv)$',text,re.I)
    if group:keep.update(range(*group.span(1)))
    def joined(pos):
        indices=sorted(pos)
        return ''.join((' ' if j and i!=indices[j-1]+1 and not text[i].isspace() and not text[indices[j-1]].isspace() else '')+text[i] for j,i in enumerate(indices))
    if len(joined(keep))>n:raise ValueError('mandatory media evidence exceeds budget')
    order=reversed(range(len(text))) if prefer_tail else range(len(text))
    for i in order:
        if i in keep:continue
        trial=keep|{i}
        value=joined(trial)
        if len(value)<=n:keep=trial
        if len(value)==n:break
    return joined(keep).strip() or 'none'


@lru_cache(maxsize=2)
def tokenizers(vocab):
    from minimal_wordpiece import WordPiece
    return WordPiece(vocab,False),WordPiece(vocab,True)


def fit_v31(a,file,directory,note,counts,gb,vocab=None):
    root=Path(__file__).resolve().parents[1]
    vocab=vocab or (root/'vocab.txt' if (root/'vocab.txt').exists() else root/'models/bge-small-zh-v1.5/vocab.txt')
    wps=tokenizers(str(vocab))
    note=norm(note or 'none')[:64]
    f=budget(file,64)
    d=budget(directory,48,True)
    def form():return f'file={f} | dir={d} | note={note} | sibling={counts} | size_gb={gb}'
    def excess():return max(len(w.ids(a))+len(w.ids(form()))+3 for w in wps)-160
    for field in ('dir','file'):
        text=directory if field=='dir' else file
        n=len(d if field=='dir' else f)
        while excess()>0 and n>(5 if field=='dir' else 12):
            n-=1
            try:value=budget(text,n,field=='dir')
            except ValueError:break
            if field=='dir':d=value
            else:f=value
    if excess()>0:raise ValueError((a,form(),excess()))
    return form()


def pair_v31(x,flag,vocab=None):
    titles=x['titles']
    a=pair(x,flag)['a']
    f=compact_media_text(x['name'],titles)
    d='/'.join(compact_media_text(t,titles) for t in x.get('folders',[])[-2:]) or 'none'
    cnt=str(x.get('sibling_ok',x.get('ok_cnt',0)))+'/'+str(x.get('sibling_total',x.get('video_count',0)))
    gb=x.get('size_gb',(x.get('size') or 0)/2**30)
    return dict(a=a,b=fit_v31(a,f,d,x.get('share_note'),cnt,f'{gb:.2f}',vocab),flag=flag)
