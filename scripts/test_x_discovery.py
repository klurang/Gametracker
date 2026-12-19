"""Read-only test: discover official NTE version notices without a post ID."""
import argparse
import datetime as dt
import io
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from PIL import Image

API = 'https://api.fxtwitter.com'
HANDLE = 'NTE_KO'
TARGET_VERSION = '1.5'
TARGET_QUERY = 'from:NTE_KO "1.5" "업데이트 공지" since:2026-11-01 until:2026-11-12'
RECENT_QUERY = 'from:NTE_KO "업데이트 공지"'
NOTICE = re.compile(r'^\s*(?:(?:[「『<〈\[]\s*이환\s*[」』>〉\]])\s*)?v?(\d+\.\d+(?:\.\d+)?)\s*버전\s*(?:[「『“"\[]([^」』”"\]]+)[」』”"\]]\s*)?업데이트\s*공지(?:\s|$|[!！:：])', re.I)
MAX_PAGES = 8
MAX_BYTES = 25_000_000
Image.MAX_IMAGE_PIXELS = 50_000_000

def fetch(url, limit, accept):
    req = Request(url, headers={'User-Agent':'Gametracker-Public-KeyVisual-Test/1.0','Accept':accept})
    with urlopen(req, timeout=15) as r:
        data = r.read(limit+1)
        if len(data)>limit: raise ValueError('Response size limit exceeded')
        return data

def get_json(path, params=None):
    url=API+path+('?' + urlencode(params) if params else '')
    try:
        doc=json.loads(fetch(url, 5_000_000, 'application/json'))
    except HTTPError as exc:
        raise RuntimeError(f'HTTP {exc.code} (endpoint {path})') from None
    if not isinstance(doc,dict) or doc.get('code')!=200:
        raise RuntimeError(f'API unavailable (code={doc.get("code") if isinstance(doc,dict) else "invalid"})')
    return doc

def candidate(post):
    if not isinstance(post,dict):return None
    author=post.get('author') or {}
    handle=author.get('screen_name') or author.get('username') or ''
    if str(handle).lower()!=HANDLE.lower():return None
    pid=str(post.get('id',''))
    if not re.fullmatch(r'\d{10,25}',pid):return None
    body=post.get('text') or post.get('full_text') or ''
    if not isinstance(body,str):return None
    match=NOTICE.match(body)
    if not match:return None
    return dict(id=pid,account=HANDLE,version=match[1],versionTitle=match[2] or '',source=f'https://x.com/{HANDLE}/status/{pid}',text=body[:1000],created_at=post.get('created_at'))

def list_page(path,params):
    doc=get_json(path,params)
    rows=doc.get('results')
    if not isinstance(rows,list):raise ValueError('Unexpected results schema')
    cursor=doc.get('cursor') or {}
    return rows,cursor.get('bottom') if isinstance(cursor,dict) else None

def merge_candidates(rows,found,source):
    for row in rows:
        c=candidate(row)
        if not c:continue
        if c['id'] not in found:
            c['discoveredBy']=[source];found[c['id']]=c
            print('DISCOVERED',c['version'],c['source'], c['versionTitle'],flush=True)
        elif source not in found[c['id']]['discoveredBy']:found[c['id']]['discoveredBy'].append(source)

def photo_url(item):
    p=urlsplit(item.get('url',''))
    if p.scheme!='https' or p.netloc!='pbs.twimg.com' or not p.path.startswith('/media/'):return None
    q=dict(parse_qsl(p.query));q['name']='orig'
    return urlunsplit((p.scheme,p.netloc,p.path,urlencode(q),''))

def image_probe(out,c):
    # Legacy detail endpoint was already verified for other official posts.
    # The ID here comes solely from the discovery result.
    doc=get_json(f'/{HANDLE}/status/{c["id"]}')
    post=doc.get('tweet') or doc.get('status') or {}
    verified=candidate(post)
    if not verified or verified['id']!=c['id'] or verified['version']!=c['version']:
        raise ValueError('Post verification failed')
    urls=[]
    for item in (post.get('media') or {}).get('photos',[]):
        url=photo_url(item)
        if url and url not in urls:urls.append(url)
    print(f'IMAGE CANDIDATES {c["version"]} photos={len(urls)}',flush=True)
    images=[]
    for i,url in enumerate(urls[:4],1):
        try:
            data=fetch(url,MAX_BYTES,'image/*')
            with Image.open(io.BytesIO(data)) as im:
                w,h=im.size;ext={'JPEG':'jpg','PNG':'png','WEBP':'webp'}.get(im.format)
                if not ext or getattr(im,'is_animated',False):raise ValueError('Unsupported image format')
                im.verify()
            name=f'v{c["version"]}-{c["id"]}-{i}.{ext}'
            (out/name).write_bytes(data)
            images.append(dict(file=name,url=url,width=w,height=h,bytes=len(data),landscape=w>h))
            print('IMAGE SAVED',name,f'{w}x{h}',len(data),'bytes',flush=True)
        except Exception as exc:print('IMAGE FAILED',type(exc).__name__,str(exc)[:180],flush=True)
    return images

