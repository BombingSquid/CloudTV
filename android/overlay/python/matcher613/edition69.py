"""Character evidence after aligning target aliases. Only measurements, never decisions."""
import re
from attributes67 import _YEAR,_SUFFIX,_FMT,_START,_SEASON,_EP,scripts
from text62 import key,MARK
from relations68 import attrs as original, overlaps,_TECH,_GROUP
_FMT2=re.compile(r'(?i)(?:[248]K|[1-9]\d{2,3}(?:p|i)|[1-9]\d{1,2}fps|[1-9]\d?\.?\d?GB|\d+帧|\d+位|[xh]26[45]|\d+(?:\.\d+)?(?:bit|GB)|[0-9]{2,3}分钟|[0-9]+集全|全[0-9]+集|国语|原声|蓝光|英字|[中双简繁英粤日法韩泰国]{1,4}[语文字幕配]+|音[频轨]|无[水删]|双[语字]|[高臻]码率|臻彩|流媒体|导演剪辑版|杜比视界|繁简|特效|[一二三四五六七八九十]区|外挂|内嵌|\b(?:ch[st]|hdr|uhd|dv|avc|dts|eng|aac|imax|hdr10|bluray|truehd|atmos|vinenc)\b)')
_NUM=re.compile('[0-9]+')
def residual(s):
    s=_GROUP.sub('',s)
    s=_FMT2.sub(' ',s)
    return key(_FMT.sub(' ',_TECH.sub(' ',MARK.sub(' ',s))))
def dist(a,b):
    if not a or not b:return [0.]*4
    i=next((i for i,(l,r) in enumerate(zip(a,b)) if l!=r),min(len(a),len(b)))
    j=next((i for i,(l,r) in enumerate(zip(a[::-1],b[::-1])) if l!=r),min(len(a),len(b)))
    size=max(len(a),len(b))
    return [i/size,j/size,min(i+j,len(a),len(b))/size,float(i+j>=size-1)]
def profile(r,raw):
    prefix,stamp,ts=r['a'].split(' | ',2)
    name,path,note,sib,gb=[a.partition('=')[2] for a in r['b'].split(' | ',4)]
    dirs=[] if path=='none' else path.rsplit('/',1)
    fields=[_SUFFIX.sub('',name),dirs[-1] if dirs else '',dirs[0] if len(dirs)==2 else '',note if note!='none' else '']
    series=prefix[-1]=='剧'
    year=str((raw or {}).get('released') or '')[:4] if series else stamp
    aliases=sorted({key(t) for t in ts.split(' / ')}-{''},key=lambda v:(-len(v),v))
    nums=set(_NUM.findall(ts))
    y=year if year.isdecimal() else ''
    result=[]
    texts=[];years=[];number=[]
    for s in fields:
        w=residual(s)
        yy=set(_YEAR.findall(s))
        years.append(yy)
        clean=w.replace(y,'') if y and y not in nums else w
        texts.append(clean)
        digits=set(_NUM.findall(clean))
        number.append(digits)
        rem=clean
        for t in aliases:rem=rem.replace(t,'')
        n=set(_NUM.findall(rem))
        result.extend([bool(clean),not rem and bool(clean),bool(rem),len(rem)==1,min(10,len(rem))/10,
                       bool(n),bool(n-nums),bool(nums-digits),nums==digits,bool(n-{'1'}),bool(n&{'1'}),
                       any(len(v)==4 for v in n),bool(n-{'0','1','01'} and yy),bool(yy),y in yy,len(yy)>1,bool(yy-{y}),
                       any(v.endswith(tuple('0123456789')) and v[:-1] and v[:-1] in clean and v not in clean for v in aliases)])
        for k in [0,1]:
            lang=scripts(clean)[k]
            target=[scripts(t)[k] for t in aliases if scripts(t)[k]]
            rest=lang
            for v in target:rest=rest.replace(v,'')
            sim=[dist(lang,t) for t in target]
            result.extend(list(map(max,zip(*sim))) if sim else [0.]*4)
            result.extend([bool(lang),bool(rest),len(rest)==1,bool(rest and yy),bool(lang and not target),
                         bool(lang and target and lang not in target),bool(lang and not rest),min(10,len(rest))/10])
    for i,j in [(0,1),(0,2),(0,3),(1,2),(1,3),(2,3)]:
        a,b=texts[i],texts[j]
        u,v=years[i],years[j]
        d,e=number[i],number[j]
        result.extend([bool(u&v),y in u&v,bool(u and v and not u&v),bool(d&e),bool(d-e),bool(e-d),float(bool(a and a==b)),bool(a and b and a not in b and b not in a)])
    assert len(result)==216
    return [float(v) for v in result]
def attrs(r,raw=None):
    return original(r,raw)+profile(r,raw)
