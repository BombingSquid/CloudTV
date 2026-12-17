"""Read-only lexical evidence for the classifier. No catalogue is required on device."""
import re
from functools import lru_cache
from edition69 import attrs as original,residual
from attributes67 import _SUFFIX,_YEAR
from text62 import key
from relations68 import overlaps
_UNIT=re.compile(r'[a-z]+|[0-9]+|[\u3400-\u9fff]|[\u3040-\u30ff]+|[\uac00-\ud7a3]+')
def tokens(text):return tuple(_UNIT.findall(text.lower()))
def parts(text,group):
    if group==0:return ''.join(re.findall(r'[\u3400-\u9fff]',text))
    return ''.join(re.findall(r'[a-z]',text))
def coverage(s,t):
    if not s or not t:return [0.]*4
    u,v=set(s),set(t)
    return [len(u&v)/len(u),len(u&v)/len(v),float(u==v),float(s==t)]
def extra(r,raw=None):
    code,stamp,title=r['a'].split(' | ',2)
    name,path,note,_,_=[p.partition('=')[2] for p in r['b'].split(' | ',4)]
    dirs=path.rsplit('/',1) if path!='none' else []
    seq=[_SUFFIX.sub('',name),dirs[-1] if dirs else '',dirs[0] if len(dirs)>1 else '',note if note!='none' else '']
    target=[x for x in title.split(' / ') if key(x)]
    year=str((raw or {}).get('released') or '')[:4] if code[-1]=='剧' else stamp
    names=[];yrs=[];letters=[];features=[];match=[]
    for s in seq:
        v=residual(s)
        names.append(v)
        years=set(_YEAR.findall(s));yrs.append(years)
        zz=tokens(s)
        features+=list(map(max,zip(*(coverage(zz,tokens(t)) for t in target)))) if target else [0.]*4
        pair=[];langs=[]
        for g in (0,1):
            z=parts(v,g)
            pair.append(z)
            nameset=[parts(key(t),g) for t in target if parts(key(t),g)]
            exact=bool(z and z in nameset)
            contains=any(t in z for t in nameset)
            langs.append(contains)
            features.extend([not z, bool(z and not nameset),exact,contains,any(z and t.startswith(z) for t in nameset),
                    any(z and z.startswith(t) for t in nameset),any(z and z.endswith(t) for t in nameset),
                    year in years and contains, bool(years and year not in years and contains), min(len(z),32)/32])
        letters.append(pair);match.append(langs)
    for i,j in [(0,1),(0,2),(0,3),(1,2),(1,3),(2,3)]:
        for g in (0,1):
            a,b=letters[i][g],letters[j][g]
            together=bool(a and b and (a in b or b in a))
            features.extend([together,together and match[i][1-g],together and match[j][1-g],
                together and not match[i][g] and not match[j][g],
                bool(a and b and not together),bool(a and b and a==b),
                together and bool(yrs[i]&yrs[j]),together and year in (yrs[i]|yrs[j])])
    assert len(features)==192
    return [float(v) for v in features]
def attrs(r,raw=None):return original(r,raw)+extra(r,raw)