def run(out):
    out.mkdir(parents=True,exist_ok=True)
    found={};attempts=[]
    for label,query in [('historical-search',TARGET_QUERY),('recent-search',RECENT_QUERY)]:
        try:
            rows,_=list_page('/2/search',dict(q=query,feed='latest',count=30))
            merge_candidates(rows,found,label)
            attempts.append(dict(method=label,status='ok',returned=len(rows)))
            print(f'SEARCH {label}: {len(rows)} results',flush=True)
        except Exception as exc:
            attempts.append(dict(method=label,status='unavailable',message=str(exc)[:180]))
            print(f'SEARCH {label}: unavailable: {exc}',flush=True)
    if not any(c['version']==TARGET_VERSION for c in found.values()) or not any(a['method']=='recent-search' and a['status']=='ok' for a in attempts):
        cursor=None;seen=set();total=0
        try:
            for page in range(1,MAX_PAGES+1):
                params={'count':50}
                if cursor:params['cursor']=cursor
                rows,token=list_page(f'/2/profile/{HANDLE}/statuses',params)
                total+=len(rows);merge_candidates(rows,found,'profile-statuses')
                print(f'PROFILE page={page} returned={len(rows)} total={total}',flush=True)
                if any(c['version']==TARGET_VERSION for c in found.values()) or not rows or not token or token in seen:break
                seen.add(token);cursor=token
                time.sleep(0.6)
            attempts.append(dict(method='profile-statuses',status='ok',returned=total,pages=page))
        except Exception as exc:
            attempts.append(dict(method='profile-statuses',status='unavailable',returned=total,message=str(exc)[:180]))
            print('PROFILE unavailable:',exc,flush=True)
    # Check target first, then a few newest matching notices for comparison.
    candidates=sorted(found.values(),key=lambda c:(c['version']!=TARGET_VERSION,-int(c['id'])))[:5]
    for c in candidates:
        try:c['images']=image_probe(out,c)
        except Exception as exc:
            c['images']=[];c['detailError']=str(exc)[:180]
            print('DETAIL unavailable:',c['source'],str(exc)[:180],flush=True)
    targets=[c for c in candidates if c['version']==TARGET_VERSION]
    status=dict(schema=1,account=HANDLE,targetVersion=TARGET_VERSION,checkedAt=dt.datetime.now(dt.timezone.utc).isoformat(),historicalDiscovered=bool(targets),historicalImageDownloaded=any(c['images'] for c in targets),attempts=attempts,candidates=candidates)
    (out/'summary.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf-8')
    print('RESULT:',json.dumps({k:status[k] for k in ('historicalDiscovered','historicalImageDownloaded')},ensure_ascii=False),flush=True)
    print('NOTE: image suitability needs visual verification; no production files modified.',flush=True)

def test():
    # Fabricated ID, not the known real historical post ID.
    fixture={'id':'1234567890123456789','author':{'screen_name':'NTE_KO'},'text':'1.5 버전 「지금 거신 번호는」 업데이트 공지\n안녕하세요.'}
    assert candidate(fixture)['version']=='1.5'
    assert candidate({**fixture,'text':'1.5 버전 프리뷰 특별 방송'}) is None
    assert candidate({**fixture,'text':'픽업 공지: 1.5 버전 업데이트 공지'}) is None
    assert candidate({**fixture,'author':{'screen_name':'unofficial'}}) is None
    assert candidate({**fixture,'text':'1.6 버전 「다음 버전」 업데이트 공지\n안녕하세요.'})['version']=='1.6'
    assert photo_url({'url':'https://pbs.twimg.com/media/demo?format=jpg&name=small'}).endswith('format=jpg&name=orig')
    assert photo_url({'url':'https://example.com/media/demo'}) is None
    print('PASS: account, notice, version, preview exclusion, original media URL')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--test',action='store_true')
    p.add_argument('--output',default='x-discovery-results')
    a=p.parse_args()
    test() if a.test else run(Path(a.output))
