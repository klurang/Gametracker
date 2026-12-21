"""Audit by default. --apply prunes only proven replacements of generated previews."""
import argparse
import copy
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote
from PIL import Image
from pickup_banner_store import ROOT, character_key, canonical, load_index, save_json, stored
from collect_silver import CHART_ROWS, PUBLIC_BANNERS

NTE = re.compile(r'\./data/nte-banners/([a-f0-9]{24})\.(?:webp|png|jpg)')
AZUR = re.compile(r'\./data/pickup-banners/azur/azur-preview-([a-f0-9]{24})\.webp')
# Reviewed crops from the original Silver Palace v1.0 chart. Never touch an edited crop.
SILVER = {
    ('신데렐라','2026-12-14'):'f317676b25187f83499bac0862908f9ce2a2dabf0b3b9960f21bc641e5d0c799',
    ('붉은 장미','2027-01-04'):'a23cfcd9a61a20c9fd943ded7d021d1a8f39c110ee2ba5a7083d07251ba968cb',
    ('분젠','2027-01-25'):'df5c4b6446aeeb924e464a1fb93d1816a733d3ccd36898c3dcf8061a53cbd8cf',
}

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def local(path):
    return path.resolve()==path and path.is_file() and path.is_relative_to(ROOT/'data')

def verified(index, game, name):
    key=canonical(index,game,name)
    # A formatting match permits display, never destructive pruning.
    exact=character_key(game,name)
    if index["aliases"].get(exact,exact)!=key:return False
    if key.count('|')!=1 or not key.startswith(game+'|'):
        return False
    try:
        item=stored(index,game,name)
        if not item or not re.fullmatch(r'[a-z0-9_-]+\|[^|]+',key):return False
        if not re.fullmatch(r'\./data/pickup-banners/'+game+r'/[\w-]+\.webp',item['url']):
            return False
        path=ROOT/item['url']
        if not local(path) or digest(path)!=item.get('sha256'):
            return False
        with Image.open(path) as im:
            if im.format!='WEBP' or im.size!=(item.get('width'),item.get('height')) or getattr(im,'is_animated',False):
                return False
            im.load()
        return True
    except (ValueError,OSError,KeyError,TypeError):
        return False

def run(apply=False):
    data=ROOT/'data'
    docs={}
    for path in data.rglob('*.json'):
        if not local(path):
            raise ValueError('Unexpected JSON path')
        docs[str(path.relative_to(data))]=json.loads(path.read_text(encoding='utf-8'))
    index=load_index()
    if docs['banner-overrides.json'].get('schema')!=1 or docs['nte-banner-index.json'].get('schema')!=1:
        raise ValueError('Unsupported banner manifest')
    games=('nte','azur','silver')
    rows={}
    for game in games:
        doc=docs[game+'.json']
        if doc.get('schema')!=1 or doc.get('game')!=game:
            raise ValueError('Invalid schedule '+game)
        rows[game]=[e for e in doc['events'] if e.get('game')==game and e.get('type')=='pickup']
    # Treat all other JSON, the frontend and any explicitly named assets as strong references.
    static='\n'.join(p.read_text(encoding='utf-8') for p in [ROOT/'index.html',*list((ROOT/'scripts').glob('*.py'))] if p.name!=Path(__file__).name)
    original=copy.deepcopy(docs)
    candidates={}
    def offer(game,name,url,signature,obj=None,key=None):
        p=ROOT/url
        if not local(p) or not digest(p).startswith(signature) or not verified(index,game,name):
            return
        candidates.setdefault(p,[]).append((obj,key))

    manifest=docs['nte-banner-index.json']['entries']
    for key,item in manifest.items():
        m=NTE.fullmatch(item.get('url',''))
        if item.get('kind')!='preview' or not m:continue
        matches=[e for e in rows['nte'] if e['title'].strip().lower()+'|'+e['start'][:10]==key
                 and e.get('end','')[:10]==item.get('end')]
        if len(matches)==1:
            offer('nte',matches[0]['title'],item['url'],m[1],manifest,key)
    for event in rows['azur']:
        m=AZUR.fullmatch(event.get('previewImage',''))
        if m:offer('azur',event['title'],m[0],m[1],event,'previewImage')
    for i,(name,start,*_) in enumerate(CHART_ROWS,1):
        matches=[e for e in rows['silver'] if e['title']==name and e['start'][:10]==start]
        if len(matches)!=1 or (name,start) not in SILVER:continue
        filename=f'v10-pickup-{i}.jpg'
        e=matches[0]
        if e.get('image') in (PUBLIC_BANNERS+filename,'./data/silver-banners/'+filename):
            # Keep active fallback URLs, including historical schedules.
            continue
        offer('silver',name,'./data/silver-banners/'+filename,SILVER[name,start])

    # Tentatively detach known preview references. Restore the whole group if any other consumer exists.
    remove=[]
    for path,refs in candidates.items():
        removed=[(obj,key,obj.pop(key)) for obj,key in refs if obj is not None]
        if path.name in unquote(static+json.dumps(docs,ensure_ascii=False)):
            for obj,key,value in removed:obj[key]=value
            print('KEEP shared reference',path.name)
        else:
            remove.append(path)
    total=sum(p.stat().st_size for p in remove)
    for p in remove:print('PRUNE' if apply else 'WOULD PRUNE',p.relative_to(ROOT))
    if apply:
        # Publish pointer changes first. An interrupted run can leave an extra file, never a broken pointer.
        for name in ('nte-banner-index.json','azur.json'):
            if docs[name]!=original[name]:
                save_json(data/name,docs[name])
        for path in remove:path.unlink()
    print('PICKUP PREVIEWS', 'removed' if apply else 'eligible',len(remove),'bytes',total)
    return len(remove)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true')
    run(parser.parse_args().apply)
