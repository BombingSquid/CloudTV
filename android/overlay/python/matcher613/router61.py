"""Preserve explicit season numbers and avoid discarding attached title suffixes."""
import re
import matching,episodes
from matching import canonical_text,normalized,_known_titles

# A title suffix must not be discarded as a publishing year, season or translated prefix.
_SUFFIX=re.compile(r'第[二两三四五六七八九十2-9]\s*部|剧场版|前传|续集|外传|番外|衍生剧')
_SEASON=re.compile(r'第\s*([零〇一二两三四五六七八九十百千\d]+)\s*季')
def route(x):
    series=bool(x.get('episode'))
    titles=tuple(x['titles'])
    if series:
        # Let the existing season parser interpret both spaced and unspaced notation.
        x=dict(x,folders=[_SEASON.sub(r'第\1季',v) for v in x.get('folders',[])])
        prev=episodes.explain(x,titles,x['season'],x['episode'],x.get('released',''),x.get('multi_season',x.get('multi',False)))
    else:
        prev=matching.explain(x,titles,str(x.get('year') or ''))
    if prev!='ok':return prev
    name=canonical_text(x['name'])
    known=_known_titles(titles)
    for m in matching._outside_title_matches(_SUFFIX.pattern,name,titles):
        if any(normalized(name[:m.start()]).endswith(t) for t in known):
            return 'title_mismatch'
    if series:
        for m in matching._outside_title_matches(r'(?<=[^\W_])(?:19|20)\d{2}(?!\d)',name,titles):
            if any(normalized(name[:m.start()]).endswith(t) for t in known):return 'title_mismatch'
    return prev
