"""Post-lock serialization experiment. Not referenced by the v6.7 runtime.
Only try the fallback when a *parent* overflows with a list of long numeric IDs.
Never discard the nearest directory, change the filename, or alter an existing valid pair.
"""
import re
from text62 import pair62,key
from serialize_v31 import compact_media_text,budget
_RUN=re.compile(r'(?<!\S)[0-9]{6,}(?:\s+[0-9]{6,}){2,}(?!\S)')
def safe_pair(x,flag,vocab):
    try:return pair62(x,flag,vocab),False
    except ValueError as error:
        if str(error)!='mandatory media evidence exceeds budget':raise
        dirs=x.get('folders',[])
        if len(dirs)<2:raise
        parent=compact_media_text(dirs[-2],x['titles'])
        try:budget(parent,48,True)
        except ValueError:pass
        else:raise error
        def collapse(m):
            tokens=m.group().split()
            if any(key(t) and key(t) in key(m.group()) for t in x['titles']):return m.group()
            return tokens[0]+' … '+tokens[-1]
        reduced=_RUN.sub(collapse,parent)
        if reduced==parent:raise
        adjusted={**x,'folders':[*dirs[:-2],reduced,dirs[-1]]}
        return pair62(adjusted,flag,vocab),True
