"""Extract only temporary character art from Korean official Azur preview summaries."""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import re
import subprocess
import unicodedata
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image, ImageOps
from collect_azur import get, KST
from pickup_banner_store import DATA, ROOT, download, safe_url, save_json, load_index, stored

BOARD = '6809'
HOST = 'dszw1qtcnsa5e.cloudfront.net'
ASSETS = DATA / 'pickup-banners' / 'azur'
CACHE = DATA / 'azur-preview-cache.json'
FEED = DATA / 'azur.json'
VERSION = 1

def compact(s):
    return re.sub(r'[^가-힣a-zA-Z0-9]', '', unicodedata.normalize('NFKC', s)).lower()

def is_title(title):
    return bool(re.search(r'프리뷰\s*방송\s*요약', title)) and bool(re.search(r'버전|정식\s*출시', title))

def official(d):
    return (str(d.get('boardId')) == BOARD and str(d.get('communityId')) == '621'
            and d.get('user', {}).get('isAdmin') is True
            and not d.get('isDelete') and not d.get('isWebHide') and is_title(d.get('title', '')))

def discover():
    candidates = {}
    for page in range(1, 3):
        d = get(f'board/{BOARD}/threads?isGroup=false&paginationType=PAGING&pageSize=50&pageNo={page}&blockSize=20&reqStr=npsnUser')
        if not isinstance(d.get('threads'), list):
            raise ValueError('Invalid chronicle response')
        for row in d['threads']:
            if is_title(row.get('title', '')):
                candidates[str(row['threadId'])] = row
        if page >= d.get('totalPages', 0):
            break
    for row in sorted(candidates.values(), key=lambda x: x.get('createDate', 0), reverse=True):
        d = get('thread/' + str(row['threadId']))
        if official(d):
            return d
    return None

