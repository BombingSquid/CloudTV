"""Standalone BERT WordPiece. Feed normalized A/B strings, select casing from metadata."""
from functools import lru_cache
from pathlib import Path
import re
import unicodedata as ud

SPECIAL = re.compile(r'(\[(?:UNK|PAD|MASK|CLS|SEP)\])')
CJK = ((0x4E00,0x9FFF),(0x3400,0x4DBF),(0x20000,0x2A6DF),(0x2A700,0x2B73F),
       (0x2B740,0x2B81F),(0x2B820,0x2CEAF),(0xF900,0xFAFF),(0x2F800,0x2FA1F))


@lru_cache(maxsize=8192)
def kind(c):
    n=ord(c)
    if c in '\t\n\r ' or ud.category(c)=='Zs':
        return 'space'
    if n in (0,0xfffd) or ud.category(c).startswith('C'):
        return 'ignore'
    if (33<=n<=47 or 58<=n<=64 or 91<=n<=96 or 123<=n<=126
            or ud.category(c).startswith('P') or any(a<=n<=b for a,b in CJK)):
        return 'single'
    return 'word'


class WordPiece:
    def __init__(self,vocab,lowercase=True):
        self.vocab={s:i for i,s in enumerate(Path(vocab).read_text(encoding='utf8').rstrip('\n').split('\n'))}
        self.lowercase=lowercase
        assert len(self.vocab)==21128 and self.vocab['[PAD]']==0

    @lru_cache(maxsize=32000)
    def pieces(self,word):
        if word in self.vocab:
            return [self.vocab[word]]
        unk=[self.vocab['[UNK]']]
        if len(word)>100:
            return unk
        out=[]
        start=0
        while start<len(word):
            for end in range(len(word),start,-1):
                token=('##' if start else '')+word[start:end]
                if token in self.vocab:
                    out.append(self.vocab[token])
                    start=end
                    break
            else:
                return unk
        return out

    def ids(self,text):
        out=[]
        for i,part in enumerate(SPECIAL.split(text)):
            if i%2:
                out.append(self.vocab[part])
                continue
            if self.lowercase:
                part=''.join(c for c in ud.normalize('NFD',part) if ud.category(c)!='Mn').lower()
            buf=''
            for c in part+' ':
                k=kind(c)
                if k=='ignore':
                    continue
                if k=='word':
                    buf+=c
                    continue
                if buf:
                    out.extend(self.pieces(buf))
                    buf=''
                if k=='single':
                    out.extend(self.pieces(c))
        return out

    def encode(self,a,b,max_length=128):
        left,right=self.ids(a),self.ids(b)
        limit=max_length-3-len(left)
        if limit<0 or (limit==0 and right):
            raise ValueError('segment A leaves no candidate budget')
        left=[self.vocab['[CLS]']]+left+[self.vocab['[SEP]']]
        right=right[:limit]+[self.vocab['[SEP]']]
        n=len(left)+len(right)
        pad=[0]*(max_length-n)
        return dict(input_ids=left+right+pad,attention_mask=[1]*n+pad,
                    token_type_ids=[0]*len(left)+[1]*len(right)+pad)

    def fits(self,a,b,max_length=128):
        # Preserve the complete file, directory and normalized note. Trailing stats are optional.
        protected=b.rsplit(' | sibling=',1)[0]
        return len(self.ids(a))+len(self.ids(protected))+3<=max_length