class Images(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
    def handle_starttag(self, tag, attrs):
        if tag != 'img':
            return
        a = dict(attrs)
        u = a.get('src') or ''
        if not safe_url(u, {HOST}) or u in self.urls:
            return
        # Skip known short header/footer/cover images, never trust display dimensions for final crop.
        def dim(name):
            m = re.search(r'\b'+name+r'\s*:\s*(\d+)px', a.get('style') or '')
            v = a.get(name) or (m[1] if m else '')
            return int(v) if str(v).isdigit() else 0
        w,h = dim('width'), dim('height')
        if w and h and h < w*2:
            return
        self.urls.append(u)

def ocr(im, lang='kor+eng'):
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    p = subprocess.run(['tesseract','stdin','stdout','-l',lang,'--psm','11','-c','tessedit_create_tsv=1'],
                       input=buf.getvalue(), capture_output=True, timeout=25, check=True)
    groups = defaultdict(list)
    for r in csv.DictReader(p.stdout.decode('utf-8').splitlines(), delimiter='\t',quoting=csv.QUOTE_NONE):
        if r['level'] == '5' and r.get('text'):
            groups[(r['block_num'],r['par_num'],r['line_num'])].append(r)
    lines = []
    for g in groups.values():
        lines.append((compact(' '.join(r['text'] for r in g)),
                      min(int(r['top']) for r in g),
                      max(int(r['top'])+int(r['height']) for r in g)))
    return lines

def scan(im, names):
    w,h = im.size
    if not (600 <= w <= 2200 and 2*w <= h <= 13000):
        return None
    # Normalize only for OCR; the original pixels are used for the actual crop.
    norm = im.resize((900, round(900*h/w))) if w != 900 else im
    nh = norm.height
    heading = ocr(norm.crop((0,0,900,min(260,nh))))
    if not any('캐릭터소개' in s for s,_,_ in heading):
        return None
    lines = ocr(norm)
    start = next((b for s,t,b in lines if t < 750 and '특별캐릭터' in s), None)
    if start is None:
        print('Character heading found but special-character subsection not verified')
        return {}
    # OCR may misread the middle word of the following heading; its two outer
    # words must be recognized, on one line, after the special-character header.
    end = next((t for s,t,b in lines if t > start+700 and '캐릭터' in s and '소개' in s), None)
    if end is None:
        print('Special-character subsection end not verified; no automatic crop')
        return {}
    # Name labels are compared to known schedule names only, never ordered guesses.
    normalized = {compact(n):n for n in names}
    if len(normalized) != len(names) or any(len(k)<2 for k in normalized):
        return {}
    hits = defaultdict(list)
    def ingest(ls, offset=0, scale=1):
        for s,t,b in ls:
            yy = offset+t/scale
            if not start < yy < end:
                continue
            for k in normalized:
                # Decorative punctuation is stripped, but require the exact name,
                # not edit-distance or a substring of another known name.
                if s == k:
                    hits[k].append(yy)
    ingest(lines)
    # Small overlapping crops rescue decorative name labels missed in the long page.
    for y in range(int(start)//50*50, end, 50):
        if len(hits) == len(normalized):
            break
        tile = norm.crop((0,y,560,min(nh,y+220)))
        tile = ImageOps.autocontrast(ImageOps.grayscale(tile))
        tile = tile.resize((tile.width*2,tile.height*2))
        ingest(ocr(tile,'kor'), y, 2)
    out = {}
    for k, ys in hits.items():
        if max(ys)-min(ys) > 100:
            print('Ambiguous name anchor:',normalized[k])
            continue
        y = min(ys)
        top = round(y-1.03*900)
        bottom = top+506
        if top < start or bottom >= y or bottom > end:
            print('Unsafe crop:',normalized[k])
            continue
        # Never crop over another recognized name label.
        if any(any(top-30 < v < bottom+30 for v in vs) for other,vs in hits.items() if other != k):
            continue
        box = (0,round(top*w/900),w,round(bottom*w/900))
        crop = im.crop(box)
        out[normalized[k]] = (crop,box)
    print('Character section bounds:',start,end,'matched:',list(out))
    return out

def extract(d, names, image_loader=None):
    if not official(d):
        raise ValueError('Not an official preview summary')
    parser = Images()
    parser.feed(d['content'])
    def remote(u):
        return Image.open(io.BytesIO(download(u,{HOST}))).convert('RGB')
    loader = image_loader or remote
    for u in parser.urls[:16]:
        im = loader(u)
        found = scan(im,names)
        if found is not None:
            return found
    return {}

def safe_asset(e):
    u=e.get('previewImage','')
    return bool(re.fullmatch(r'\./data/pickup-banners/azur/azur-preview-[a-f0-9]{24}\.webp',u) and (ROOT/u[2:]).is_file())

def save_art(crop, out):
    buf = io.BytesIO()
    crop.save(buf,'WEBP',quality=88,method=6)
    raw = buf.getvalue()
    name='azur-preview-'+hashlib.sha256(raw).hexdigest()[:24]+'.webp'
    out.mkdir(parents=True,exist_ok=True)
    (out/name).write_bytes(raw)
    return name

def run(review=None):
    feed=json.loads(FEED.read_text(encoding='utf-8'))
    if feed.get('schema')!=1 or feed.get('game')!='azur':
        raise ValueError('Invalid Azur schedule feed')
    index=load_index()
    today=dt.datetime.now(KST).date().isoformat()
    rows=[e for e in feed['events'] if e.get('game')=='azur' and e.get('type')=='pickup'
          and (review or ((not e.get('end') or e['end'][:10]>=today) and not e.get('image') and not safe_asset(e) and not stored(index,'azur',e['title'])))]
    if not rows:
        print('Azur preview: no pickup needs temporary art')
        return
    names=sorted({e['title'] for e in rows})
    d=discover()
    if not d:
        print('Azur preview: no verified official summary')
        return
    print('Azur preview discovered:',d['threadId'],d['title'], 'targets:',names)
    stamp={'id':str(d['threadId']), 'modified':d.get('modifyDate'), 'names':names, 'version':VERSION}
    try: prior=json.loads(CACHE.read_text(encoding='utf-8'))
    except (OSError,ValueError): prior={}
    if not review and prior==stamp:
        print('Azur preview: unchanged summary and targets')
        return
    found=extract(d,names)
    added=0
    for e in rows:
        if e['title'] not in found:
            continue
        crop,box=found[e['title']]
        if review:
            path=review/(e['title'].replace(' ','-')+'.webp')
            review.mkdir(parents=True,exist_ok=True)
            crop.save(path,'WEBP',quality=88,method=6)
        else:
            # Only attach temporary art. Never overwrite official source art or schedule fields.
            name=save_art(crop,ASSETS)
            e['previewImage']='./data/pickup-banners/azur/'+name
        print('Azur preview matched:',e['title'],crop.size,box)
        added+=1
    if not review:
        if added:
            save_json(FEED,feed)
        save_json(CACHE,stamp)
    print('Azur preview images:',added,'/',len(rows))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--review',type=Path,help='Read-only live test; export crops without changing schedule or repository')
    run(p.parse_args().review)
